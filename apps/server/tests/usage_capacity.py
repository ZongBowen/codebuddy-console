"""单独运行的 M2-02 大批量提交回归。每组应在独立 pytest 进程测量内存峰值。"""

import asyncio
import json
import resource
from collections import Counter
from datetime import date, datetime, timedelta
from time import perf_counter
from uuid import UUID

import httpx
import pytest
from conftest import Browser, Directory
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from usage_support import event_fields, expand_directory, read, submit

from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.usage import executor
from app.usage.models import UsageDayCoverage, UsageEvent

END = date(2026, 12, 16)
DAILY = 38


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("days", "size", "full"),
    [
        (31, 280, False),
        (31, 350, False),
        (62, 280, False),
        (62, 350, False),
        pytest.param(62, 350, True, id="full-fields"),
    ],
)
async def test_month(
    owner: Browser,
    admin: Browser,
    directory: DirectorySync,
    remote: Directory,
    size: int,
    days: int,
    full: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expand_directory(remote, size)
    await directory.sync()
    owner.confirmation_time = "00:00"
    reading, synced, writing = asyncio.Event(), asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    first_date = END - timedelta(days=days)
    fields = event_fields() if full else {"recordId": "重复行"}
    pages: Counter[tuple[date, date, tuple[str, ...]]] = Counter()
    timings: dict[str, float] = {}

    async def upstream(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return remote(request)
        assert request.url.path.endswith("/usage/members/detail")
        reading.set()
        await synced.wait()
        body = json.loads(request.content)
        users = body["userIds"]
        window = body["timeRange"]
        start = datetime.fromisoformat(window["startTime"]).date()
        end = datetime.fromisoformat(window["endTime"]).date()
        count = len(users) * ((end - start).days + 1) * DAILY
        offset = int(body["pageToken"] or 0)
        stop = min(offset + body["pageSize"], count)
        items = []
        for n in range(offset, stop):
            day, member = divmod(n // DAILY, len(users))
            items.append(
                {
                    "principalType": "user",
                    "userId": users[member],
                    "usageTime": f"{start + timedelta(days=day)} 08:00:00",
                    "creditConsumed": 0.01,
                    **fields,
                }
            )
        token = str(stop) if stop < count else ""
        pages[start, end, tuple(users)] += 1
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "pageSize": body["pageSize"],
                    "totalCount": len(items),
                    "items": items,
                    "nextPageToken": token,
                },
            },
        )

    @event.listens_for(directory.engine, "before_cursor_execute")
    def start_wait(conn, cursor, statement, parameters, context, executemany):
        if statement == "BEGIN IMMEDIATE":
            conn.info["waiting"] = perf_counter()

    @event.listens_for(directory.engine, "handle_error")
    def observe_busy(context):
        if context.statement == "BEGIN IMMEDIATE":
            timings["timeouts"] = timings.get("timeouts", 0) + 1

    @event.listens_for(directory.engine, "after_cursor_execute")
    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement == "BEGIN IMMEDIATE":
            conn.info["locked"] = perf_counter()
            duration = conn.info["locked"] - conn.info.pop("waiting")
            timings["max_wait"] = max(timings.get("max_wait", 0), duration)
        if statement.startswith("INSERT INTO usage_events") and "start" not in timings:
            timings["start"] = conn.info["locked"]
            conn.info["history"] = True
            loop.call_soon_threadsafe(writing.set)

    @event.listens_for(directory.engine, "checkin")
    def released(connection, record):
        if record.info.pop("history", False):
            timings["write"] = perf_counter() - timings["start"]

    async with httpx.AsyncClient(
        base_url=BASE_URL, transport=httpx.MockTransport(upstream)
    ) as http:
        client = CodeBuddyClient(http, "demo", remote.token, profile=get_profile("e1-20261215"))
        monkeypatch.setattr(directory, "client", client)
        async with executor.running(owner.auth), asyncio.timeout(180):
            started = perf_counter()
            filters = {
                "memberIds": list(range(1, size + 1)),
                "startAt": f"{first_date}T00:00+08:00",
            }
            first = await submit(owner, **filters)
            await reading.wait()
            created = perf_counter() - started
            second = await submit(owner, **filters)
            assert second["status"] == "queued"
            before_sync = perf_counter()
            remote.calls.clear()
            await directory.sync()
            sync_time = perf_counter() - before_sync
            assert remote.calls == [1, 2]
            assert (await read(owner, first["id"]))["status"] == "running"
            assert (await read(owner, second["id"]))["status"] == "queued"
            synced.set()
            await writing.wait()
            waiting = perf_counter()
            response = await admin.http.get("me")
            wait = perf_counter() - waiting
            assert response.status_code == 200
            async with asyncio.timeout(15):
                for query in (first, second):
                    while query["status"] in ("queued", "running"):
                        query = await read(owner, query["id"])
                        await asyncio.sleep(0.02)
                    assert query["status"] == "complete"
                    assert query["report"]["totalUsed"] == f"{size * days * DAILY / 100:.8f}"
            elapsed = perf_counter() - started
    with Session(directory.engine) as db:
        assert db.scalar(select(func.count()).select_from(UsageDayCoverage)) == size * days
        assert db.scalar(select(func.count()).select_from(UsageEvent)) == size * days * DAILY
        expected = {}
        for offset in range(0, days, 31):
            start = first_date + timedelta(days=offset)
            for batch in (range(1, 201), range(201, size + 1)):
                users = tuple(str(UUID(int=i)) for i in batch)
                expected[start, start + timedelta(days=30), users] = (
                    len(users) * 31 * DAILY + 999
                ) // 1000
        assert pages == expected
    print(
        f"人数 {size}，天数 {days}，字段 {len(fields) + 4}，事件 {size * days * DAILY}，"
        f"明细 {pages.total()} 页，单批最多 {max(pages.values())} 页，峰值内存 "
        f"{resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MiB，主库 "
        f"{remote.path.stat().st_size / 1024**2:.1f} MiB，同步 {sync_time:.2f}s，"
        f"首个 POST {created:.2f}s，持锁 {timings['write']:.2f}s，"
        f"最长成功写锁等待 {timings['max_wait']:.2f}s，超时 {timings.get('timeouts', 0)} 次，"
        f"并发 /me {wait:.2f}s，两次查询 {elapsed:.2f}s"
    )
