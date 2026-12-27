"""M3-01 / A11–A12。模拟上游只接受三种只读请求和目录同步。"""

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.config import Config
from conftest import ADMIN, Browser, Directory
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.lifecycle import timestamp
from app.core.database import ALEMBIC_INI
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.quotas.models import QuotaAudit, QuotaOperation, QuotaOperationItem, QuotaPreview
from app.usage.reader import CycleObservation, UsageReader

pytestmark = pytest.mark.anyio
PREVIEWS = "quota-previews"
OPERATIONS = "quota-operations"
INPUT = {"memberIds": [2], "limitType": "limited", "newLimit": 50, "reason": " 项目周期调整 "}
CYCLE = {
    "cycleType": "monthly",
    "cycleMode": "natural_month",
    "cycleStart": "2026-12-01T00:00:00+08:00",
    "cycleEnd": "2026-12-31T23:59:59+08:00",
    "nextCycleStart": "2027-01-01T00:00:00+08:00",
}


class Upstream:
    def __init__(self, remote: Directory) -> None:
        self.directory = remote
        self.cycle = CYCLE.copy()
        self.cycle_request_id: str | None = "quota-cycle"
        self.cycle_started = asyncio.Event()
        self.cycle_release = asyncio.Event()
        self.cycle_release.set()
        self.summary: dict | None = None
        self.limits: dict[int, dict] = {
            3: {"cycleLimit": 50},
            5: {},
            6: {"cycleLimit": -1},
            7: {"cycleLimit": None},
        }
        self.calls: list[str] = []
        self.targets: list[int] = []
        self.invalid: set[int] = set()
        self.missing: set[int] = set()
        self.broken = False
        self.paused = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/openapi/")[1]
        if path == "members":
            return self.directory(request)
        with closing(sqlite3.connect(self.directory.path, timeout=0.5)) as db:
            db.execute("BEGIN IMMEDIATE")
        self.calls.append(path)
        data: dict
        if path == "usage/quota-cycle":
            assert request.method == "GET"
            self.cycle_started.set()
            await self.cycle_release.wait()
            data = self.cycle
        else:
            assert request.method == "POST"
            body = json.loads(request.content)
            users = body["userIds"]
            invalid = [uid for uid in users if UUID(uid).int in self.invalid]
            if path == "usage/members/limit-query":
                self.targets.extend(UUID(uid).int for uid in users)
                self.paused.set()
                await self.release.wait()
                rows = [
                    {
                        "userId": uid,
                        "operator": "上游操作人",
                        **self.limits.get(UUID(uid).int, {"cycleLimit": 100}),
                    }
                    for uid in users
                    if uid not in invalid and UUID(uid).int not in self.missing
                ]
            else:
                assert path == "usage/members/query"
                assert body["startTime"] == self.cycle["cycleStart"]
                rows = [
                    {
                        "userId": uid,
                        "cycleLimit": 123,
                        **(
                            {}
                            if UUID(uid).int == 6
                            else {"totalUsed": 0 if UUID(uid).int == 3 else 1.25}
                        ),
                    }
                    for uid in users
                ]
            data = {
                "pageNum": 1,
                "pageSize": body["pageSize"],
                "totalCount": len(rows) + int(self.broken),
                "items": rows,
                "invalidUserIds": invalid,
            }
            if path == "usage/members/query" and self.summary is not None:
                data.update(self.summary)
        rid = self.cycle_request_id if path == "usage/quota-cycle" else path.split("/")[-1]
        return httpx.Response(200, json={"code": 0, "data": data, "requestId": rid})


@pytest.fixture
async def api(
    owner: Browser, remote: Directory, directory: DirectorySync, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Upstream]:
    monkeypatch.setattr(owner.auth, "quota_write_enabled", True)
    mock = Upstream(remote)
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(mock)) as http:
        client = CodeBuddyClient(http, "demo", remote.token, profile=get_profile("e1-20261215"))
        monkeypatch.setattr(directory, "client", client)
        yield mock


async def preview(browser: Browser, members: list[int] | None = None) -> dict:
    response = await browser.http.post(PREVIEWS, json=INPUT | {"memberIds": members or [2]})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["data"]


