"""单独运行的 M2-02 大批量提交回归。每组应在独立 pytest 进程测量内存峰值。"""

import asyncio
import json
import resource
from datetime import date, timedelta
from time import perf_counter
from uuid import UUID

import httpx
import pytest
from conftest import Browser, Directory
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from test_usage_collection import read, submit

from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.usage import executor
from app.usage.models import UsageDayCoverage, UsageEvent

FIRST = date(2026, 11, 15)
DAYS = 31
DAILY = 38


@pytest.mark.anyio
@pytest.mark.parametrize("size", [280, 350])
async def test_month(
    owner: Browser,
    admin: Browser,
    directory: DirectorySync,
    remote: Directory,
    size: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for i in range(202, size + 1):
        remote.rows[i] = {"userId": str(UUID(int=i)), "userName": "示例成员", "enabled": True}
    await directory.sync()
    owner.confirmation_time = "00:00"
    reading, synced, writing = asyncio.Event(), asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    pages = 0
    timings: dict[str, float] = {}

    async def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal pages
        if request.method == "GET":
            return remote(request)
        assert request.url.path.endswith("/usage/members/detail")
        reading.set()
        await synced.wait()
        body = json.loads(request.content)
        users = body["userIds"]
        offset = int(body["pageToken"] or 0)
        stop = min(offset + body["pageSize"], len(users) * DAYS * DAILY)
        items = []
        for n in range(offset, stop):
            day, member = divmod(n // DAILY, len(users))
            items.append(
                {
                    "principalType": "user",
                    "userId": users[member],
                    "usageTime": f"{FIRST + timedelta(days=day)} 08:00:00",
                    "creditConsumed": 0.01,
                    "recordId": "重复行",
                }
            )
        token = str(stop) if stop < len(users) * DAYS * DAILY else ""
        pages += 1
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
            filters = {"memberIds": list(range(1, size + 1)), "startAt": f"{FIRST}T00:00+08:00"}
            first = await submit(owner, **filters)
            await reading.wait()
            created = perf_counter() - started
            second = await submit(owner, **filters)
            assert second["status"] == "queued"
            before_sync = perf_counter()
            await directory.sync()
            sync_time = perf_counter() - before_sync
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
                    assert query["report"]["totalUsed"] == f"{size * DAYS * DAILY / 100:.8f}"
            elapsed = perf_counter() - started
    with Session(directory.engine) as db:
        assert db.scalar(select(func.count()).select_from(UsageDayCoverage)) == size * DAYS
        assert db.scalar(select(func.count()).select_from(UsageEvent)) == size * DAYS * DAILY
        assert pages == sum((n * DAYS * DAILY + 999) // 1000 for n in (200, size - 200))
    print(
        f"人数 {size}，事件 {size * DAYS * DAILY}，明细 {pages} 页，峰值内存 "
        f"{resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MiB，主库 "
        f"{remote.path.stat().st_size / 1024**2:.1f} MiB，同步 {sync_time:.2f}s，"
        f"首个 POST {created:.2f}s，持锁 {timings['write']:.2f}s，"
        f"最长写锁等待 {timings['max_wait']:.2f}s，并发 /me {wait:.2f}s，两次查询 {elapsed:.2f}s"
    )
