"""M2-02 共用的 E1 模拟服务和本地查询入口。"""

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import closing
from datetime import datetime, timedelta
from uuid import UUID

import httpx
import pytest
from conftest import Browser, Directory

from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.usage import executor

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
        self.cycle: dict[str, str] | None = None
        self.zero = True
        self.respond: Callable[[dict], httpx.Response] | None = None
        self.limit: dict = {"cycleLimit": 10}
        self.limit_calls: list[list[str]] = []
        self.limit_started = asyncio.Event()
        self.limit_release = asyncio.Event()
        self.limit_release.set()
        self.pause_at = 1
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
            if self.cycle and request.url.path.endswith("/usage/quota-cycle"):
                return httpx.Response(200, json={"code": 0, "data": self.cycle})
            return self.directory(request)
        # 轮询鉴权也会短暂持锁，允许它完成。采集自身若持有写锁仍会超时。
        with closing(sqlite3.connect(self.directory.path, timeout=0.5)) as db:
            db.execute("BEGIN IMMEDIATE")
        body = json.loads(request.content)
        if request.url.path.endswith("/usage/members/limit-query"):
            self.limit_calls.append(body["userIds"])
            self.limit_started.set()
            await self.limit_release.wait()
            data = {
                "pageNum": 1,
                "pageSize": body["pageSize"],
                "totalCount": 1,
                "items": [{"userId": body["userIds"][0], "operator": "不可见", **self.limit}],
            }
            return httpx.Response(200, json={"code": 0, "data": data})
        is_detail = request.url.path.endswith("/usage/members/detail")
        if is_detail:
            self.calls.append(body)
            if len(self.calls) == self.pause_at:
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
        if is_detail and self.respond:
            return self.respond(body)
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
    return await query(browser, HISTORY | changes)


async def query(browser: Browser, body: dict) -> dict:
    response = await browser.http.post(PATH, json=body)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["data"]


async def read(browser: Browser, qid: int) -> dict:
    response = await browser.http.get(f"{PATH}/{qid}")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["data"]


async def finished(browser: Browser, query: dict) -> dict:
    async with asyncio.timeout(5):
        while query["status"] in ("queued", "running"):
            assert query["report"] is None
            await asyncio.sleep(0.01)
            query = await read(browser, query["id"])
    return query


def expand_directory(remote: Directory, size: int) -> None:
    for i in range(len(remote.rows) + 1, size + 1):
        remote.rows[i] = {"userId": str(UUID(int=i)), "userName": "示例成员", "enabled": True}


def detail_page(items: list[dict], **fields: object) -> httpx.Response:
    data = {"pageSize": 1000, "totalCount": len(items), "items": items, **fields}
    return httpx.Response(200, json={"code": 0, "data": data})


def daily_events(body: dict) -> httpx.Response:
    """每人每天一笔，金额取虚构 UUID 的序号，便于核对调处前后结果。"""
    window = body["timeRange"]
    start = datetime.fromisoformat(window["startTime"])
    end = datetime.fromisoformat(window["endTime"])
    users = body["userIds"]
    count = ((end.date() - start.date()).days + 1) * len(users)
    offset = int(body["pageToken"] or 0)
    stop = min(offset + body["pageSize"], count)
    items = []
    for index in range(offset, stop):
        day, member = divmod(index, len(users))
        uid = users[member]
        when = start + timedelta(days=day)
        items.append(row(UUID(uid).int, when.strftime("%Y-%m-%d %H:%M:%S"), userId=uid))
    return detail_page(items, nextPageToken=str(stop) if stop < count else "")


def event_fields() -> dict[str, object]:
    """E1 的 21 个可选字段与嵌套部门。"""
    upstream_department = {
        "departmentId": "upstream",
        "departmentName": "上游处",
        "displayName": "",
        "fullPath": "上游/甲",
        "parentId": None,
    }
    return {
        "userName": "上游姓名",
        "recordId": "record",
        "requestId": "request",
        "eventId": "event",
        "eventType": "kind",
        "messageId": "message",
        "triggerId": "trigger",
        "consumptionType": "fixed",
        "packageId": None,
        "modelName": "model",
        "client": "app-client",
        "clientId": "client",
        "appName": "application",
        "appType": "tool",
        "instanceId": "instance",
        "oneidUserId": "external-user",
        "oneidUnionId": "union",
        "oneidAliasId": "alias",
        "oneidUsername": "external-name",
        "departmentId": "external-dept",
        "departmentInfo": upstream_department,
    }