async def confirm(browser: Browser, pid: int, key: str = "first") -> httpx.Response:
    return await browser.http.post(
        OPERATIONS, json={"previewId": pid, "execute": True}, headers={"Idempotency-Key": key}
    )


def conflict(response: httpx.Response, code: str) -> None:
    assert response.status_code == 409 and response.json()["error"]["code"] == code


async def test_batch_snapshot_and_audit(
    owner: Browser, api: Upstream, directory: DirectorySync
) -> None:
    api.invalid.add(8)
    api.missing.add(9)
    del api.directory.rows[10]
    await directory.sync()
    response = await owner.http.post(PREVIEWS, json=INPUT | {"memberIds": list(range(2, 11))})
    assert response.status_code == 200 and "上游操作人" not in response.text
    data = response.json()["data"]
    assert data["canConfirm"] and data["readyCount"] == 3 and data["reason"] == "项目周期调整"
    assert api.targets == [2, 3, 5, 6, 7, 8, 9]
    rows = data["items"]
    assert [r["status"] for r in rows] == [
        "ready",
        "unchanged",
        "invalid",
        "unknown",
        "ready",
        "ready",
        "invalid",
        "unknown",
        "invalid",
    ]
    assert [(r["oldLimit"], r["newLimit"], r["difference"], r["totalUsed"]) for r in rows[:2]] == [
        (100, 50, -50, "1.25"),
        (50, 50, 0, "0"),
    ]
    assert rows[4]["oldLimitType"] == rows[5]["oldLimitType"] == "unlimited"
    assert rows[4]["totalUsed"] is None and rows[4]["difference"] is None
    api.limits[2] = {"cycleLimit": 3}
    api.calls.clear()
    get = await owner.http.get(f"{PREVIEWS}/{data['id']}")
    assert get.json()["data"] == data and not api.calls
    queued = await confirm(owner, data["id"])
    assert queued.status_code == 202 and queued.headers["cache-control"] == "no-store"
    assert queued.json()["data"]["status"] == "queued"
    assert api.calls == ["usage/quota-cycle"]
    reopened = (await owner.http.get(f"{PREVIEWS}/{data['id']}")).json()["data"]
    assert (
        not reopened["canConfirm"]
        and reopened["operationId"] == queued.json()["data"]["operationId"]
    )
    with Session(directory.engine) as db:
        assert sorted(db.scalars(select(QuotaOperationItem.member_id))) == [2, 6, 7]
        saved = db.get_one(QuotaPreview, data["id"])
        assert saved.upstream_requests == {
            "cycle": "quota-cycle",
            "limits": ["limit-query"],
            "usage": ["query"],
        }
        logs = db.scalars(select(QuotaAudit).order_by(QuotaAudit.id)).all()
        assert [(log.action, log.actor_id, log.actor_role, log.request_id) for log in logs] == [
            ("preview", 1, "super_admin", response.json()["requestId"]),
            ("confirm", 1, "super_admin", queued.json()["requestId"]),
        ]


async def test_unlimited_and_empty(owner: Browser, api: Upstream) -> None:
    body = {"memberIds": [6, 7, 4], "limitType": "unlimited", "reason": "临时调整"}
    result = (await owner.http.post(PREVIEWS, json=body)).json()["data"]
    assert not result["canConfirm"] and result["readyCount"] == 0
    conflict(await confirm(owner, result["id"]), "NO_TARGETS")
    body["memberIds"] = [2]
    data = (await owner.http.post(PREVIEWS, json=body)).json()["data"]
    row = data["items"][0]
    assert row["newLimit"] is row["difference"] is None and row["limitType"] == "unlimited"
    assert (await confirm(owner, data["id"])).status_code == 202


async def test_p5_before_reads_and_confirmation(
    owner: Browser, admin: Browser, api: Upstream, directory: DirectorySync
) -> None:
    pid = (await preview(owner))["id"]
    api.calls.clear()
    guest = Browser(owner.auth)
    async with guest.http:
        for browser, status in ((guest, 401), (admin, 403)):
            assert (await browser.http.post(PREVIEWS, json=INPUT)).status_code == status
            assert (await browser.http.get(f"{PREVIEWS}/{pid}")).status_code == status
            assert (await confirm(browser, pid)).status_code == status
            assert (await browser.http.post(OPERATIONS, json={})).status_code == status
        await guest.prepare()
        assert (await confirm(guest, pid)).status_code == 401
    assert (
        await owner.http.post(PREVIEWS, json=INPUT, headers={"Origin": "null"})
    ).status_code == 403
    assert not api.calls
    with Session(directory.engine) as db:
        assert not db.scalar(select(QuotaOperation))
        assert not db.scalar(select(QuotaOperationItem))
        assert len(db.scalars(select(QuotaAudit)).all()) == 1


