"""M2-01 / R3 / P2。真实本地接口、完整目录发布和固定时钟，不访问企业服务。"""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from conftest import Browser, Directory
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_departments import MOVE, create, transfer

from app.core.config import load_settings
from app.directory.models import MemberDeparture
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.usage import SHANGHAI, ReadProfile, TimeWindow
from app.usage.models import QuotaCycle, UsageQuery, UsageQueryTarget

pytestmark = pytest.mark.anyio
QUERIES = "usage/queries"
HISTORY = {"startAt": "2026-12-01T00:00+08:00", "endExclusive": "2026-12-06T00:00:00+08:00"}
CYCLE = {
    "cycleType": "monthly",
    "cycleMode": "default",
    "cycleStart": "2026-12-12T00:00:00+08:00",
    "cycleEnd": "2027-01-11T23:59:59+08:00",
    "nextCycleStart": "2027-01-12T00:00:00+08:00",
}


class Upstream(Directory):
    cycle: dict[str, str] | None = CYCLE
    observations = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/usage/quota-cycle"):
            assert request.method == "GET"
            with closing(sqlite3.connect(self.path, timeout=0)) as db:
                db.execute("BEGIN IMMEDIATE")
            self.observations += 1
            if self.cycle is None:
                return httpx.Response(403)
            return httpx.Response(200, json={"code": 0, "data": self.cycle})
        # 基础夹具只允许目录读取，任何用量或限额请求都会失败。
        return super().__call__(request)


@pytest.fixture
def remote(migrated_dir: Path) -> Upstream:
    return Upstream(migrated_dir / "console.sqlite3")


async def query(browser: Browser, **body: object) -> dict:
    response = await browser.http.post(QUERIES, json=body)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["data"]


async def options(browser: Browser) -> dict:
    response = await browser.http.get("quota-cycles")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["data"]


def window(scope: dict) -> TimeWindow:
    return TimeWindow(
        datetime.fromisoformat(scope["startAt"]),
        datetime.fromisoformat(scope["actualEndExclusive"]),
    )


