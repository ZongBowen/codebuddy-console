"""M2-02 / A08。300 人末页、整次提交与进程恢复。"""

import asyncio
import multiprocessing
import os
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

import httpx
import pytest
from conftest import ORIGIN, OWNER, Browser, Directory
from sqlalchemy import event
from usage_support import (
    Upstream,
    daily_events,
    detail_page,
    expand_directory,
    finished,
    query,
    read,
    row,
)

from app.accounts.auth import Authentication
from app.accounts.deployment import deliver
from app.accounts.lifecycle import timestamp
from app.accounts.service import bootstrap
from app.core.database import open_database
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.usage import executor

pytestmark = pytest.mark.anyio
DAY_14 = {"startAt": "2026-12-14T00:00+08:00", "endExclusive": "2026-12-15T00:00+08:00"}
TOTAL = sum(range(1, 301))


def window(current: bool) -> dict:
    return DAY_14 | {
        "endExclusive": "2026-12-16T12:00+08:00" if current else "2026-12-16T00:00+08:00"
    }


def check_unpublished(remote: Directory, qid: int, status: str) -> None:
    with closing(sqlite3.connect(remote.path)) as db:
        assert db.execute(
            "SELECT status, report, collected_start, collected_end FROM usage_queries WHERE id=?",
            (qid,),
        ).fetchone() == (status, None, None, None)
        assert db.execute(
            "SELECT usage_date, COUNT(*) FROM usage_day_coverage GROUP BY usage_date"
        ).fetchall() == [("2026-12-14", 300)]
        assert db.execute("SELECT COUNT(*) FROM usage_events").fetchone() == (300,)