async def test_only_creator_and_keys_scoped_to_creator(owner: Browser, api: Upstream) -> None:
    aid = await owner.open(role="super_admin")
    second = Browser(owner.auth)
    async with second.http:
        await second.consume(await owner.link(aid))
        await second.login(ADMIN)
        pid = (await preview(owner))["id"]
        assert (await second.http.get(f"{PREVIEWS}/{pid}")).status_code == 404
        assert (await confirm(second, pid)).status_code == 404
        assert (await confirm(owner, pid)).status_code == 202
        assert (await confirm(second, pid)).status_code == 404
        other = (await preview(second, [1]))["id"]
        assert (await confirm(second, other)).status_code == 202
        assert (await confirm(owner, other)).status_code == 404
        conflict(await confirm(second, (await preview(second))["id"], "other"), "TARGET_OCCUPIED")


async def test_invalid_input_and_foreign_objects(owner: Browser, api: Upstream) -> None:
    http = owner.http
    for change in (
        {"memberIds": []},
        {"memberIds": [1, 1]},
        {"memberIds": [True]},
        {"departmentId": 1},
        {"memberIds": None},
        {"newLimit": True},
        {"newLimit": 1.5},
        {"newLimit": "2"},
        {"newLimit": 0},
        {"newLimit": 10**9},
        {"limitType": "unlimited"},
        {"reason": "　"},
        {"reason": "x" * 501},
        {"reason": "\x00开头"},
        {"reason": "中\x00间"},
        {"reason": "结尾\x00"},
        {"enterpriseId": "other"},
    ):
        assert (await http.post(PREVIEWS, json=INPUT | change)).status_code == 422
    assert (await http.post(PREVIEWS, json=INPUT | {"memberIds": [1, 999]})).status_code == 404
    assert (
        await http.post(PREVIEWS, json=INPUT | {"memberIds": None, "departmentId": 999})
    ).status_code == 404
    for key in ("", "x y", "x" * 129):
        assert (await confirm(owner, 1, key)).status_code == 422
    assert (await http.post(OPERATIONS, json={"previewId": 1})).status_code == 422
    for body in ({"previewId": True}, {"previewId": 1, "newLimit": 1}):
        result = await http.post(OPERATIONS, json=body, headers={"Idempotency-Key": "a"})
        assert result.status_code == 422
    assert not api.calls


async def test_concurrent_replay_and_partial_overlap(owner: Browser, api: Upstream) -> None:
    one = (await preview(owner, [1, 2]))["id"]
    two = (await preview(owner, [2, 6]))["id"]
    api.calls.clear()
    replies = await asyncio.gather(*(confirm(owner, one) for _ in range(5)))
    assert all(
        r.status_code == 202 and r.json()["data"] == replies[0].json()["data"] for r in replies
    )
    assert api.calls and set(api.calls) == {"usage/quota-cycle"}
    api.calls.clear()
    conflict(await confirm(owner, one, "new"), "PREVIEW_CONSUMED")
    conflict(await confirm(owner, two), "IDEMPOTENCY_CONFLICT")
    overlap = await confirm(owner, two, "new")
    conflict(overlap, "TARGET_OCCUPIED")
    assert overlap.json()["error"]["memberIds"] == [2]
    assert not api.calls
    with closing(sqlite3.connect(api.directory.path)) as db:
        assert db.execute("SELECT count(*) FROM quota_operations").fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM quota_audit_logs WHERE action='confirm'"
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT member_id FROM quota_operation_items ORDER BY member_id"
        ).fetchall() == [(1,), (2,)]
    assert (await confirm(owner, (await preview(owner, [6]))["id"], "new")).status_code == 202