def test_optional_confirmation_time(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_settings().usage_confirmation_time is None
    for value in ("00:00", "03:00", "23:59"):
        monkeypatch.setenv("CODEBUDDY_USAGE_CONFIRMATION_TIME", value)
        assert load_settings().usage_confirmation_time == value
    for value in ("24:00", "03:00:01", "01:60", "03:00+08:00"):
        monkeypatch.setenv("CODEBUDDY_USAGE_CONFIRMATION_TIME", value)
        with pytest.raises(ValidationError):
            load_settings()


async def test_a07_observed_cycles_and_custom_fallback(
    owner: Browser, remote: Upstream, directory: DirectorySync
) -> None:
    remote.cycle = CYCLE | {
        "cycleStart": "2026-11-12T00:00:00+08:00",
        "cycleEnd": "2026-12-11T23:59:59+08:00",
        "nextCycleStart": CYCLE["cycleStart"],
    }
    first = await options(owner)
    assert first["status"] == "available" and len(first["cycles"]) == 1
    previous_id = first["currentId"]
    assert (await options(owner))["currentId"] == previous_id
    remote.cycle = CYCLE
    second = await options(owner)
    current_id = second["currentId"]
    assert [c["id"] for c in second["cycles"]] == [current_id, previous_id]
    current = await query(owner, cycleId=current_id, memberIds=[1])
    remote.cycle = CYCLE | {"cycleStart": "", "cycleEnd": "", "nextCycleStart": ""}
    empty = await options(owner)
    assert empty == second | {"currentId": None, "status": "no_subscription"}
    previous = await query(owner, cycleId=previous_id, memberIds=[1])
    assert previous["actualEndExclusive"] == current["startAt"]
    assert window(previous).parameters(end_inclusive=True, zone=SHANGHAI)["endTime"] == (
        "2026-12-11T23:59:59+08:00"
    )
    assert window(current).end_exclusive == remote.now
    assert (await query(owner, **HISTORY, memberIds=[]))["total"] == 0

    for changes in (
        {"cycleStart": "2026-12-12T00:00:01+08:00"},
        {"nextCycleStart": "2027-01-12T00:00:01+08:00", "cycleEnd": "2027-01-12T00:00:00+08:00"},
        {"cycleEnd": "2027-01-11T23:59:58+08:00"},
        {"cycleStart": ""},
    ):
        remote.cycle = CYCLE | changes
        assert await options(owner) == second | {"currentId": None, "status": "invalid"}
    remote.cycle = None
    assert await options(owner) == second | {"currentId": None, "status": "unavailable"}
    with Session(directory.engine) as db:
        rows = db.scalars(select(QuotaCycle).order_by(QuotaCycle.id)).all()
        assert len(rows) == 7
        assert (rows[1].cycle_mode, rows[1].cycle_type, rows[1].profile) == (
            "default",
            "monthly",
            "default",
        )
        assert rows[3].cycle_start.endswith("00:00:01+08:00")
        invalid_id = rows[3].id
        assert all(not item.start_at and not item.end_exclusive for item in rows[2:])
    for cid in (invalid_id, 999):
        assert (await owner.http.post(QUERIES, json={"cycleId": cid})).status_code == 404


async def test_a07_freeze_before_queue(owner: Browser, remote: Upstream) -> None:
    remote.now = remote.now.replace(minute=47, second=36, microsecond=1100)
    owner.confirmation_time = "03:00"
    request = {"startAt": "2026-12-16T01:30:00.000Z", "endExclusive": "2026-12-16T10:00+08:00"}
    saved = await query(owner, **request, memberIds=[1])
    assert saved["timeZone"] == "Asia/Shanghai" and saved["confirmationTime"] == "03:00"
    assert datetime.fromisoformat(saved["createdAt"]) == remote.now
    assert datetime.fromisoformat(saved["endExclusive"]) == remote.now.replace(
        hour=2, minute=0, second=0, microsecond=0
    )
    remote.now += timedelta(minutes=2)
    owner.confirmation_time = "00:00"
    reopened = (await owner.http.get(f"{QUERIES}/{saved['id']}")).json()["data"]
    assert reopened == saved
    assert window(reopened).parameters(end_inclusive=True, zone=SHANGHAI) == {
        "startTime": "2026-12-16T09:30:00+08:00",
        "endTime": "2026-12-16T09:46:59+08:00",
    }
    new = await query(owner, **request, memberIds=[1])
    assert new["confirmationTime"] == "00:00" and new["id"] != saved["id"]
    assert window(new).end_exclusive == remote.now.replace(second=0, microsecond=0)


async def test_a07_reject_without_persistence(owner: Browser, remote: Upstream) -> None:
    remote.now += timedelta(seconds=36)
    for key in HISTORY:
        for value in (
            "2026-12-03T00:00:00",
            "2026-12-03T00:00:01Z",
            "2026-12-03T00:00:00.0000001+08:00",
            "2026-12-03T00:00:00.1Z",
            "2026-12-03T00:00:00+08:60",
            "2026-12-32T00:00Z",
        ):
            r = await owner.http.post(QUERIES, json=HISTORY | {key: value})
            assert r.status_code == 422 and "整分钟" in r.json()["error"]["message"]
    for request in (
        {},
        {"startAt": HISTORY["startAt"]},
        {"cycleId": True},
        HISTORY | {"cycleId": 1},
        HISTORY | {"memberIds": None},
        HISTORY | {"memberIds": [True]},
        HISTORY | {"startAt": HISTORY["endExclusive"]},
        HISTORY | {"endExclusive": "2026-11-30T00:00Z"},
        HISTORY | {"departmentId": 1, "unassigned": True},
    ):
        assert (await owner.http.post(QUERIES, json=request)).status_code == 422
    for start in ("2026-12-16T01:30Z", "2026-12-16T01:31Z"):
        r = await owner.http.post(
            QUERIES, json={"startAt": start, "endExclusive": "2026-12-17T00:00Z"}
        )
        assert r.status_code == 422 and r.json()["error"]["message"] == "所选时段尚无完整分钟"
    assert remote.observations == 0
    with Session(owner.auth.directory.engine) as db:
        for table in (UsageQuery, UsageQueryTarget):
            assert db.scalar(select(func.count()).select_from(table)) == 0


async def test_a09_membership_history_and_rejoin(
    owner: Browser, directory: DirectorySync, remote: Upstream
) -> None:
    remote.rows[3]["joinedAt"] = HISTORY["endExclusive"]
    remote.rows[4]["joinedAt"] = "2026-12-05T23:59:59+08:00"
    remote.rows[5]["joinedAt"] = "2026-12-16T01:30:00Z"
    await directory.sync()
    # 只有成功发布的成员才能进入查询。模拟新人的第二页失败。
    remote.rows[202] = {"userId": str(UUID(int=202)), "userName": "未发布", "enabled": True}
    remote.failed_page = 2
    assert (await owner.http.post("members/sync")).status_code == 503
    assert (
        await owner.http.post(QUERIES, json=HISTORY | {"memberIds": [4, 202]})
    ).status_code == 404
    assert (await owner.http.get("members?q=未发布")).json()["data"] == []
    assert (await query(owner, **HISTORY))["total"] == 199
    remote.failed_page = None
    del remote.rows[202]
    remote.now += timedelta(seconds=40)
    active = await query(
        owner, startAt="2026-12-16T01:00Z", endExclusive="2026-12-17T00:00Z", memberIds=[2, 3, 4, 5]
    )
    assert active["total"] == 3
    departed = remote.rows.pop(4)
    remote.now = datetime(2026, 12, 16, 1, 32, tzinfo=UTC)
    await directory.sync()
    assert remote.calls[-2:] == [1, 1]
    saved = await query(owner, **HISTORY, unassigned=True, memberIds=[2, 3, 4, 4, 5])
    assert saved["total"] == 2
    a, b = saved["targets"]
    assert a["name"] == b["name"] and a["userId"] != b["userId"]
    assert a["unknownJoinedAt"] and not b["unknownJoinedAt"]
    assert not b["present"] and b["userId"] == str(UUID(int=4))
    remote.now += timedelta(minutes=3)
    gap = {"startAt": "2026-12-16T01:32Z", "endExclusive": "2026-12-16T01:34Z"}
    assert not (await query(owner, **gap, memberIds=[4]))["targets"]
    remote.rows[4] = departed | {"joinedAt": "2026-12-16T01:34:00Z"}
    await directory.sync()
    assert (await query(owner, **HISTORY, memberIds=[4]))["total"] == 1
    assert not (await query(owner, **gap, memberIds=[4]))["targets"]
    assert (
        await query(
            owner, startAt=gap["endExclusive"], endExclusive="2026-12-16T01:35Z", memberIds=[4]
        )
    )["total"] == 1
    with Session(directory.engine) as db:
        assert db.scalars(select(MemberDeparture)).one().member_id == 4


async def test_a06_p2_move_and_reopen(
    owner: Browser, admin: Browser, remote: Upstream, directory: DirectorySync
) -> None:
    http = admin.http
    assert (await http.get("quota-cycles")).status_code == 403 and remote.observations == 0
    assert (await http.post(QUERIES, json=HISTORY)).status_code == 403
    a, b = await create(owner, "甲处"), await create(owner, "乙处")

    async def assign(did: int, *members: tuple[int, int]) -> None:
        r = await owner.http.post(MOVE, json=transfer(did, *members))
        assert r.status_code == 200

    await assign(a, (2, 1), (4, 1), (201, 1))
    await assign(b, (3, 1))
    assert (await options(admin))["currentId"]
    scoped = await query(admin, **HISTORY)
    assert [t["memberId"] for t in scoped["targets"]] == [2, 4, 201]
    assert scoped["total"] == 3 and all(t["departmentId"] == a for t in scoped["targets"])
    assert (await query(admin, **HISTORY, memberIds=[]))["total"] == 0
    assert (await query(owner, **HISTORY, departmentId=a))["total"] == 3
    assert (await query(owner, **HISTORY, unassigned=True))["total"] == 197
    for filters in (
        {"departmentId": b},
        {"departmentId": 999},
        {"unassigned": True},
        {"memberIds": [2, 3]},
        {"memberIds": [2, 1]},
        {"memberIds": [999]},
    ):
        denied = await http.post(QUERIES, json=HISTORY | filters)
        assert denied.status_code == 404
        assert denied.json()["error"] == {
            "code": "NOT_FOUND",
            "message": "查询或所选范围不存在",
            "retryable": False,
        }
    original = await query(owner, **HISTORY, memberIds=[201])
    assert (await http.get(f"{QUERIES}/{original['id']}")).status_code == 404
    assert (
        await owner.http.patch(f"departments/{a}", json={"name": "甲处新名"})
    ).status_code == 200
    assert (await query(owner, **HISTORY, memberIds=[201]))["targets"][0][
        "departmentName"
    ] == "甲处新名"
    await assign(b, (201, 2))
    remote.rows[201]["userName"] = "新姓名"
    await directory.sync()
    current = await query(owner, **HISTORY, memberIds=[201])
    assert current["targets"][0]["departmentName"] == "乙处"
    assert current["targets"][0]["name"] == "新姓名"
    assert current["id"] != original["id"]
    reopened = await owner.http.get(f"{QUERIES}/{original['id']}")
    assert reopened.json()["data"] == original
    assert original["targets"][0]["departmentName"] == "甲处"
    old = f"{QUERIES}/{scoped['id']}?pageSize=1"
    assert (await http.get(old)).status_code == 404  # 调出者在末页，首页也不可读。
    assert (await owner.http.get(old + "&page=3")).json()["data"]["targets"] == scoped["targets"][
        2:
    ]
    assert (await query(admin, **HISTORY))["total"] == 2
    await assign(b, (2, 2))
    assert (await http.get(old)).status_code == 401
    assert (await http.get("quota-cycles")).status_code == 401
    assert (await http.post(QUERIES, json=HISTORY | {"departmentId": b})).status_code == 401
    assert remote.observations == 1
    with Session(directory.engine) as db:
        target = db.scalar(
            select(UsageQueryTarget).where(UsageQueryTarget.query_id == original["id"])
        )
        assert target and (target.department_version, target.member_version) == (1, 2)


async def test_snapshot_rollback(owner: Browser, directory: DirectorySync) -> None:
    with directory.engine.begin() as db:
        db.exec_driver_sql("""CREATE TRIGGER reject_target BEFORE INSERT ON usage_query_targets
            WHEN NEW.member_id=4 BEGIN SELECT RAISE(ABORT,'模拟失败'); END""")
    response = await owner.http.post(QUERIES, json=HISTORY | {"memberIds": [1, 4]})
    assert response.status_code == 503
    with Session(directory.engine) as session:
        assert not session.scalars(select(UsageQuery)).all()
        assert not session.scalars(select(UsageQueryTarget)).all()


async def test_a07_execute_frozen_window_with_mock_details(
    owner: Browser, remote: Upstream, directory: DirectorySync
) -> None:
    """模拟排队后用 M2-00 客户端读取已冻结的名单和时间，不写任何读数。"""
    from app.integrations.codebuddy.client import CodeBuddyClient
    from app.usage.details import read_details

    remote.now = remote.now.replace(minute=47, second=36)
    saved = await query(
        owner,
        startAt="2026-12-16T09:30+08:00",
        endExclusive="2026-12-16T10:00+08:00",
        memberIds=[3],
    )
    remote.now += timedelta(minutes=2)
    with Session(directory.engine) as db:
        snapshot = db.get_one(UsageQuery, saved["id"])
        targets = db.scalars(
            select(UsageQueryTarget).where(UsageQueryTarget.query_id == snapshot.id)
        )
        uuids = [UUID(t.user_id) for t in targets]
        actual = TimeWindow(
            datetime.fromisoformat(snapshot.start_at), datetime.fromisoformat(snapshot.actual_end)
        )

    def upstream(request: httpx.Request) -> httpx.Response:
        import json

        params = json.loads(request.content)
        assert params["userIds"] == [str(UUID(int=3))]
        assert params["timeRange"] == {
            "startTime": "2026-12-16T09:30:00+08:00",
            "endTime": "2026-12-16T09:46:59+08:00",
        }
        rows = [
            {
                "userId": str(UUID(int=3)),
                "principalType": "user",
                "creditConsumed": 1,
                "usageTime": "2026-12-16 " + instant,
            }
            for instant in ("09:30:00", "09:46:59", "09:46:59")
        ]
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"pageNum": 1, "pageSize": 1000, "totalCount": 3, "items": rows},
            },
        )

    async with httpx.AsyncClient(
        base_url="https://example.invalid", transport=httpx.MockTransport(upstream)
    ) as http:
        client = CodeBuddyClient(http, "demo", remote.token, profile=ReadProfile(e1_details=True))
        details = await read_details(client, uuids, actual, clock=directory.clock)
        assert details.totals() == {UUID(int=3): 3}


