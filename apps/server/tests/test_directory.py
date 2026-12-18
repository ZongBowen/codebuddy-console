import asyncio
import sqlite3
import threading
from collections import deque
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import check_database, open_database
from app.directory import store
from app.directory.models import DirectorySyncRun, Member
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.members import MemberPage
from app.main import app

pytestmark = pytest.mark.anyio
START = datetime(2026, 12, 14, 1, 30, tzinfo=UTC)
type Row = dict[str, object]


def roster(count: int) -> list[Row]:
    return [
        {
            "userId": str(UUID(int=i)),
            "userName": "同名成员",
            "joinedAt": "2026-10-01T08:00:00+08:00",
            "enabled": i != 2,
        }
        for i in range(1, count + 1)
    ]


def page(rows: list[Row], number: int, **changes: object) -> httpx.Response:
    start = (number - 1) * 200
    data = {
        "pageNum": number,
        "pageSize": 200,
        "totalCount": len(rows),
        "items": rows[start : start + 200],
        **changes,
    }
    return httpx.Response(200, json={"code": 0, "requestId": f"req-{number}", "data": data})


class Upstream:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.responses: deque[httpx.Response | Exception] = deque()
        self.pages: list[int] = []
        self.visible: list[tuple[int, str | None, int]] = []
        self.now = START
        self.token = SecretStr(uuid4().hex)

    def add_scan(self, rows: list[Row]) -> None:
        for number in range(1, max(1, (len(rows) + 199) // 200) + 1):
            self.responses.append(page(rows, number))

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/v1/enterprises/demo/openapi/members"
        assert request.headers["Authorization"] == f"Bearer {self.token.get_secret_value()}"
        assert set(request.url.params) == {"pageNum", "pageSize"}
        assert request.url.params["pageSize"] == "200"
        self.pages.append(int(request.url.params["pageNum"]))

        # 上游等待期间，从另一连接抢占写锁，并观察已发布目录与暂存页。
        with closing(sqlite3.connect(self.path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
            self.visible.append(
                db.execute(
                    """SELECT (SELECT count(*) FROM members WHERE present),
                              (SELECT sampled_at FROM directory_sync_runs
                               WHERE status = 'published' ORDER BY id DESC LIMIT 1),
                              (SELECT count(*) FROM directory_sync_items)"""
                ).fetchone()
            )
        response = self.responses.popleft()
        if isinstance(response, Exception):
            raise response
        return response


type SyncSetup = tuple[Engine, DirectorySync, Upstream]


@pytest.fixture
async def setup(migrated_dir: Path) -> AsyncIterator[SyncSetup]:
    upstream = Upstream(migrated_dir / "console.sqlite3")
    with open_database(migrated_dir) as engine:
        async with httpx.AsyncClient(
            base_url="https://mock.invalid/api/v1", transport=httpx.MockTransport(upstream)
        ) as http:
            client = CodeBuddyClient(http, "demo", upstream.token)
            yield engine, DirectorySync(engine, client, clock=lambda: upstream.now), upstream
            assert not upstream.responses
            with engine.connect() as connection:
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM directory_sync_items"
                    ).scalar_one()
                    == 0
                )


def snapshot(engine: Engine) -> tuple[list[tuple], list[tuple]]:
    with engine.connect() as connection:
        members = connection.exec_driver_sql("SELECT * FROM members ORDER BY id")
        runs = connection.exec_driver_sql(
            "SELECT id, total_count, sampled_at FROM directory_sync_runs "
            "WHERE status = 'published' ORDER BY id"
        )
        return [tuple(row) for row in members], [tuple(row) for row in runs]


async def test_cancel_waits_for_start_before_unlock(
    migrated_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    start = store.start

    def paused_start(session: Session, enterprise_id: str) -> int:
        run_id = start(session, enterprise_id)
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(timeout=10)
        return run_id

    monkeypatch.setattr(store, "start", paused_start)
    remote = Upstream(migrated_dir / "console.sqlite3")

    async def synchronize() -> None:
        with open_database(migrated_dir) as engine:
            async with httpx.AsyncClient(
                base_url="https://mock.invalid/api/v1", transport=httpx.MockTransport(remote)
            ) as http:
                await DirectorySync(engine, CodeBuddyClient(http, "demo", remote.token)).sync()

    caller = asyncio.create_task(synchronize())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        caller.cancel()
        done, _ = await asyncio.wait({caller}, timeout=0.1)
        assert not done
        with pytest.raises(RuntimeError, match="数据目录已被占用"):
            with open_database(migrated_dir):
                pytest.fail("数据库步骤未结束就释放了目录锁")
        caller.cancel()
        await asyncio.sleep(0)
        assert not caller.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await caller

    assert remote.pages == []
    with open_database(migrated_dir) as engine, Session(engine) as session:
        run = session.scalars(select(DirectorySyncRun)).one()
        assert run.status == "failed" and run.sampled_at is None
        assert snapshot(engine) == ([], [])


async def test_cancel_one_waiter_keeps_shared_sync(
    setup: SyncSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, service, upstream = setup
    entered = asyncio.Event()
    release = asyncio.Event()
    members = CodeBuddyClient.members

    async def paused_members(client: CodeBuddyClient, number: int) -> tuple[MemberPage, str | None]:
        result = await members(client, number)
        entered.set()
        await release.wait()
        return result

    monkeypatch.setattr(CodeBuddyClient, "members", paused_members)
    upstream.add_scan(roster(2))
    first = asyncio.create_task(service.sync())
    second = asyncio.create_task(service.sync())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first, timeout=2)
        assert not second.done()
        late = asyncio.create_task(service.sync())
        await asyncio.sleep(0)
    finally:
        release.set()
    run_id, same_id = await asyncio.gather(second, late)
    assert run_id == same_id
    assert upstream.pages == [1]
    assert len(snapshot(engine)[1]) == 1


async def test_sync_during_cancellation_starts_a_fresh_run(
    setup: SyncSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, service, upstream = setup
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    stage = store.stage

    def paused_stage(
        session: Session, run_id: int, data: MemberPage, request_id: str | None
    ) -> None:
        stage(session, run_id, data, request_id)
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(timeout=10)

    monkeypatch.setattr(store, "stage", paused_stage)
    upstream.responses.append(page(roster(280), 1))
    upstream.add_scan(roster(2))
    first = asyncio.create_task(service.sync())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        first.cancel()
        await asyncio.sleep(0)
        second = asyncio.create_task(service.sync())
        await asyncio.sleep(0)
        assert not first.done() and not second.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert upstream.pages == [1, 1]
    assert upstream.visible[-1] == (0, None, 0)
    with Session(engine) as session:
        assert list(
            session.scalars(select(DirectorySyncRun.status).order_by(DirectorySyncRun.id))
        ) == ["failed", "published"]
    assert len(snapshot(engine)[0]) == 2


@pytest.mark.parametrize("count", [280, 350])
async def test_publish_once_and_repeat(setup: SyncSetup, count: int) -> None:
    engine, service, upstream = setup
    rows = roster(count)
    upstream.add_scan(rows)
    first, concurrent = await asyncio.gather(service.sync(), service.sync())
    assert first == concurrent
    assert upstream.pages == [1, 2]
    assert upstream.visible == [(0, None, 0), (0, None, 200)]
    before, runs = snapshot(engine)
    stamp = START.isoformat(timespec="microseconds")
    assert runs == [(first, count, stamp)]
    assert len(before) == count
    with Session(engine) as session:
        members = {m.user_id: m for m in session.scalars(select(Member))}
        assert members.keys() == {r["userId"] for r in rows}
        assert all(m.present and m.version == 1 for m in members.values())
        assert members[str(UUID(int=1))].joined_at == "2026-10-01T00:00:00.000000+00:00"
        assert members[str(UUID(int=2))].enabled is False

    upstream.now += timedelta(minutes=5)
    upstream.add_scan(rows[::-1])
    second = await service.sync()
    after, runs = snapshot(engine)
    assert before == after
    assert runs == [
        (first, count, stamp),
        (second, count, upstream.now.isoformat(timespec="microseconds")),
    ]
    assert upstream.pages == [1, 2, 1, 2]
    assert upstream.visible[-2:] == [(count, stamp, 0), (count, stamp, 200)]
    with engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT count(*) FROM accounts").scalar_one() == 0


@pytest.mark.parametrize("count", [0, 200, 401])
async def test_page_boundaries(setup: SyncSetup, count: int) -> None:
    engine, service, upstream = setup
    upstream.add_scan(roster(count))
    await service.sync()
    assert upstream.pages == ([1, 2, 3] if count == 401 else [1])
    assert len(snapshot(engine)[0]) == count


async def test_invalid_first_page_and_long_backoff_do_not_publish(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    upstream.responses.extend(
        [
            page(roster(200), 1, totalCount=2**63),
            httpx.Response(429, headers={"Retry-After": "60"}),
        ]
    )
    with pytest.raises(CodeBuddyError, match="字段无效"):
        await service.sync()
    with pytest.raises(CodeBuddyError, match="429"):
        await service.sync()
    assert upstream.pages == [1, 1]
    assert snapshot(engine) == ([], [])


@pytest.mark.parametrize("value", ["20241231", 20241231, 1.5, "2026-10-01T08:00:00"])
async def test_invalid_joined_at_preserves_snapshot(setup: SyncSetup, value: object) -> None:
    engine, service, upstream = setup
    rows = roster(2)
    upstream.add_scan(rows)
    await service.sync()
    before = snapshot(engine)
    upstream.now += timedelta(minutes=5)
    rows[1]["joinedAt"] = value
    upstream.add_scan(rows)
    with pytest.raises(CodeBuddyError, match="字段无效"):
        await service.sync()
    assert snapshot(engine) == before


async def test_joined_at_utc_and_optional_values(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    rows = roster(3)
    rows[0]["joinedAt"] = "2026-10-01T00:00:00.123Z"
    rows[1]["joinedAt"] = None
    del rows[2]["joinedAt"]
    upstream.add_scan(rows)
    await service.sync()
    with Session(engine) as session:
        assert list(session.scalars(select(Member.joined_at).order_by(Member.user_id))) == [
            "2026-10-01T00:00:00.123000+00:00",
            None,
            None,
        ]


async def test_empty_retry_after_stops_without_retry(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    upstream.responses.append(httpx.Response(429, headers={"Retry-After": ""}))
    with pytest.raises(CodeBuddyError, match="429") as error:
        await service.sync()
    assert error.value.retry_after is None
    assert upstream.pages == [1]
    assert snapshot(engine) == ([], [])


async def test_absent_retry_after_uses_default_delay(
    setup: SyncSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, service, upstream = setup
    delays: list[float] = []

    async def record_delay(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", record_delay)
    upstream.responses.append(httpx.Response(429))
    upstream.add_scan(roster(1))
    await service.sync()
    assert delays == [1]
    assert upstream.pages == [1, 1]
    assert len(snapshot(engine)[1]) == 1


async def test_empty_roster_needs_confirmation(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    upstream.add_scan(roster(2))
    await service.sync()
    before = snapshot(engine)
    upstream.add_scan([])
    upstream.add_scan(roster(2))
    with pytest.raises(CodeBuddyError, match="总数变化"):
        await service.sync()
    assert snapshot(engine) == before

    upstream.add_scan([])
    upstream.add_scan([])
    await service.sync()
    assert upstream.pages == [1] * 5
    with Session(engine) as session:
        assert list(session.scalars(select(Member.present))) == [False, False]
    assert snapshot(engine)[1][-1][1] == 0


async def test_management_requires_enterprise_config() -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        for method, path in (("GET", "members"), ("POST", "members/sync")):
            response = await http.request(method, "/api/v1/" + path)
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "NOT_CONFIGURED"


@pytest.mark.parametrize(
    "failure",
    [
        "响应页重复",
        "页大小异常",
        "跨页重复",
        "页内重复",
        "总数漂移",
        "末页截断",
        "UUID 无效",
        "缺少启用状态",
        "非布尔状态",
        "缺少总数",
        "业务失败",
        "认证失败",
        "不可解析",
    ],
)
async def test_invalid_second_page_preserves_snapshot(setup: SyncSetup, failure: str) -> None:
    engine, service, upstream = setup
    rows = roster(280)
    upstream.add_scan(rows)
    await service.sync()
    before = snapshot(engine)
    upstream.now += timedelta(minutes=5)
    rows[0]["enabled"] = False
    upstream.responses.append(page(rows, 1))
    invalid = {
        "响应页重复": page(rows, 1),
        "页大小异常": page(rows, 2, pageSize=100),
        "跨页重复": page(rows, 2, items=[rows[0], *rows[201:]]),
        "页内重复": page(rows, 2, items=[rows[201], *rows[201:]]),
        "总数漂移": page(roster(281), 2),
        "末页截断": page(rows, 2, items=rows[201:]),
        "UUID 无效": page(rows, 2, items=[{**rows[200], "userId": ""}, *rows[201:]]),
        "缺少启用状态": page(
            rows, 2, items=[{"userId": rows[200]["userId"], "userName": "测试"}, *rows[201:]]
        ),
        "非布尔状态": page(rows, 2, items=[{**rows[200], "enabled": "false"}, *rows[201:]]),
        "缺少总数": httpx.Response(200, json={"code": 0, "data": {"items": []}}),
        "业务失败": httpx.Response(
            200, json={"code": 7, "msg": "不应记录", "requestId": "trace-7"}
        ),
        "认证失败": httpx.Response(401, json={"code": 0, "msg": "不应记录"}),
        "不可解析": httpx.Response(200, content=b"not-json"),
    }
    upstream.responses.append(invalid[failure])
    with pytest.raises(CodeBuddyError) as error:
        await service.sync()
    assert "不应记录" not in str(error.value)
    assert upstream.pages == [1, 2, 1, 2]
    assert snapshot(engine) == before
    with Session(engine) as session:
        run = session.scalars(
            select(DirectorySyncRun).where(DirectorySyncRun.status == "failed")
        ).one()
        assert run.sampled_at is None and run.error == str(error.value)
        assert run.page_num == 1
        if failure == "业务失败":
            assert run.request_id == "trace-7"


async def test_restart_from_first_page_and_limit_retry(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    rows = roster(280)
    upstream.add_scan(rows)
    await service.sync()
    before = snapshot(engine)
    upstream.now += timedelta(minutes=5)
    rows[0]["userName"] = "待更新"
    upstream.responses.extend(
        [
            page(rows, 1),
            httpx.Response(429, headers={"Retry-After": "0"}),
            page(rows, 1),
            httpx.ReadTimeout("不应记录"),
        ]
    )
    with pytest.raises(CodeBuddyError, match="上游超时"):
        await service.sync()
    assert snapshot(engine) == before
    assert upstream.pages == [1, 2, 1, 2, 1, 2]
    assert upstream.visible[-2][2] == 0

    upstream.responses.extend([page(rows, 1), httpx.Response(503, headers={"Retry-After": "0"})])
    upstream.add_scan(rows)
    await service.sync()
    assert upstream.pages[-4:] == [1, 2, 1, 2]
    assert len(snapshot(engine)[1]) == 2


@pytest.mark.parametrize("result", ["名单不同", "复查中断"])
async def test_equal_count_change_during_paging(setup: SyncSetup, result: str) -> None:
    engine, service, upstream = setup
    rows = roster(281)
    old, new = rows[:-1], rows[1:]
    upstream.add_scan(old)
    await service.sync()
    before = snapshot(engine)
    upstream.now += timedelta(minutes=5)
    # 1 号离开、281 号加入。跨版本取页仍有 280 个不同 UUID，却漏了在册的 201 号。
    upstream.responses.extend([page(old, 1), page(new, 2), page(new, 1)])
    if result == "名单不同":
        upstream.responses.append(page(new, 2))
    else:
        upstream.responses.append(httpx.Response(503))
    with pytest.raises(CodeBuddyError, match="复查名单不一致" if result == "名单不同" else "503"):
        await service.sync()
    assert upstream.pages == [1, 2, 1, 2, 1, 2]
    assert snapshot(engine) == before


async def test_confirm_departure_disable_and_rejoin(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    rows = roster(281)
    upstream.add_scan(rows[:-1])
    await service.sync()
    with Session(engine) as session:
        original_id = session.scalar(select(Member.id).where(Member.user_id == str(UUID(int=1))))
    upstream.now += timedelta(minutes=5)
    upstream.add_scan(rows[1:])
    rows[2]["enabled"] = False
    rows[2]["userName"] = "复查更新"
    upstream.add_scan(list(reversed(rows[1:])))
    await service.sync()
    assert upstream.pages == [1, 2, 1, 2, 1, 2]
    with Session(engine) as session:
        members = {m.user_id: m for m in session.scalars(select(Member))}
        departed = members[str(UUID(int=1))]
        assert not departed.present and departed.enabled and departed.version == 2
        changed = members[str(UUID(int=3))]
        assert changed.user_name == "复查更新" and changed.version == 2
        assert changed.present and not changed.enabled
        assert members[str(UUID(int=281))].present
        assert sum(m.present for m in members.values()) == 280

    upstream.add_scan(rows)
    await service.sync()
    with Session(engine) as session:
        rejoined = session.get(Member, original_id)
        assert rejoined and rejoined.present and rejoined.version == 3
    assert len(snapshot(engine)[0]) == 281
    assert len(snapshot(engine)[1]) == 3


async def test_publish_is_atomic_on_local_failure(setup: SyncSetup) -> None:
    engine, service, upstream = setup
    rows = roster(3)
    upstream.add_scan(rows)
    await service.sync()
    before = snapshot(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TRIGGER abort_publication BEFORE DELETE ON directory_sync_items
            WHEN (SELECT status FROM directory_sync_runs WHERE id = OLD.run_id) = 'published'
            BEGIN SELECT RAISE(ABORT, '模拟提交失败'); END
        """)
    upstream.now += timedelta(minutes=5)
    rows[0]["userName"] = "不应发布"
    upstream.add_scan(rows)
    with pytest.raises(IntegrityError, match="模拟提交失败"):
        await service.sync()
    assert snapshot(engine) == before


async def test_restore_mid_scan_starts_over(setup: SyncSetup, tmp_path: Path, head: str) -> None:
    engine, service, upstream = setup
    upstream.add_scan(roster(2))
    await service.sync()
    before = snapshot(engine)
    with Session(engine) as session, session.begin():
        interrupted = store.start(session, "demo")
        first = MemberPage.model_validate(page(roster(280), 1).json()["data"])
        store.stage(session, interrupted, first, "req-1")

    # 在第一页落库后备份，恢复副本必须保留旧目录，丢弃尚未完成的暂存。
    restored = tmp_path / "restored"
    restored.mkdir()
    path = restored / "console.sqlite3"
    with closing(sqlite3.connect(upstream.path)) as source, closing(sqlite3.connect(path)) as copy:
        source.backup(copy)
        assert copy.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert copy.execute("PRAGMA foreign_key_check").fetchall() == []
        assert copy.execute("SELECT count(*) FROM directory_sync_items").fetchone() == (200,)

    with open_database(restored) as recovered:
        assert check_database(recovered) == head
        assert snapshot(recovered) == before
        remote = Upstream(path)
        remote.add_scan(roster(3))
        async with httpx.AsyncClient(
            base_url="https://mock.invalid/api/v1", transport=httpx.MockTransport(remote)
        ) as http:
            await DirectorySync(recovered, CodeBuddyClient(http, "demo", remote.token)).sync()
        assert remote.pages == [1] and remote.visible[0][2] == 0
        with Session(recovered) as session:
            run = session.get(DirectorySyncRun, interrupted)
            assert run and run.status == "failed" and run.sampled_at is None
            with pytest.raises(RuntimeError, match="已失效"):
                store.publish(session, interrupted, START)
        assert len(snapshot(recovered)[0]) == 3
    with Session(engine) as session, session.begin():
        store.fail(session, interrupted, "测试结束")