@pytest.mark.parametrize("table", ["quota_operation_items", "quota_audit_logs"])
async def test_concurrent_distinct_previews_and_retry_after_rollback(
    owner: Browser, api: Upstream, table: str
) -> None:
    a, b = [(await preview(owner))["id"] for _ in range(2)]
    with closing(sqlite3.connect(api.directory.path)) as db:
        db.executescript(f"""CREATE TRIGGER reject_item BEFORE INSERT ON {table}
                            BEGIN SELECT RAISE(ABORT, 'interrupt'); END;""")
        assert (await confirm(owner, a, "a")).status_code == 503
        assert db.execute("SELECT count(*) FROM quota_operations").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM quota_operation_items").fetchone() == (0,)
        assert db.execute(
            "SELECT count(*) FROM quota_audit_logs WHERE action='confirm'"
        ).fetchone() == (0,)
        db.execute("DROP TRIGGER reject_item")
    first, second = await asyncio.gather(confirm(owner, a, "a"), confirm(owner, b, "b"))
    assert sorted([first.status_code, second.status_code]) == [202, 409]
    conflict(first if second.status_code == 202 else second, "TARGET_OCCUPIED")


async def test_deadline_is_independent_and_expired_requires_new_preview(
    owner: Browser, api: Upstream, directory: DirectorySync
) -> None:
    clock = api.directory
    data = await preview(owner, [1, 2])
    clock.now += timedelta(minutes=2)
    before = clock.now
    original = (await confirm(owner, data["id"])).json()["data"]
    assert original["confirmedAt"] == timestamp(before)
    assert original["queueDeadline"] == timestamp(before + timedelta(minutes=10))
    api.calls.clear()
    clock.now += timedelta(minutes=10)
    owner.auth.integration_version = "changed"
    assert (await confirm(owner, data["id"])).json()["data"] == original
    clock.now += timedelta(microseconds=1)
    expired = original | {"status": "expired"}
    for _ in range(2):
        assert (await confirm(owner, data["id"])).json()["data"] == expired
    conflict(await confirm(owner, data["id"], "again"), "PREVIEW_CONSUMED")
    assert not api.calls
    with Session(directory.engine) as db:
        assert db.get_one(QuotaOperation, original["operationId"]).started_at is None
        assert [(i.status, i.released_at) for i in db.scalars(select(QuotaOperationItem))] == [
            ("not_sent", timestamp(clock.now))
        ] * 2
        assert list(db.scalars(select(QuotaAudit.action).order_by(QuotaAudit.id))) == [
            "preview",
            "confirm",
            "expired",
        ]
    fresh = await preview(owner, [2])
    conflict(await confirm(owner, fresh["id"]), "IDEMPOTENCY_CONFLICT")
    result = await confirm(owner, fresh["id"], "again")
    assert (
        result.status_code == 202
        and result.json()["data"]["operationId"] != original["operationId"]
    )


async def test_expired_target_released_for_new_confirmation_without_replay(
    owner: Browser, api: Upstream
) -> None:
    pid = (await preview(owner))["id"]
    assert (await confirm(owner, pid)).status_code == 202
    api.directory.now += timedelta(minutes=10, seconds=1)
    new = (await preview(owner))["id"]
    assert (await confirm(owner, new, "second")).status_code == 202
    assert (await confirm(owner, pid)).json()["data"]["status"] == "expired"


async def test_invalid_cycle_and_incomplete_limits(owner: Browser, api: Upstream) -> None:
    api.cycle.update(cycleStart="", cycleEnd="", nextCycleStart="")
    conflict(await owner.http.post(PREVIEWS, json=INPUT), "NO_CURRENT_CYCLE")
    api.cycle["cycleStart"] = "invalid"
    assert (await owner.http.post(PREVIEWS, json=INPUT)).status_code == 503
    assert api.targets == []
    api.cycle = CYCLE.copy()
    api.broken = True
    assert (await owner.http.post(PREVIEWS, json=INPUT)).status_code == 503
    assert (await owner.http.get(f"{PREVIEWS}/1")).status_code == 404