async def test_cycle_observation_rechecks_p2(
    owner: Browser, admin: Browser, directory: DirectorySync, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = await create(owner, "甲处")
    assert (await owner.http.post(MOVE, json=transfer(a, (2, 1)))).status_code == 200
    observe = directory.client.quota_cycle

    async def leave():
        result = await observe()
        assert (await owner.http.post(MOVE, json=transfer(None, (2, 2)))).status_code == 200
        return result

    monkeypatch.setattr(directory.client, "quota_cycle", leave)
    assert (await admin.http.get("quota-cycles")).status_code == 401
    with Session(directory.engine) as db:
        assert not db.scalars(select(QuotaCycle)).all()


async def test_rejoin_between_published_directories(
    owner: Browser, directory: DirectorySync, remote: Upstream
) -> None:
    remote.rows[3]["joinedAt"] = "2026-12-02T00:00:00Z"
    await directory.sync()
    remote.now += timedelta(minutes=10)
    remote.rows[3]["joinedAt"] = "2026-12-16T01:39:00Z"
    remote.rows[4]["joinedAt"] = "2026-12-16T01:35:00Z"
    remote.rows[5]["joinedAt"] = "2026-12-16T01:30:00Z"  # 补录至前次采样时刻
    remote.failed_page = 2
    assert (await owner.http.post("members/sync")).status_code == 503
    with Session(directory.engine) as db:
        assert not db.scalars(select(MemberDeparture)).all()
    remote.failed_page = None
    await directory.sync()
    await directory.sync()
    prior = await query(owner, **HISTORY, memberIds=[3, 4, 5])
    assert [(t["memberId"], t["unknownJoinedAt"]) for t in prior["targets"]] == [
        (3, False),
        (4, True),
    ]
    assert (
        await query(
            owner, startAt="2026-12-16T01:30Z", endExclusive="2026-12-16T01:31Z", memberIds=[3, 4]
        )
    )["total"] == 2
    after = await query(
        owner, startAt="2026-12-16T01:39Z", endExclusive="2026-12-16T01:40Z", memberIds=[3, 4]
    )
    assert after["total"] == 2 and all(not t["unknownJoinedAt"] for t in after["targets"])
    with Session(directory.engine) as db:
        rows = db.scalars(select(MemberDeparture).order_by(MemberDeparture.member_id))
        assert [(r.member_id, r.departed_at) for r in rows] == [
            (3, "2026-12-16T01:39:00.000000+00:00"),
            (4, "2026-12-16T01:35:00.000000+00:00"),
        ]


async def test_requested_members_separate_from_targets(
    owner: Browser, directory: DirectorySync, remote: Upstream
) -> None:
    remote.rows[3]["joinedAt"] = HISTORY["endExclusive"]
    await directory.sync()
    all_ids = list(remote.rows)
    requests = [None, [], [3], [3, 2, 2], all_ids]
    saved = []
    for ids in requests:
        filters = {} if ids is None else {"memberIds": ids}
        saved.append(await query(owner, **HISTORY, **filters))
    assert [r["total"] for r in saved] == [200, 0, 0, 1, 200]
    denied = await owner.http.post(QUERIES, json=HISTORY | {"memberIds": [3, 999]})
    assert denied.status_code == 404
    with Session(directory.engine) as db:
        rows = db.scalars(select(UsageQuery).order_by(UsageQuery.id)).all()
        assert [row.id for row in rows] == [r["id"] for r in saved]
        assert [row.requested_member_ids for row in rows] == requests


async def test_cycle_observations_separate_read_profiles(
    owner: Browser, directory: DirectorySync, remote: Upstream
) -> None:
    from scripts.check_codebuddy import PROFILES

    first = await options(owner)
    directory.client.profile = PROFILES["e1-20261215"][0]
    remote.now += timedelta(minutes=1)
    second = await options(owner)
    assert first["currentId"] != second["currentId"]
    remote.now += timedelta(minutes=1)
    assert (await options(owner))["currentId"] == second["currentId"]
    with Session(directory.engine) as db:
        rows = db.scalars(select(QuotaCycle).order_by(QuotaCycle.id)).all()
        assert [r.profile for r in rows] == ["default", "e1-20261215"]
        assert [datetime.fromisoformat(r.observed_at) for r in rows] == [
            remote.now - timedelta(minutes=2),
            remote.now,
        ]
    directory.client.profile = ReadProfile(daily_zone=SHANGHAI)
    custom = await options(owner)
    assert custom["currentId"] not in (first["currentId"], second["currentId"])
    assert (await options(owner))["currentId"] == custom["currentId"]


async def test_usage_replies_report_current_directory_sample(
    owner: Browser, remote: Upstream
) -> None:
    remote.now += timedelta(minutes=16)
    cycles = await owner.http.get("quota-cycles")
    assert datetime.fromisoformat(cycles.json()["meta"]["sampledAt"]) == remote.now
    remote.now += timedelta(minutes=16)
    created = (await owner.http.post(QUERIES, json=HISTORY | {"memberIds": [3]})).json()
    assert datetime.fromisoformat(created["meta"]["sampledAt"]) == remote.now
    remote.now += timedelta(minutes=16)
    reopened = (await owner.http.get(f"{QUERIES}/{created['data']['id']}")).json()
    assert datetime.fromisoformat(reopened["meta"]["sampledAt"]) == remote.now
    assert reopened["data"] == created["data"]


async def test_reopen_rechecks_explicit_members_excluded_by_time(
    owner: Browser, admin: Browser, remote: Upstream, directory: DirectorySync
) -> None:
    department = await create(owner, "甲处")
    assert (
        await owner.http.post(MOVE, json=transfer(department, (2, 1), (3, 1)))
    ).status_code == 200
    remote.rows[3]["joinedAt"] = HISTORY["endExclusive"]
    await directory.sync()
    original = await query(admin, **HISTORY, memberIds=[3, 3])
    assert original["total"] == 0
    path = f"{QUERIES}/{original['id']}"
    assert (await admin.http.get(path)).json()["data"] == original
    assert (await owner.http.post(MOVE, json=transfer(None, (3, 3)))).status_code == 200
    assert (await admin.http.get(path)).status_code == 404
    assert (await owner.http.get(path)).json()["data"] == original