@pytest.mark.parametrize("current", [False, True], ids=["history", "current"])
@pytest.mark.parametrize("case", ["success", "missing", "invalid", "interrupted", "rollback"])
async def test_last_ten_and_whole_query_retry(
    owner: Browser,
    e1: Upstream,
    remote: Directory,
    directory: DirectorySync,
    current: bool,
    case: str,
) -> None:
    expand_directory(remote, 300)
    await directory.sync()
    e1.respond = daily_events
    initial = await finished(owner, await query(owner, DAY_14))
    assert initial["report"]["totalUsed"] == f"{TOTAL}.00000000"
    e1.calls.clear()
    e1.started.clear()
    e1.pause_at = 5 if current else 3
    e1.release.clear()
    e1.zero = False
    last_day = "2026-12-16" if current else "2026-12-15"

    def respond(body: dict) -> httpx.Response:
        users = body["userIds"]
        if not body["timeRange"]["startTime"].startswith(last_day) or len(users) == 200:
            return daily_events(body)
        when = last_day + " 00:00:00"
        if not body["pageToken"]:
            return detail_page([row(1, when, userId=u) for u in users[:90]], nextPageToken="tail")
        if case == "interrupted":
            return httpx.Response(403, json={"message": "不应回显上游原文"})
        if case == "invalid":
            return detail_page([], invalidUserIds=users[-1:])
        if case == "missing":
            return detail_page([])
        tail = [row(1, when, userId=u) for u in users[-10:]]
        tail[0]["creditConsumed"] = 0
        return detail_page([*tail, tail[-1]])

    e1.respond = respond
    inserted = []

    def interrupt(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO usage_events"):
            inserted.append(cursor.rowcount)
            raise RuntimeError("提交前中断")

    pending = await query(owner, window(current))
    await asyncio.wait_for(e1.started.wait(), 5)
    assert e1.calls[-1]["pageToken"] == "tail"
    assert (await read(owner, pending["id"]))["report"] is None
    check_unpublished(remote, pending["id"], "running")
    if case == "rollback":
        event.listen(directory.engine, "after_cursor_execute", interrupt)
    try:
        e1.release.set()
        result = await finished(owner, pending)
    finally:
        if case == "rollback":
            event.remove(directory.engine, "after_cursor_execute", interrupt)
            assert inserted == [300 if current else 301]
    assert await read(owner, initial["id"]) == initial
    assert [len(c["userIds"]) for c in e1.calls] == ([200, 100] if current else []) + [
        200,
        100,
        100,
    ]
    assert all(c["timeRange"]["startTime"][:10] != "2026-12-14" for c in e1.calls)

    if case != "success":
        assert result["status"] == "failed"
        assert (
            result["failureReason"]
            == {
                "missing": "无法核实实时用量" if current else "无法核实零用量",
                "invalid": "明细包含无效成员",
                "interrupted": "HTTP 403",
                "rollback": "用量采集失败，请重新查询",
            }[case]
        )
        check_unpublished(remote, pending["id"], "failed")
        if case == "missing" and not current:
            assert [c["userIds"] for c in e1.summaries] == [e1.calls[-1]["userIds"][-10:]]
        else:
            assert not e1.summaries
        first_attempt = list(e1.calls)
        e1.calls.clear()
        case = "success"
        result = await finished(owner, await query(owner, window(current)))
        assert result["id"] != pending["id"]
        assert e1.calls == first_attempt
        failed = await read(owner, pending["id"])
        assert failed["status"] == "failed" and failed["report"] is None

    report = result["report"]
    assert result["status"] == "complete" and report["memberCount"] == 300
    # 缓存日及混合查询的中间整日均按序号计量。末日第 291 人为零，第 300 人有两笔。
    expected = {}
    for member in range(1, 301):
        last = member if member <= 200 else {291: 0, 300: 2}.get(member, 1)
        expected[member] = member * (2 if current else 1) + last
    assert report["totalUsed"] == f"{sum(expected.values())}.00000000"
    assert {m["memberId"]: m["totalUsed"] for m in report["members"]} == {
        uid: f"{value}.00000000" for uid, value in expected.items()
    }
    with closing(sqlite3.connect(remote.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM usage_day_coverage").fetchone() == (600,)
        assert db.execute("SELECT COUNT(*) FROM usage_events").fetchone() == (
            600 if current else 601,
        )
        assert db.execute(
            "SELECT COUNT(*) FROM usage_queries WHERE report IS NOT NULL"
        ).fetchone() == (2,)
        assert not db.execute(
            "SELECT 1 FROM usage_queries WHERE session_digest IS NOT NULL"
        ).fetchone()


def crash_before_commit(data_dir: Path, password: str, current: bool) -> None:
    """只在独立子进程内执行。在成功状态已写入但事务尚未提交时退出。"""
    assert multiprocessing.parent_process() is not None

    async def run() -> None:
        remote = Directory(data_dir / "console.sqlite3")
        expand_directory(remote, 300)
        api = Upstream(remote)
        api.respond = daily_events
        with open_database(data_dir) as engine:
            async with httpx.AsyncClient(
                base_url=BASE_URL, transport=httpx.MockTransport(api)
            ) as http:
                client = CodeBuddyClient(
                    http, "demo", remote.token, profile=get_profile("e1-20261215")
                )
                directory = DirectorySync(engine, client, clock=lambda: remote.now)
                await bootstrap(directory, UUID(int=1), email=OWNER)
                browser = Browser(Authentication(directory, ORIGIN))
                browser.password = password
                browser.confirmation_time = "00:00"
                await browser.consume(await deliver(directory, UUID(int=1), OWNER, ORIGIN))
                await browser.login(OWNER)
                async with executor.running(browser.auth):
                    first = await finished(browser, await query(browser, DAY_14))
                    assert first["report"]["memberCount"] == 300

                    @event.listens_for(engine, "after_cursor_execute")
                    def interrupt(conn, cursor, statement, parameters, context, executemany):
                        if statement.startswith("UPDATE usage_queries") and "report=" in statement:
                            os._exit(47)

                    await finished(browser, await query(browser, window(current)))
                    raise AssertionError("未触发提交前退出")

    asyncio.run(run())


@pytest.mark.parametrize("current", [False, True], ids=["history", "current"])
async def test_process_crash_then_reopen_after_year_and_cleanup(
    migrated_dir: Path, remote: Directory, current: bool
) -> None:
    password = token_urlsafe(24)
    child = multiprocessing.get_context("spawn").Process(
        target=crash_before_commit, args=(migrated_dir, password, current)
    )
    child.start()
    try:
        await asyncio.to_thread(child.join, 30)
        assert child.exitcode == 47
    finally:
        if child.is_alive():
            child.terminate()
            child.join()
        child.close()

    check_unpublished(remote, 2, "running")
    with closing(sqlite3.connect(remote.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM account_tokens").fetchone()[0] > 0
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] > 0
    expand_directory(remote, 300)
    sampled = timestamp(remote.now)
    remote.now += timedelta(days=120)
    api = Upstream(remote)
    with open_database(migrated_dir) as engine:
        executor.recover_running(engine)
        check_unpublished(remote, 2, "failed")
        async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(api)) as http:
            client = CodeBuddyClient(http, "demo", remote.token, profile=get_profile("e1-20261215"))
            directory = DirectorySync(engine, client, clock=lambda: remote.now)
            browser = Browser(Authentication(directory, ORIGIN))
            browser.password = password
            async with browser.http:
                await browser.login(OWNER)
                with closing(sqlite3.connect(remote.path)) as db:
                    assert db.execute("SELECT COUNT(*) FROM account_tokens").fetchone() == (0,)
                    assert db.execute(
                        "SELECT COUNT(*) FROM sessions WHERE expires_at < ?",
                        (timestamp(remote.now),),
                    ).fetchone() == (0,)
                assert (await read(browser, 2))["failureReason"] == executor.INTERRUPTED
                saved = await read(browser, 1)
                assert saved["collectedStart"] == saved["collectedEnd"] == sampled
                assert saved["report"]["totalUsed"] == f"{TOTAL}.00000000"
                assert [m["totalUsed"] for m in saved["report"]["members"]] == [
                    f"{i}.00000000" for i in range(1, 301)
                ]
                reused = await query(browser, DAY_14)
                assert reused["status"] == "complete" and reused["report"] == saved["report"]
                assert not api.calls and not api.summaries