async def test_expiry_config_and_cycle_boundary(owner: Browser, api: Upstream) -> None:
    data = await preview(owner)
    owner.auth.integration_version = "new"
    conflict(await confirm(owner, data["id"]), "CONFIG_CHANGED")
    owner.auth.integration_version = "1"
    client = owner.auth.directory.client
    client.profile = get_profile("default")
    conflict(await confirm(owner, data["id"]), "CONFIG_CHANGED")
    client.profile = get_profile("e1-20261215")
    api.directory.now += timedelta(minutes=10)
    conflict(await confirm(owner, data["id"]), "PREVIEW_EXPIRED")
    api.cycle.update(
        cycleEnd="2026-12-16T09:40:59+08:00", nextCycleStart="2026-12-16T09:41:00+08:00"
    )
    almost = await preview(owner)
    assert almost["expiresAt"] == almost["endExclusive"]
    api.directory.now += timedelta(minutes=1)
    conflict(await confirm(owner, almost["id"]), "PREVIEW_EXPIRED")
    conflict(await owner.http.post(PREVIEWS, json=INPUT), "NO_CURRENT_CYCLE")


async def test_department_snapshot_and_changes(owner: Browser, api: Upstream) -> None:
    http = owner.http
    did = (await http.post("departments", json={"name": "甲处"})).json()["data"]["id"]
    body = {"departmentId": did, "reason": "临时调整", "limitType": "unlimited"}

    async def assign(*members: int) -> None:
        transfer = {
            "departmentId": did,
            "reason": "分工",
            "members": [{"memberId": mid, "version": 1} for mid in members],
        }
        assert (await http.post("department-assignments", json=transfer)).status_code == 200

    await assign(2, 3, 4)
    data = (await http.post(PREVIEWS, json=body)).json()["data"]
    assert [r["memberId"] for r in data["items"]] == [2, 3, 4] and data["readyCount"] == 2
    await assign(5)
    conflict(await confirm(owner, data["id"]), "MEMBER_CHANGED")
    saved = (await http.get(f"{PREVIEWS}/{data['id']}")).json()["data"]
    assert saved["items"] == data["items"] and not saved["canConfirm"]
    fresh = (await http.post(PREVIEWS, json=body)).json()["data"]
    assert (await confirm(owner, fresh["id"])).status_code == 202


@pytest.mark.parametrize("change", ["logout", "disable", "cycle"])
async def test_verify_again_after_network(owner: Browser, api: Upstream, change: str) -> None:
    if change == "cycle":
        api.cycle.update(
            cycleEnd="2026-12-16T09:30:59+08:00", nextCycleStart="2026-12-16T09:31:00+08:00"
        )
    api.release.clear()
    task = asyncio.create_task(owner.http.post(PREVIEWS, json=INPUT))
    await asyncio.wait_for(api.paused.wait(), timeout=5)
    if change == "logout":
        assert (await owner.http.post("auth/logout")).status_code == 200
    elif change == "disable":
        api.directory.rows[2]["enabled"] = False
        await owner.auth.directory.sync()
    else:
        api.directory.now += timedelta(minutes=1)
    api.release.set()
    result = await task
    assert result.status_code == (401 if change == "logout" else 409)
    with closing(sqlite3.connect(api.directory.path)) as db:
        assert db.execute("SELECT count(*) FROM quota_previews").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM quota_audit_logs").fetchone() == (0,)


