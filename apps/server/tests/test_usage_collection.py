"""M2-02 / P2。用真实查询路由、E1 客户端、模拟 HTTP 与临时 SQLite 验证采集。"""

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from conftest import Browser, Directory
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_departments import MOVE, create, transfer

from app.accounts.lifecycle import timestamp
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.integrations.codebuddy.usage import ReadProfile
from app.usage import collector, executor
from app.usage.models import UsageDayCoverage, UsageEvent, UsageQuery

pytestmark = pytest.mark.anyio
PATH = "usage/queries"
HISTORY = {
    "startAt": "2026-12-15T00:00+08:00",
    "endExclusive": "2026-12-16T00:00+08:00",
    "memberIds": [1],
}


def row(amount: int | float = 1, when: str = "2026-12-15 12:00:00", **extra: object) -> dict:
    return {
        "principalType": "user",
        "userId": str(UUID(int=1)),
        "creditConsumed": amount,
        "usageTime": when,
        **extra,
    }


class Upstream:
    def __init__(self, directory: Directory) -> None:
        self.directory = directory
        self.items = [row()]
        self.zero = True
        self.calls: list[dict] = []
        self.summaries: list[dict] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.advance = timedelta()
        self.detail_advance: timedelta | None = None
        self.summary_advance: timedelta | None = None
        self.summary_fail_once = False

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return self.directory(request)
        with closing(sqlite3.connect(self.directory.path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
        body = json.loads(request.content)
        is_detail = request.url.path.endswith("/usage/members/detail")
        if is_detail:
            self.calls.append(body)
            self.started.set()
            await self.release.wait()
            items = self.items
        else:
            assert request.url.path.endswith("/usage/members/query")
            self.summaries.append(body)
            items = (
                [{"userId": uid, "totalUsed": 0} for uid in body["userIds"]] if self.zero else []
            )
        advance = self.detail_advance if is_detail else self.summary_advance
        self.directory.now += self.advance if advance is None else advance
        if not is_detail and self.summary_fail_once:
            self.summary_fail_once = False
            return httpx.Response(429, headers={"Retry-After": "0"})
        data = {
            "pageNum": 1,
            "pageSize": body["pageSize"],
            "totalCount": len(items),
            "items": items,
        }
        return httpx.Response(200, json={"code": 0, "data": data})


@pytest.fixture
async def upstream(
    owner: Browser, remote: Directory, directory: DirectorySync, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Upstream]:
    api = Upstream(remote)
    owner.confirmation_time = "00:00"
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(api)) as http:
        client = CodeBuddyClient(http, "demo", remote.token, profile=get_profile("e1-20261215"))
        monkeypatch.setattr(directory, "client", client)
        yield api


@pytest.fixture
async def e1(owner: Browser, upstream: Upstream) -> AsyncIterator[Upstream]:
    async with executor.running(owner.auth):
        yield upstream


async def submit(browser: Browser, **changes: object) -> dict:
    response = await browser.http.post(PATH, json=HISTORY | changes)
    assert response.status_code == 200
    return response.json()["data"]


async def read(browser: Browser, qid: int) -> dict:
    response = await browser.http.get(f"{PATH}/{qid}")
    assert response.status_code == 200
    return response.json()["data"]


async def finished(browser: Browser, query: dict) -> dict:
    async with asyncio.timeout(5):
        while query["status"] in ("queued", "running"):
            assert query["report"] is None
            await asyncio.sleep(0.01)
            query = await read(browser, query["id"])
    return query


def test_confirmation_time_is_on_the_following_beijing_day() -> None:
    usage_day = date(2026, 12, 18)
    before = datetime(2026, 12, 18, 18, 59, tzinfo=UTC)
    at = datetime(2026, 12, 18, 19, 0, tzinfo=UTC)
    assert not collector._confirmed(usage_day, before, "03:00")
    assert collector._confirmed(usage_day, at, "03:00")


async def test_scope_only_and_empty_have_no_pending_job(owner: Browser) -> None:
    scope = await submit(owner)
    assert scope["status"] == "scope_only" and scope["report"] is None
    empty = await submit(owner, memberIds=[])
    assert empty["status"] == "complete" and empty["report"]["members"] == []
    executor.recover_running(owner.auth.directory.engine)
    assert await read(owner, scope["id"]) == scope


async def test_returns_id_before_reading_and_serializes_same_day(
    owner: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    e1.release.clear()
    e1.items = [row(10**20, recordId="same"), row(1e-8, recordId="same")]
    async with asyncio.timeout(5):
        first = await submit(owner)
        assert first["status"] == "queued" and first["report"] is None
        await e1.started.wait()
        assert (await read(owner, first["id"]))["status"] == "running"
        second = await submit(owner)
        assert (await read(owner, second["id"]))["status"] == "queued"
        assert len(e1.calls) == 1
    e1.release.set()
    for query in (first, second):
        result = await finished(owner, query)
        assert result["status"] == "complete"
        assert result["report"]["totalUsed"] == "100000000000000000000.00000001"
    assert (await submit(owner))["status"] == "complete"
    assert len(e1.calls) == 1
    with Session(directory.engine) as db:
        coverage = db.scalars(select(UsageDayCoverage)).one()
        assert coverage.event_count == 2
        assert json.loads(coverage.evidence) == {"type": "detail", "profile": "e1-20261215"}
        assert db.scalar(select(func.count()).select_from(UsageEvent)) == 2
        assert not any(db.scalars(select(UsageQuery.session_digest)))


@pytest.mark.parametrize("failure", ["precision", "after_insert", "missing_zero"])
async def test_failure_through_post_rolls_back_all_new_rows(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync, failure: str
) -> None:
    initial = await finished(owner, await submit(owner))
    assert initial["status"] == "complete"
    inserted = []
    if failure == "precision":
        e1.items = [row(1e-9, "2026-12-14 12:00:00")]
        reason = "用量精度异常"
    elif failure == "missing_zero":
        e1.items = []
        e1.zero = False
        reason = "无法核实零用量"
    else:
        e1.items = [row(1, "2026-12-14 12:00:00")]
        reason = "用量采集失败，请重新查询"

        @event.listens_for(directory.engine, "after_cursor_execute")
        def break_commit(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("INSERT INTO usage_events"):
                inserted.append(cursor.rowcount)
                raise RuntimeError("模拟写入后中断，不能向页面暴露异常原文")

    query = await submit(owner, startAt="2026-12-14T00:00+08:00")
    failed = await finished(owner, query)
    assert failed["status"] == "failed" and failed["failureReason"] == reason
    assert failed["report"] is failed["collectedStart"] is failed["collectedEnd"] is None
    if failure == "after_insert":
        assert inserted == [1]
    with closing(sqlite3.connect(remote.path)) as db:
        assert db.execute(
            """SELECT status, failure_reason, report, collected_start, collected_end,
                            session_digest FROM usage_queries WHERE id=?""",
            (failed["id"],),
        ).fetchone() == ("failed", reason, None, None, None, None)
        assert db.execute("SELECT usage_date FROM usage_day_coverage").fetchall() == [
            ("2026-12-15",)
        ]
        assert db.execute("SELECT usage_time_raw FROM usage_events").fetchall() == [
            ("2026-12-15 12:00:00",)
        ]
    assert await read(owner, initial["id"]) == initial


async def test_zero_summary_and_mixed_sampling(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    directory.client.profile = ReadProfile(e1_details=True)
    version = directory.client.profile.version
    e1.items = []
    first = await finished(owner, await submit(owner))
    assert first["report"]["totalUsed"] == "0.00000000"
    assert len(e1.summaries) == 1
    with Session(directory.engine) as db:
        coverage = db.scalars(select(UsageDayCoverage)).one()
        assert coverage.event_count == 0 and coverage.total_consumed == "0.00000000"
        assert json.loads(coverage.evidence) == {"type": "zero_summary", "profile": version}
    remote.now += timedelta(minutes=2)
    e1.items = [row(2, "2026-12-14 12:00:00")]
    start = "2026-12-14T00:00+08:00"
    mixed = await finished(owner, await submit(owner, startAt=start))
    repeat = await submit(owner, startAt=start)
    assert len(e1.calls) == 2
    for result in (mixed, repeat):
        assert result["status"] == "complete" and result["report"]["totalUsed"] == "2.00000000"
        assert (
            result["collectedStart"]
            == first["collectedStart"]
            == "2026-12-16T01:30:00.000000+00:00"
        )
        assert result["collectedEnd"] == timestamp(remote.now)


async def test_sampling_range_survives_reuse_and_mixed_refresh(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    owner.confirmation_time = "00:00"
    e1.advance = timedelta(minutes=2)
    first = await finished(owner, await submit(owner))
    assert first["collectedStart"] == "2026-12-16T01:30:00.000000+00:00"
    assert first["collectedEnd"] == "2026-12-16T01:32:00.000000+00:00"

    reused = await submit(owner)
    assert reused["collectedStart"] == first["collectedStart"]
    assert reused["collectedEnd"] == first["collectedEnd"]

    e1.advance = timedelta(minutes=1)
    e1.items = [row(2, "2026-12-14 12:00:00")]
    mixed = await finished(
        owner,
        await submit(
            owner, startAt="2026-12-14T00:00+08:00", endExclusive="2026-12-16T00:00+08:00"
        ),
    )
    assert mixed["collectedStart"] == first["collectedStart"]
    assert mixed["collectedEnd"] == "2026-12-16T01:33:00.000000+00:00"

    repeat = await submit(
        owner, startAt="2026-12-14T00:00+08:00", endExclusive="2026-12-16T00:00+08:00"
    )
    assert repeat["collectedStart"] == mixed["collectedStart"]
    assert repeat["collectedEnd"] == mixed["collectedEnd"]
    with Session(directory.engine) as db:
        ranges = db.execute(
            select(
                UsageDayCoverage.usage_date,
                UsageDayCoverage.collected_start,
                UsageDayCoverage.collected_end,
            ).order_by(UsageDayCoverage.usage_date)
        ).all()
    assert ranges == [
        ("2026-12-14", "2026-12-16T01:32:00.000000+00:00", "2026-12-16T01:33:00.000000+00:00"),
        ("2026-12-15", "2026-12-16T01:30:00.000000+00:00", "2026-12-16T01:32:00.000000+00:00"),
    ]


async def test_zero_summary_keeps_evidence_when_response_crosses_midnight(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    from app.accounts.models import LoginSession

    owner.confirmation_time = "00:00"
    remote.now = datetime(2026, 12, 16, 15, 59, 59, tzinfo=UTC)
    with Session(directory.engine) as db, db.begin():
        for login in db.scalars(select(LoginSession)):
            login.idle_until = login.expires_at = timestamp(remote.now + timedelta(hours=1))
    e1.items = []
    e1.detail_advance = timedelta()
    e1.summary_advance = timedelta(seconds=2)
    query = await submit(
        owner, startAt="2026-09-19T00:00+08:00", endExclusive="2026-09-20T00:00+08:00"
    )
    result = await finished(owner, query)
    assert result["status"] == "complete"
    assert result["report"]["totalUsed"] == "0.00000000"
    assert len(e1.summaries) == 1


async def test_zero_summary_does_not_retry_after_rolling_limit(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    from app.accounts.models import LoginSession

    owner.confirmation_time = "00:00"
    remote.now = datetime(2026, 12, 16, 15, 59, 59, tzinfo=UTC)
    with Session(directory.engine) as db, db.begin():
        for login in db.scalars(select(LoginSession)):
            login.idle_until = login.expires_at = timestamp(remote.now + timedelta(hours=1))
    e1.items = []
    e1.summary_fail_once = True
    e1.summary_advance = timedelta(seconds=2)
    query = await submit(
        owner, startAt="2026-09-18T00:00+08:00", endExclusive="2026-09-19T00:00+08:00"
    )
    result = await finished(owner, query)
    assert result["status"] == "failed" and "90 天" in result["failureReason"]
    assert len(e1.summaries) == 1


@pytest.mark.parametrize("confirmation", [None, "00:00"])
async def test_uncovered_historical_minutes_need_midnight_in_range(
    owner: Browser, e1: Upstream, confirmation: str | None
) -> None:
    owner.confirmation_time = confirmation
    query = await submit(
        owner, startAt="2026-09-17T10:00+08:00", endExclusive="2026-09-17T12:00+08:00"
    )
    result = await finished(owner, query)
    assert result["status"] == "failed" and "90 天" in result["failureReason"]
    assert not e1.calls and not e1.summaries


async def test_no_confirmation_does_not_enable_permanent_storage(
    owner: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    owner.confirmation_time = None
    e1.items = [row(1, "2026-09-18 10:00:00")]
    query = await submit(
        owner, startAt="2026-09-18T10:00+08:00", endExclusive="2026-09-18T12:00+08:00"
    )
    assert (await finished(owner, query))["status"] == "complete"
    assert e1.calls[0]["timeRange"]["startTime"] == "2026-09-18T10:00:00+08:00"
    with Session(directory.engine) as db:
        assert db.scalar(select(UsageDayCoverage)) is db.scalar(select(UsageEvent)) is None


async def test_event_round_trip_and_partial_day_scientific_notation(
    owner: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    owner.confirmation_time = "03:00"
    e1.items = [
        row(
            1e72,
            "2026-12-15 00:30:00",
            recordId="missing-name",
            departmentInfo={"departmentName": "上游处"},
        ),
        row(2, "2026-12-15 01:30:00", recordId="null-name", userName=None),
        row(3, "2026-12-15 02:30:00", recordId="empty-name", userName=""),
    ]
    window = {"startAt": "2026-12-15T01:30+08:00", "endExclusive": "2026-12-15T02:30+08:00"}
    initial = await finished(owner, await submit(owner, **window))
    assert initial["status"] == "complete"
    assert initial["report"]["totalUsed"] == "2.00000000"
    assert (await submit(owner, **window))["report"] == initial["report"]
    assert (await submit(owner))["report"]["totalUsed"] == f"{10**72 + 5}.00000000"
    assert len(e1.calls) == 1 and e1.calls[0]["timeRange"] == {
        "startTime": "2026-12-15T00:00:00+08:00",
        "endTime": "2026-12-15T23:59:59+08:00",
    }
    with Session(directory.engine) as db:
        coverage = db.scalars(select(UsageDayCoverage)).one()
        events = list(db.scalars(select(UsageEvent).order_by(UsageEvent.id)))
        assert coverage.usage_date == "2026-12-15"
        assert coverage.total_consumed == f"{10**72 + 5}.00000000"
        assert events[0].credit_consumed == format(Decimal("1e72"), ".8f")
        assert [event.usage_time_raw for event in events] == [r["usageTime"] for r in e1.items]
        assert events[0].usage_time == "2026-12-14T16:30:00.000000+00:00"
        assert json.loads(events[0].department_info or "") == {"departmentName": "上游处"}
        assert [event.user_name for event in events] == [None, None, ""]
        assert ["userName" in event.missing_fields for event in events] == [True, False, False]
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(
                UsageDayCoverage(
                    enterprise_id="demo",
                    member_id=1,
                    usage_date="2026-12-15",
                    event_count=0,
                    total_consumed="0.00000000",
                    collected_at=coverage.collected_at,
                    evidence=coverage.evidence,
                )
            )
            db.flush()


async def test_queue_survives_shutdown_and_restart(
    owner: Browser, upstream: Upstream, directory: DirectorySync
) -> None:
    upstream.release.clear()
    async with executor.running(owner.auth):
        first = await submit(owner)
        await asyncio.wait_for(upstream.started.wait(), timeout=5)
        second = await submit(owner)
        assert second["status"] == "queued"
    assert (await read(owner, first["id"]))["status"] == "failed"
    with Session(directory.engine) as db, db.begin():
        # 模拟强制退出，运行中查询未能完成正常关闭收尾。
        interrupted = db.get_one(UsageQuery, first["id"])
        interrupted.status = "running"
        interrupted.failure_reason = None
    executor.recover_running(directory.engine)
    assert (await read(owner, first["id"]))["failureReason"] == executor.INTERRUPTED
    assert (await read(owner, second["id"]))["status"] == "queued"
    upstream.release.set()
    owner.auth.usage_ready.clear()
    async with executor.running(owner.auth):
        assert (await finished(owner, second))["status"] == "complete"
    assert len(upstream.calls) == 2


async def test_revoked_while_running_and_waiting(
    owner: Browser, admin: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    group = await create(owner, "甲处")
    assert (await owner.http.post(MOVE, json=transfer(group, (2, 1)))).status_code == 200
    admin.confirmation_time = "00:00"
    e1.release.clear()
    e1.items = [row(userId=str(UUID(int=2)))]
    first = await submit(admin, memberIds=[2])
    await asyncio.wait_for(e1.started.wait(), timeout=5)
    second = await submit(admin, memberIds=[2])
    assert (await owner.http.post(MOVE, json=transfer(None, (2, 2)))).status_code == 200
    e1.release.set()
    for query in (first, second):
        response = await admin.http.get(f"{PATH}/{query['id']}")
        assert response.status_code == 401 and "failureReason" not in response.text
        failed = await finished(owner, query)
        assert failed["status"] == "failed" and "失效" in failed["failureReason"]
        assert failed["report"] is None
    assert len(e1.calls) == 1
    with Session(directory.engine) as db:
        assert db.scalar(select(UsageDayCoverage)) is db.scalar(select(UsageEvent)) is None
        assert not any(db.scalars(select(UsageQuery.session_digest)))


async def test_waiting_session_expires_before_claim(
    owner: Browser, upstream: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    pending = await submit(owner)
    remote.now += timedelta(minutes=31)
    async with executor.running(owner.auth):
        async with asyncio.timeout(5):
            while True:
                with Session(directory.engine) as db:
                    saved = db.get_one(UsageQuery, pending["id"])
                    if saved.status == "failed":
                        assert saved.session_digest is None and saved.report is None
                        break
                await asyncio.sleep(0.01)
    assert not upstream.calls


async def test_conflicting_coverage_replaces_staged_amount_and_sample(
    owner: Browser,
    e1: Upstream,
    directory: DirectorySync,
) -> None:
    e1.release.clear()
    first = await submit(owner)
    await asyncio.wait_for(e1.started.wait(), timeout=5)
    sample = "2026-12-16T01:00:00.000000+00:00"
    with Session(directory.engine) as db, db.begin():
        db.add(
            UsageDayCoverage(
                enterprise_id="demo",
                member_id=1,
                usage_date="2026-12-15",
                event_count=0,
                total_consumed="0.00000000",
                collected_at=sample,
                evidence=json.dumps({"type": "zero_summary", "profile": "old"}),
            )
        )
    e1.release.set()
    result = await finished(owner, first)
    assert result["report"]["totalUsed"] == "0.00000000"
    assert result["collectedStart"] == result["collectedEnd"] == sample
    with Session(directory.engine) as db:
        assert db.scalar(select(UsageEvent)) is None


async def test_cancelled_post_after_commit_still_wakes_queue(
    owner: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    from threading import Event

    committed = asyncio.Event()
    loop = asyncio.get_running_loop()
    release = Event()

    @event.listens_for(directory.engine, "after_cursor_execute")
    def track(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO usage_queries"):
            conn.info["creating"] = True

    @event.listens_for(directory.engine, "checkin")
    def delay_reply(connection, record):
        if record.info.pop("creating", False):
            loop.call_soon_threadsafe(committed.set)
            assert release.wait(5)

    task = asyncio.create_task(submit(owner))
    try:
        await asyncio.wait_for(committed.wait(), timeout=5)
        # 查询已提交，请求尚未拿到工作线程的返回值。
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    with Session(directory.engine) as db:
        qid = db.scalars(select(UsageQuery.id)).one()
    result = await finished(owner, await read(owner, qid))
    assert result["status"] == "complete" and len(e1.calls) == 1


async def test_page_boundary_rechecks_midnight_without_confirmation(
    owner: Browser,
    e1: Upstream,
    remote: Directory,
    directory: DirectorySync,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 领取时正好允许 9 月 18 日零点，翻页时进入下一秒。
    from app.accounts.models import LoginSession

    owner.confirmation_time = None
    remote.now = datetime(2026, 12, 16, 16, 0, tzinfo=UTC)
    with Session(directory.engine) as db, db.begin():
        for login in db.scalars(select(LoginSession)):
            login.idle_until = login.expires_at = timestamp(remote.now + timedelta(hours=1))
    e1.items = [row(1, "2026-09-18 10:00:00")]
    original = directory.client.detail_page

    async def next_page(*args, **kwargs):
        page, rid = await original(*args, **kwargs)
        remote.now += timedelta(seconds=1)
        return page.model_copy(update={"next_page_token": "another-page"}), rid

    monkeypatch.setattr(directory.client, "detail_page", next_page)
    query = await submit(
        owner, startAt="2026-09-18T10:00+08:00", endExclusive="2026-09-18T12:00+08:00"
    )
    result = await finished(owner, query)
    assert result["status"] == "failed" and "90 天" in result["failureReason"]
    assert len(e1.calls) == 1 and not e1.summaries