async def test_active_index_and_composite_keys(owner: Browser, api: Upstream) -> None:
    a = (await preview(owner))["id"]
    b = (await preview(owner, [2, 6]))["id"]
    assert (await confirm(owner, a)).status_code == 202
    with closing(sqlite3.connect(api.directory.path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        insert = """INSERT INTO quota_operations
            (enterprise_id,actor_id,preview_id,key_digest,request_digest,confirmed_at,
             queue_deadline,status)
            SELECT ?,actor_id,?, ?,request_digest,confirmed_at,queue_deadline,status
            FROM quota_operations WHERE id=1"""
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert, ("other", b, "other"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, ("demo", a, "another"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            key = db.execute("SELECT key_digest FROM quota_operations").fetchone()[0]
            db.execute(insert, ("demo", b, key))
        db.execute(insert, ("demo", b, "other"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(
                """INSERT INTO quota_operation_items
                (enterprise_id,operation_id,preview_id,member_id,status)
                VALUES ('demo',2,?,2,'queued')""",
                (b,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("UPDATE quota_operation_items SET member_id=6")
        for value in ("NULL", "0", "1.5", "1000000000"):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(f"UPDATE quota_previews SET new_limit={value}")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("change", ["cancel", "boundary", "mode", "type", "unavailable"])
async def test_first_confirmation_requires_same_cycle(
    owner: Browser, api: Upstream, change: str
) -> None:
    pid = (await preview(owner))["id"]
    if change == "cancel":
        api.cycle.update(cycleStart="", cycleEnd="", nextCycleStart="")
        assert (await owner.http.get("quota-cycles")).json()["data"]["status"] == "no_subscription"
    elif change == "boundary":
        api.cycle.update(cycleStart="2026-12-02T00:00:00+08:00")
    elif change == "mode":
        api.cycle.update(cycleMode="default")
    elif change == "type":
        api.cycle.update(cycleType="weekly")
    else:
        api.cycle["cycleStart"] = "invalid"
    api.calls.clear()
    response = await confirm(owner, pid)
    if change == "unavailable":
        assert (
            response.status_code == 503 and response.json()["error"]["code"] == "CYCLE_UNAVAILABLE"
        )
    else:
        conflict(response, "CYCLE_CHANGED")
    assert api.calls == ["usage/quota-cycle"]
    with Session(owner.auth.directory.engine) as db:
        assert not db.scalar(select(QuotaOperation))
        assert not db.scalar(select(QuotaOperationItem))
        assert list(db.scalars(select(QuotaAudit.action))) == ["preview"]
    api.cycle = CYCLE.copy()
    api.calls.clear()
    reopened = (await owner.http.get(f"{PREVIEWS}/{pid}")).json()["data"]
    if change == "unavailable":
        assert reopened["canConfirm"]
        assert (await confirm(owner, pid)).status_code == 202
    else:
        assert not reopened["canConfirm"] and reopened["operationId"] is None
        for key in ("first", "another"):
            conflict(await confirm(owner, pid, key), "CYCLE_CHANGED")
        assert not api.calls
        assert (await confirm(owner, (await preview(owner))["id"])).status_code == 202


@pytest.mark.parametrize("change", ["logout", "expiry", "concurrent"])
async def test_recheck_after_confirm_cycle_read(owner: Browser, api: Upstream, change: str) -> None:
    pid = (await preview(owner))["id"]
    api.cycle_started.clear()
    api.cycle_release.clear()
    release = api.cycle_release
    winner = None
    task = asyncio.create_task(confirm(owner, pid))
    await asyncio.wait_for(api.cycle_started.wait(), timeout=5)
    try:
        if change == "logout":
            assert (await owner.http.post("auth/logout")).status_code == 200
        elif change == "expiry":
            api.directory.now += timedelta(minutes=10)
        else:
            # 第一个请求等待读数时，第二个请求已成功入队。迟到的失败不得覆盖重放。
            api.cycle_release = asyncio.Event()
            api.cycle_release.set()
            winner = await confirm(owner, pid)
            assert winner.status_code == 202
            api.cycle["cycleStart"] = "invalid"
    finally:
        release.set()
    result = await task
    if change == "logout":
        assert result.status_code == 401
    elif change == "expiry":
        conflict(result, "PREVIEW_EXPIRED")
    else:
        assert winner is not None
        assert result.status_code == 202 and result.json()["data"] == winner.json()["data"]
    with Session(owner.auth.directory.engine) as db:
        assert len(db.scalars(select(QuotaOperation)).all()) == int(change == "concurrent")


@pytest.mark.parametrize("change", ["rejoin", "reenable"])
async def test_member_version_after_interruption(
    owner: Browser, api: Upstream, directory: DirectorySync, change: str
) -> None:
    pid = (await preview(owner))["id"]
    rows = api.directory.rows
    original = rows[2]
    if change == "rejoin":
        del rows[2]
    else:
        rows[2] = original | {"enabled": False}
    await directory.sync()
    rows[2] = original
    await directory.sync()
    assert not (await owner.http.get(f"{PREVIEWS}/{pid}")).json()["data"]["canConfirm"]
    conflict(await confirm(owner, pid), "MEMBER_CHANGED")
    assert (await confirm(owner, (await preview(owner))["id"])).status_code == 202


@pytest.mark.parametrize("conflicting_row", [False, True])
async def test_invalid_summary_member_never_ready(
    owner: Browser, api: Upstream, conflicting_row: bool
) -> None:
    uid = str(UUID(int=2))
    api.summary = {
        "items": [{"userId": uid, "totalUsed": 1}] if conflicting_row else [],
        "totalCount": 1,
        "invalidUserIds": [uid],
    }
    data = await preview(owner)
    row = data["items"][0]
    assert row["oldLimit"] == 100 and row["totalUsed"] is None
    assert row["status"] == "invalid" and not data["canConfirm"]
    conflict(await confirm(owner, data["id"]), "NO_TARGETS")
    # 同一批内，只有明确无效的人不得入队。另一人仅缺少参考用量。
    api.summary["totalCount"] = 2
    mixed = await preview(owner, [1, 2])
    assert [item["status"] for item in mixed["items"]] == ["ready", "invalid"]
    assert (await confirm(owner, mixed["id"])).status_code == 202
    with Session(owner.auth.directory.engine) as db:
        assert list(db.scalars(select(QuotaOperationItem.member_id))) == [1]


@pytest.mark.parametrize("same_preview", [True, False])
async def test_expiry_survives_conflicting_confirmation(
    owner: Browser, api: Upstream, same_preview: bool
) -> None:
    pid = (await preview(owner))["id"]
    original = (await confirm(owner, pid)).json()["data"]
    api.directory.now += timedelta(minutes=10, seconds=1)
    new = (await preview(owner))["id"]
    responses = []
    for _ in range(2):
        if same_preview:
            response = await confirm(owner, pid, "another")
            conflict(response, "PREVIEW_CONSUMED")
        else:
            response = await confirm(owner, new)
            conflict(response, "IDEMPOTENCY_CONFLICT")
        responses.append(response.json()["requestId"])
    assert responses[0] != responses[1]
    with Session(owner.auth.directory.engine) as db:
        assert list(db.scalars(select(QuotaOperation.status))) == ["expired"]
        item = db.scalars(select(QuotaOperationItem)).one()
        assert item.released_at == timestamp(api.directory.now) and item.status == "not_sent"
        assert list(db.scalars(select(QuotaAudit.action).order_by(QuotaAudit.id))) == [
            "preview",
            "confirm",
            "preview",
            "expired",
        ]
        expired = db.scalars(select(QuotaAudit).where(QuotaAudit.action == "expired")).one()
        assert expired.request_id == responses[0]
    assert (await confirm(owner, new, "second")).status_code == 202
    assert (await confirm(owner, pid)).json()["data"] == original | {"status": "expired"}


async def test_archived_department_invalidates_preview(owner: Browser, api: Upstream) -> None:
    http = owner.http
    did = (await http.post("departments", json={"name": "待归档处"})).json()["data"]["id"]
    body = {"departmentId": did, "reason": "临时调整", "limitType": "unlimited"}

    async def transfer(target: int | None, version: int) -> None:
        result = await http.post(
            "department-assignments",
            json={
                "departmentId": target,
                "reason": "分工",
                "members": [{"memberId": 2, "version": version}],
            },
        )
        assert result.status_code == 200

    await transfer(did, 1)
    pid = (await http.post(PREVIEWS, json=body)).json()["data"]["id"]
    await transfer(None, 2)
    assert (await http.patch(f"departments/{did}", json={"action": "archive"})).status_code == 200
    assert (await http.post(PREVIEWS, json=body)).status_code == 404
    assert not (await http.get(f"{PREVIEWS}/{pid}")).json()["data"]["canConfirm"]
    conflict(await confirm(owner, pid), "MEMBER_CHANGED")


@pytest.mark.parametrize("malformed", [{"totalCount": -1}, {"pageNum": "1"}, {"items": [{}]}])
async def test_invalid_declaration_survives_failed_page_validation(
    owner: Browser, api: Upstream, malformed: dict
) -> None:
    uid = str(UUID(int=2))
    api.summary = {"invalidUserIds": [uid], "items": [], **malformed}
    single = await preview(owner)
    assert single["items"][0]["status"] == "invalid"
    assert not single["canConfirm"]
    conflict(await confirm(owner, single["id"]), "NO_TARGETS")
    mixed = await preview(owner, [1, 2])
    assert [row["status"] for row in mixed["items"]] == ["ready", "invalid"]
    assert all(row["totalUsed"] is None for row in mixed["items"])
    assert (await confirm(owner, mixed["id"])).status_code == 202
    with Session(owner.auth.directory.engine) as db:
        assert list(db.scalars(select(QuotaOperationItem.member_id))) == [1]


@pytest.mark.parametrize("rid", ["cycle-confirm-2", None, "invalid id"])
async def test_confirmation_audit_freezes_cycle_observation(
    owner: Browser, api: Upstream, rid: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = (await preview(owner))["id"]
    api.directory.now += timedelta(minutes=1)
    api.cycle_request_id = rid
    observed_at = timestamp(api.directory.now)
    read_cycle = UsageReader.cycle

    async def delayed_commit(reader: UsageReader) -> CycleObservation:
        observation = await read_cycle(reader)
        api.directory.now += timedelta(seconds=3)
        return observation

    monkeypatch.setattr(UsageReader, "cycle", delayed_commit)
    response = await confirm(owner, pid)
    assert response.status_code == 202
    api.cycle_request_id = "other-observation"
    api.directory.now += timedelta(seconds=20)
    await owner.http.get("quota-cycles")
    replay = await confirm(owner, pid)
    assert replay.json()["data"] == response.json()["data"]
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaPreview, pid).upstream_requests["cycle"] == "quota-cycle"
        audit = db.scalars(select(QuotaAudit).where(QuotaAudit.action == "confirm")).one()
        assert audit.request_id == response.json()["requestId"] != replay.json()["requestId"]
        assert audit.cycle_request_id == (rid if rid == "cycle-confirm-2" else None)
        assert audit.cycle_observed_at == observed_at
        assert audit.recorded_at == response.json()["data"]["confirmedAt"] != observed_at


async def test_cycle_change_blocks_late_confirmation(owner: Browser, api: Upstream) -> None:
    pid = (await preview(owner))["id"]
    api.cycle_started.clear()
    api.cycle_release.clear()
    release = api.cycle_release
    pending = asyncio.create_task(confirm(owner, pid))
    try:
        await asyncio.wait_for(api.cycle_started.wait(), timeout=5)
        api.cycle_release = asyncio.Event()
        api.cycle_release.set()
        api.cycle.update(cycleStart="", cycleEnd="", nextCycleStart="")
        conflict(await confirm(owner, pid, "changed"), "CYCLE_CHANGED")
        api.cycle = CYCLE.copy()
    finally:
        release.set()
    conflict(await pending, "CYCLE_CHANGED")
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaPreview, pid).cycle_changed_at == timestamp(api.directory.now)
        assert not db.scalar(select(QuotaOperation))


async def test_upgrade_0010_preserves_confirmation_and_occupancy(
    owner: Browser, api: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = (await preview(owner))["id"]
    response = await confirm(owner, pid)
    assert response.status_code == 202
    # 只在临时副本上回退到上一版，模拟库内已有调额、占用和本地审计的升级。
    path = tmp_path / "console.sqlite3"
    with (
        closing(sqlite3.connect(api.directory.path)) as source,
        closing(sqlite3.connect(path)) as db,
    ):
        source.backup(db)
    monkeypatch.setenv("CODEBUDDY_DATA_DIR", str(tmp_path))
    config = Config(ALEMBIC_INI)
    command.downgrade(config, "0010")
    command.upgrade(config, "head")
    command.check(config)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("SELECT id,cycle_changed_at FROM quota_previews").fetchall() == [
            (pid, None)
        ]
        assert db.execute("""SELECT request_id,cycle_request_id,cycle_observed_at
            FROM quota_audit_logs WHERE action='confirm'""").fetchall() == [
            (response.json()["requestId"], None, None)
        ]
        assert db.execute("""SELECT operation_id,member_id,released_at
            FROM quota_operation_items""").fetchall() == [
            (response.json()["data"]["operationId"], 2, None)
        ]
        assert (
            db.execute("""SELECT sql FROM sqlite_master
            WHERE name='uq_quota_member_active'""")
            .fetchone()[0]
            .endswith("WHERE released_at IS NULL")
        )
