"""M3-02。用真实本地事务和模拟 C2–C5 核对每位成员的发送次数与恢复。"""

import asyncio
import json
import multiprocessing
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from conftest import ORIGIN, OWNER, Browser, Directory
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_quotas import INPUT, OPERATIONS, PREVIEWS, Upstream, confirm, conflict, preview

from app import main
from app.accounts.auth import Authentication, Denied
from app.accounts.lifecycle import timestamp
from app.accounts.models import Account
from app.core.database import ALEMBIC_INI, open_database
from app.core.transactions import cancellable_write
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.integrations.codebuddy.profiles import get_profile
from app.quotas import execution, executor, state
from app.quotas.models import (
    QuotaAudit,
    QuotaBatch,
    QuotaOperation,
    QuotaOperationItem,
    QuotaThrottle,
)

pytestmark = pytest.mark.anyio


class Writer(Upstream):
    def __init__(self, remote: Directory) -> None:
        super().__init__(remote)
        self.writes: list[dict] = []
        self.skip: set[int] = set()
        self.throttle: str | None = None
        self.limited_calls = 0
        self.write_throttle: str | None = None
        self.failure = ""
        self.sent = asyncio.Event()
        self.reply = asyncio.Event()
        self.reply.set()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/limit-query") and self.throttle:
            self.limited_calls += 1
            return httpx.Response(429, headers={"Retry-After": self.throttle})
        if not request.url.path.endswith("/usage/members/quota/update"):
            return await super().__call__(request)
        assert request.method == "POST"
        body = json.loads(request.content)
        ids = [UUID(uid).int for uid in body["userIds"]]
        assert 1 <= len(ids) <= 20 and len(set(ids)) == len(ids)
        # 写调用没有持有数据库写锁，独立连接可读到刚提交的唯一意图。
        with closing(sqlite3.connect(self.directory.path, timeout=0.5)) as db:
            db.execute("BEGIN IMMEDIATE")
            batch = db.execute("SELECT max(id) FROM quota_batches").fetchone()[0]
            assert ids == [
                r[0]
                for r in db.execute(
                    "SELECT member_id FROM quota_batch_targets WHERE batch_id=? ORDER BY member_id",
                    (batch,),
                )
            ]
        self.writes.append(body)
        for uid in ids:
            if uid not in self.skip:
                self.limits[uid] = {"cycleLimit": body.get("newLimit")}
        self.sent.set()
        await self.reply.wait()
        if self.write_throttle:
            # 模拟结果未知，响应不能证明写入未生效。
            return httpx.Response(429, headers={"Retry-After": self.write_throttle})
        if self.failure == "timeout":
            raise httpx.ReadTimeout("模拟断连")
        if self.failure == "disconnect":
            raise httpx.ReadError("模拟断连")
        if self.failure == "503":
            return httpx.Response(503, headers={"Retry-After": "0"})
        count = len(set(ids) - self.skip)
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"affectedCount": True if self.failure == "invalid" else count},
                "requestId": f"update-{batch}",
            },
        )


@pytest.fixture
async def upstream(
    owner: Browser, directory: DirectorySync, remote: Directory, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Writer]:
    monkeypatch.setattr(owner.auth, "quota_write_enabled", True)
    mock = Writer(remote)
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(mock)) as http:
        client = CodeBuddyClient(http, "demo", remote.token, profile=get_profile("e1-20261215"))
        monkeypatch.setattr(directory, "client", client)
        yield mock


async def enqueue(owner: Browser, ids: list[int] | None = None) -> int:
    response = await confirm(owner, (await preview(owner, ids))["id"], str(uuid4()))
    assert response.status_code == 202
    return response.json()["data"]["operationId"]


async def drain(owner: Browser) -> None:
    for _ in range(15):
        if not await executor.run_one(owner.auth):
            return
    pytest.fail("未在预期步数内完成")


async def restore(owner: Browser, members: list[int], original: int | None) -> int:
    """M3-03 模拟超管另行确认恢复。只接受仍显示本次临时值的预览。"""
    body = {"memberIds": members, "reason": "联调恢复原限额", "limitType": "unlimited"}
    if original is not None:
        body.update(limitType="limited", newLimit=original)
    result = await owner.http.post(PREVIEWS, json=body)
    assert result.status_code == 200
    data = result.json()["data"]
    assert [item["memberId"] for item in data["items"]] == members
    assert all(item["status"] == "ready" and item["oldLimit"] == 50 for item in data["items"])
    receipt = await confirm(owner, data["id"], str(uuid4()))
    assert receipt.status_code == 202
    return receipt.json()["data"]["operationId"]


async def test_c5_delayed_visibility_and_restore_per_member(
    owner: Browser, upstream: Writer
) -> None:
    """有限、E1 的 -1 和显式 null 在不同回查轮次达到目标，恢复按原值分组。"""
    members = [2, 6, 7]
    oid = await enqueue(owner, members)
    started = upstream.directory.now
    assert await executor.run_one(owner.auth)
    assert upstream.writes == [
        {
            "userIds": [str(UUID(int=i)) for i in members],
            "cycleType": "monthly",
            "limitType": "limited",
            "newLimit": 50,
        }
    ]
    # 写接口报告影响 3 人，独立限额读取暂时仍能看到两人的旧值。
    upstream.limits.update({6: {"cycleLimit": -1}, 7: {"cycleLimit": None}})
    upstream.targets.clear()
    await drain(owner)
    for seconds, member in [(2, 6), (7, 7)]:
        upstream.directory.now = started + timedelta(seconds=seconds)
        upstream.limits[member] = {"cycleLimit": 50}
        await drain(owner)
    assert upstream.targets == [2, 6, 7, 6, 7, 7]
    detail = (await owner.http.get(f"{OPERATIONS}/{oid}")).json()["data"]
    assert detail["status"] == "succeeded"
    assert [(r["oldLimitType"], r["oldLimit"]) for r in detail["items"]] == [
        ("limited", 100),
        ("unlimited", None),
        ("unlimited", None),
    ]
    (batch,) = detail["batches"]
    assert batch["affectedCount"] == 3 and batch["upstreamId"] == "update-1"
    assert batch["finishedAt"] == timestamp(started)
    checks = [a for a in detail["audit"] if a["action"] == "verify"]
    assert len({a["requestId"] for a in checks}) == 3
    for check, member, seconds in zip(checks, members, [0, 2, 7], strict=True):
        evidence = check["evidence"]
        assert evidence["upstreamIds"] == ["limit-query"]
        (target,) = [o for o in evidence["observations"] if o["difference"] == "target"]
        assert (target["memberId"], target["limit"]) == (member, 50)
        assert target["observedAt"] == timestamp(started + timedelta(seconds=seconds))

    finite = await restore(owner, [2], 100)
    unlimited = await restore(owner, [6, 7], None)
    await drain(owner)
    assert len(upstream.writes) == 3
    assert upstream.writes[1]["newLimit"] == 100 and "newLimit" not in upstream.writes[2]
    for job, ids, kind, value in [
        (finite, [2], "limited", 100),
        (unlimited, [6, 7], "unlimited", None),
    ]:
        restored = (await owner.http.get(f"{OPERATIONS}/{job}")).json()["data"]
        assert restored["status"] == "succeeded" and restored["previewId"] != detail["previewId"]
        assert restored["batches"][0]["affectedCount"] == len(ids)
        observed = restored["audit"][-1]["evidence"]["observations"]
        assert [(o["memberId"], o["limitType"], o["limit"]) for o in observed] == [
            (mid, kind, value) for mid in ids
        ]
        for mid in ids:
            current = (await owner.http.get(f"members/{mid}")).json()["data"]
            assert (current["limitKind"], current["currentLimit"]) == (kind, value)


@pytest.mark.parametrize("failure", ["conflict", "disconnect", "other"])
async def test_c5_restore_never_overwrites_or_retries(
    owner: Browser, upstream: Writer, failure: str
) -> None:
    await enqueue(owner)
    await drain(owner)
    oid = await restore(owner, [2], 100)
    if failure == "conflict":
        upstream.limits[2] = {"cycleLimit": 73}
    else:
        upstream.failure = "disconnect"
    assert await executor.run_one(owner.auth)
    if failure == "other":
        upstream.limits[2] = {"cycleLimit": 73}
    for delay in (state.OBSERVATION_WINDOW, *state.RECHECK_DELAYS):
        upstream.directory.now += delay
        await drain(owner)
    detail = (await owner.http.get(f"{OPERATIONS}/{oid}")).json()["data"]
    (item,) = detail["items"]
    if failure == "conflict":
        assert item["status"] == "conflict" and len(upstream.writes) == 1
    else:
        assert len(upstream.writes) == 2
        (batch,) = detail["batches"]
        assert batch["error"] and batch["affectedCount"] is None
        if failure == "disconnect":
            assert item["status"] == "verified" and batch["attempts"] == 1
        else:
            assert item["status"] == "needs_review" and item["releasedAt"] is None
            assert batch["attempts"] == 3
    assert upstream.limits[2]["cycleLimit"] == (100 if failure == "disconnect" else 73)


async def test_conflict_and_verified(owner: Browser, upstream: Writer) -> None:
    oid = await enqueue(owner, [2, 3, 4, 6, 7, 8, 9])
    upstream.limits[2] = {"cycleLimit": 200}
    upstream.limits[7] = {"cycleLimit": 50}
    upstream.missing.add(8)
    upstream.summary = {"invalidUserIds": [str(UUID(int=9))]}
    await drain(owner)
    assert upstream.writes == [
        {
            "userIds": [str(UUID(int=6))],
            "cycleType": "monthly",
            "limitType": "limited",
            "newLimit": 50,
        }
    ]
    with Session(owner.auth.directory.engine) as db:
        op = db.get_one(QuotaOperation, oid)
        assert op.status == "partial"
        items = db.scalars(state.items(op).order_by(QuotaOperationItem.member_id)).all()
        assert [i.status for i in items] == [
            "conflict",
            "verified",
            "conflict",
            "not_sent",
            "not_sent",
        ]
        assert all(i.released_at for i in items)
        assert db.get_one(QuotaBatch, 1).affected_count == 1
        assert [a.action for a in db.scalars(select(QuotaAudit).order_by(QuotaAudit.id))] == [
            "preview",
            "confirm",
            "start",
            "intent",
            "response",
            "verify",
        ]


@pytest.mark.parametrize("failure", ["timeout", "disconnect", "503", "invalid"])
async def test_never_retry_unknown_write(owner: Browser, upstream: Writer, failure: str) -> None:
    data = (
        await owner.http.post(
            PREVIEWS,
            json={
                "memberIds": [2],
                "limitType": "unlimited",
                "reason": "回查样例",
            },
        )
    ).json()["data"]
    await confirm(owner, data["id"])
    upstream.failure = failure
    await drain(owner)
    assert upstream.writes == [
        {"userIds": [str(UUID(int=2))], "cycleType": "monthly", "limitType": "unlimited"}
    ]
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaBatch, 1).attempts == 0
        assert db.get_one(QuotaOperationItem, 1).released_at is None
    upstream.directory.now += state.OBSERVATION_WINDOW
    await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        batch = db.get_one(QuotaBatch, 1)
        assert batch.affected_count is None and batch.error and batch.attempts == 1
        assert db.get_one(QuotaOperation, 1).status == "succeeded"
        assert db.get_one(QuotaOperationItem, 1).released_at
    assert len(upstream.writes) == 1


@pytest.mark.parametrize("expired", [True, False])
async def test_claim_race_at_deadline(owner: Browser, upstream: Writer, expired: bool) -> None:
    oid = await enqueue(owner)
    now = upstream.directory.now + timedelta(minutes=10, microseconds=int(expired))
    upstream.directory.now = now
    engine = owner.auth.directory.engine
    work = await asyncio.gather(
        *(cancellable_write(engine, state.claim, owner.auth, str(uuid4())) for _ in range(3)),
        cancellable_write(engine, state.recover, owner.auth, "another-owner"),
    )
    assert sum(w is not None for w in work) == int(not expired)
    with Session(engine) as db:
        op = db.get_one(QuotaOperation, oid)
        assert op.status == ("expired" if expired else "running")
        assert op.started_at == (None if expired else timestamp(now))
        item = db.get_one(QuotaOperationItem, 1)
        assert (item.status, item.released_at) == (
            ("not_sent", timestamp(now)) if expired else ("queued", None)
        )
        assert list(db.scalars(select(QuotaAudit.action).order_by(QuotaAudit.id))) == [
            "preview",
            "confirm",
            "expired" if expired else "start",
        ]
    assert not upstream.writes


@pytest.mark.parametrize("change", ["none", "role", "cycle", "configuration"])
async def test_multi_batch(owner: Browser, upstream: Writer, change: str) -> None:
    oid = await enqueue(owner, list(range(10, 31)))
    upstream.directory.now += timedelta(minutes=10)
    assert await executor.run_one(owner.auth)
    assert len(upstream.writes[0]["userIds"]) == 20
    upstream.directory.now += timedelta(seconds=1)
    if change == "role":
        with Session(owner.auth.directory.engine) as db, db.begin():
            db.get_one(Account, 1).role = "admin"
    elif change == "cycle":
        upstream.cycle["cycleType"] = "changed"
    elif change == "configuration":
        owner.auth.integration_version = "changed"
    await drain(owner)
    success = change == "none"
    assert len(upstream.writes) == (2 if success else 1)
    with Session(owner.auth.directory.engine) as db:
        op = db.get_one(QuotaOperation, oid)
        assert op.started_at == op.queue_deadline
        assert op.status == ("succeeded" if success else "partial")
        results = db.scalars(state.items(op).order_by(QuotaOperationItem.member_id)).all()
        assert all(i.status == "verified" and i.released_at for i in results[:20])
        assert results[20].status == ("verified" if success else "not_sent")
        assert results[20].released_at


async def assign(owner: Browser, did: int, *ids: int) -> None:
    response = await owner.http.post(
        "department-assignments",
        json={
            "departmentId": did,
            "reason": "示例分工",
            "members": [{"memberId": mid, "version": 1} for mid in ids],
        },
    )
    assert response.status_code == 200


@pytest.mark.parametrize("change", ["roster", "member", "revoked", "deadline", "limits"])
async def test_recheck_after_network(owner: Browser, upstream: Writer, change: str) -> None:
    if change == "roster":
        await owner.http.post("departments", json={"name": "甲处"})
        await assign(owner, 1, 2)
        result = await owner.http.post(
            PREVIEWS,
            json={
                "departmentId": 1,
                "reason": "示例",
                "limitType": "unlimited",
            },
        )
        await confirm(owner, result.json()["data"]["id"])
    else:
        await enqueue(owner)
    upstream.release.clear()
    upstream.paused.clear()
    task = asyncio.create_task(executor.run_one(owner.auth))
    try:
        await asyncio.wait_for(upstream.paused.wait(), 5)
        assert not await executor.run_one(owner.auth)
        if change == "roster":
            await assign(owner, 1, 6)
        elif change == "member":
            upstream.directory.rows[2]["enabled"] = False
            await owner.auth.directory.sync()
        elif change == "revoked":
            with Session(owner.auth.directory.engine) as db, db.begin():
                db.get_one(Account, 1).status = "disabled"
        elif change == "limits":
            upstream.broken = True
        else:
            upstream.directory.now += timedelta(days=20)
    finally:
        upstream.release.set()
        await task
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "failed"
        assert db.get_one(QuotaOperationItem, 1).status == "not_sent"
    assert not upstream.writes


async def test_review_and_manual_release(owner: Browser, upstream: Writer) -> None:
    oid = await enqueue(owner, [2, 6, 7, 8, 9])
    path = f"quota-operations/{oid}"
    assert (await owner.http.post(f"{path}/reconcile")).status_code == 409
    upstream.skip.update([6, 7, 8, 9])
    assert await executor.run_one(owner.auth)
    upstream.limits[7] = {"cycleLimit": 42}
    upstream.missing.add(8)
    upstream.limits[9] = {}
    await drain(owner)
    for delay in state.RECHECK_DELAYS:
        upstream.directory.now += delay
        await drain(owner)
    detail = (await owner.http.get(path)).json()["data"]
    batch = detail["batches"][0]
    assert batch["affectedCount"] == 1 and len(batch["memberIds"]) == 5
    assert detail["status"] == "needs_review" and batch["attempts"] == 3
    assert detail["items"][0]["releasedAt"]
    assert all(i["releasedAt"] is None for i in detail["items"][1:])
    reads = [a["evidence"]["observations"] for a in detail["audit"] if a["action"] == "verify"]
    assert [r["difference"] for r in reads[0]] == [
        "target",
        "original",
        "other",
        "missing",
        "unknown",
    ]
    assert [len(r) for r in reads] == [5, 4, 4]
    assert reads[0][2]["operator"] == "上游操作人"
    pid = (await preview(owner, [6]))["id"]
    assert (await confirm(owner, pid, "conflict")).status_code == 409
    body = {
        "executionStopped": True,
        "risk": "可能延迟生效",
        "reason": "停止等待",
        "evidence": "已核对第三方记录",
    }
    for change in ({"executionStopped": False}, {"risk": "  "}, {"evidence": ""}, {"reason": ""}):
        assert (await owner.http.post(f"{path}/resolve", json=body | change)).status_code == 422
    upstream.targets.clear()
    upstream.limits[7] = {"cycleLimit": 50}
    responses = await asyncio.gather(*(owner.http.post(f"{path}/reconcile") for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert (await owner.http.post(f"{path}/resolve", json=body)).status_code == 409
    await drain(owner)
    assert upstream.targets == [6, 7, 8, 9] and len(upstream.writes) == 1
    result = (await owner.http.post(f"{path}/resolve", json=body)).json()
    data = result["data"]
    assert data["status"] == "partial"
    assert [i["status"] for i in data["items"]] == [
        "verified",
        "resolved",
        "verified",
        "resolved",
        "resolved",
    ]
    assert all(i["releasedAt"] for i in data["items"])
    assert data["audit"][-1]["evidence"]["resolution"] == body
    assert data["audit"][-1]["requestId"] == result["requestId"]
    assert data["audit"][-1]["actorId"] == 1
    # CR-003 原占用冲突不能因为人工释放而消失。预览和人工结束可以同微秒发生。
    conflict(await confirm(owner, pid, "conflict"), "TARGET_RESOLVED")
    assert not (await owner.http.get(f"{PREVIEWS}/{pid}")).json()["data"]["canConfirm"]
    assert (await owner.http.post(f"{path}/resolve", json=body)).status_code == 409
    new_pid = (await preview(owner, [6]))["id"]
    assert (await confirm(owner, new_pid, "new")).status_code == 202


async def test_p6_and_member_visibility(owner: Browser, upstream: Writer, admin: Browser) -> None:
    await owner.http.post("departments", json={"name": "甲处"})
    await assign(owner, 1, 2, 6)
    await enqueue(owner, [2, 6, 8])
    await drain(owner)
    guest = Browser(owner.auth)
    async with guest.http:
        for path in (
            "jobs",
            "jobs/1",
            "members/2/quota-history",
            "audit-logs",
            "quota-operations/1",
            "quota-operations/1/batches",
        ):
            assert (await guest.http.get(path)).status_code == 401
            assert (await admin.http.get(path)).status_code == 403
            assert (await owner.http.get(path)).status_code == 200
        for action in ("resolve", "reconcile"):
            path = f"quota-operations/1/{action}"
            assert (await guest.http.post(path, json={})).status_code == 401
            assert (await admin.http.post(path, json={})).status_code == 403
    upstream.targets.clear()
    assert (await admin.http.get("members/8")).status_code == 404
    assert not upstream.targets
    info = (await admin.http.get("members/6")).json()["data"]
    assert info == {
        "memberId": 6,
        "name": "同名成员",
        "userId": str(UUID(int=6)),
        "departmentName": "甲处",
        "limitKind": "limited",
        "currentLimit": 50,
        "observedAt": timestamp(upstream.directory.now),
    }
    assert (await owner.http.get("jobs/222")).status_code == 404
    for path in (
        "jobs?memberId=2",
        "jobs?requestId=update-1",
        "audit-logs?requestId=update-1",
        "members/2/quota-history?pageSize=1",
    ):
        result = (await owner.http.get(path)).json()
        assert result["meta"]["total"] == 1
        assert result["data"][0]["operationId"] == 1
    assert (await owner.http.get("members/7/quota-history")).json()["data"] == []


@pytest.mark.parametrize("boundary", ["before_intent", "after_intent", "sent", "response", "read"])
async def test_restart_boundaries(
    owner: Browser, upstream: Writer, boundary: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await enqueue(owner)
    engine = owner.auth.directory.engine
    if boundary == "before_intent":
        assert await cancellable_write(engine, state.claim, owner.auth, "first")
    elif boundary == "after_intent":

        async def interrupt(*_args):
            raise asyncio.CancelledError

        with monkeypatch.context() as changes:
            changes.setattr(owner.auth.directory.client, "update_quota", interrupt)
            with pytest.raises(asyncio.CancelledError):
                await executor.run_one(owner.auth)
    elif boundary == "sent":
        upstream.reply.clear()
        async with executor.running(owner.auth):
            await asyncio.wait_for(upstream.sent.wait(), 5)
    else:
        assert await executor.run_one(owner.auth)
        if boundary == "read":
            upstream.paused.clear()
            upstream.release.clear()
            async with executor.running(owner.auth):
                await asyncio.wait_for(upstream.paused.wait(), 5)
            upstream.release.set()
    # 关闭连接池、丢弃旧执行器内存，只从数据库恢复。
    engine.dispose()
    fresh = Authentication(owner.auth.directory, owner.auth.origin, quota_write_enabled=True)
    await cancellable_write(engine, state.recover, fresh)
    if boundary in ("sent", "after_intent"):
        assert not await executor.run_one(fresh)
        upstream.directory.now += state.OBSERVATION_WINDOW
    while await executor.run_one(fresh):
        pass
    with Session(engine) as db:
        unknown = boundary == "after_intent"
        assert db.get_one(QuotaOperation, 1).status == ("verifying" if unknown else "succeeded")
        assert db.get_one(QuotaBatch, 1).attempts == 1
        assert len(upstream.writes) == (0 if unknown else 1)
        if boundary == "sent":
            batch = db.get_one(QuotaBatch, 1)
            assert batch.error and batch.affected_count is None


async def test_expire_while_other_request_in_flight(owner: Browser, upstream: Writer) -> None:
    await enqueue(owner)
    second = await enqueue(owner, [6])
    upstream.reply.clear()
    async with executor.running(owner.auth):
        await asyncio.wait_for(upstream.sent.wait(), 5)
        upstream.directory.now += timedelta(minutes=10, microseconds=1)
        async with asyncio.timeout(5):
            while True:
                with Session(owner.auth.directory.engine) as db:
                    if db.get_one(QuotaOperation, second).status == "expired":
                        assert db.get_one(QuotaOperationItem, 2).released_at
                        assert db.get_one(QuotaOperationItem, 1).released_at is None
                        break
                await asyncio.sleep(0.05)
        upstream.reply.set()
    assert len(upstream.writes) == 1


async def test_restart_expired_queue_and_old_generation(owner: Browser, upstream: Writer) -> None:
    engine = owner.auth.directory.engine
    await enqueue(owner, [2])
    await enqueue(owner, [6])
    old = await cancellable_write(engine, state.claim, owner.auth, "old")
    assert old
    upstream.directory.now += timedelta(minutes=16)
    await cancellable_write(engine, state.recover, owner.auth)
    with Session(engine) as db:
        expired = db.get_one(QuotaOperation, 2)
        assert expired.status == "expired" and expired.started_at is None
        assert db.get_one(QuotaOperationItem, 2).released_at is not None
        with pytest.raises(Denied, match="执行代次"):
            state.owned(db, old)
    upstream.directory.calls.clear()
    await drain(owner)
    assert upstream.directory.calls == [1, 2]
    assert [w["userIds"] for w in upstream.writes] == [[str(UUID(int=2))]]


async def test_verification_delayed_after_incomplete_report(
    owner: Browser, upstream: Writer
) -> None:
    await enqueue(owner)
    assert await executor.run_one(owner.auth)
    upstream.broken = True
    await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperationItem, 1).released_at is None
        log = db.scalars(select(QuotaAudit).where(QuotaAudit.action == "verify")).one()
        assert log.evidence and log.evidence["observations"][0]["difference"] == "error"
    upstream.broken = False
    upstream.directory.now += state.RECHECK_DELAYS[0]
    await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "succeeded"
    assert len(upstream.writes) == 1


async def test_member_moved_during_limit_read(
    owner: Browser, upstream: Writer, admin: Browser
) -> None:
    await owner.http.post("departments", json={"name": "甲处"})
    await assign(owner, 1, 2, 6)
    upstream.release.clear()
    request = asyncio.create_task(admin.http.get("members/6"))
    try:
        await asyncio.wait_for(upstream.paused.wait(), 5)
        result = await owner.http.post(
            "department-assignments",
            json={
                "departmentId": None,
                "reason": "示例变更",
                "members": [{"memberId": 6, "version": 2}],
            },
        )
        assert result.status_code == 200
    finally:
        upstream.release.set()
    response = await request
    assert response.status_code == 404 and "currentLimit" not in response.text


async def test_intent_and_response_transaction_failure(owner: Browser, upstream: Writer) -> None:
    await enqueue(owner)
    engine = owner.auth.directory.engine
    for action in ("intent", "response"):
        with engine.begin() as db:
            db.exec_driver_sql(f"""
                CREATE TRIGGER abort_step BEFORE INSERT ON quota_audit_logs
                WHEN NEW.action='{action}' BEGIN SELECT RAISE(ABORT, 'test'); END
            """)
        with pytest.raises(IntegrityError):
            await executor.run_one(owner.auth)
        with engine.begin() as db:
            db.exec_driver_sql("DROP TRIGGER abort_step")
            count = db.exec_driver_sql("SELECT count(*) FROM quota_batches").scalar_one()
            assert count == len(upstream.writes) == int(action == "response")
        await cancellable_write(engine, state.recover, owner.auth)
    upstream.directory.now += state.OBSERVATION_WINDOW
    await drain(owner)
    assert len(upstream.writes) == 1
    with Session(engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "succeeded"
        assert db.get_one(QuotaBatch, 1).affected_count is None
        with pytest.raises(IntegrityError):
            db.execute(text("INSERT INTO quota_batch_targets SELECT * FROM quota_batch_targets"))


def crash_after_send(data_dir: Path) -> None:
    """子进程使用临时副本。模拟上游收到第一批后，在本地保存响应前退出。"""
    assert multiprocessing.parent_process() is not None

    async def run() -> None:
        remote = Directory(data_dir / "console.sqlite3")
        mock = Writer(remote)

        async def interrupt(request: httpx.Request) -> httpx.Response:
            result = await mock(request)
            if mock.writes:
                assert [UUID(x).int for x in mock.writes[0]["userIds"]] == list(range(10, 30))
                os._exit(48)
            return result

        with open_database(data_dir) as engine:
            async with httpx.AsyncClient(
                base_url=BASE_URL, transport=httpx.MockTransport(interrupt)
            ) as http:
                client = CodeBuddyClient(
                    http, "demo", remote.token, profile=get_profile("e1-20261215")
                )
                auth = Authentication(
                    DirectorySync(engine, client, clock=lambda: remote.now),
                    ORIGIN,
                    quota_write_enabled=True,
                )
                await executor.run_one(auth)
                raise AssertionError("未触发写入后退出")

    asyncio.run(run())


async def test_upgrade_and_process_recovery(
    owner: Browser, upstream: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = (await preview(owner, list(range(10, 31))))["id"]
    assert (await confirm(owner, legacy)).status_code == 202
    old_preview = (await preview(owner, [31]))["id"]
    path = tmp_path / "console.sqlite3"
    with (
        closing(sqlite3.connect(upstream.directory.path)) as source,
        closing(sqlite3.connect(path)) as copy,
    ):
        source.backup(copy)
    monkeypatch.setenv("CODEBUDDY_DATA_DIR", str(tmp_path))
    config = Config(ALEMBIC_INI)
    command.downgrade(config, "0011")
    command.upgrade(config, "head")
    command.check(config)
    # CR-001 即使部署端已开启写入，旧版仅入队的任务与预览仍无发送授权。
    upstream.directory.path = path
    with open_database(tmp_path) as engine, monkeypatch.context() as changes:
        changes.setattr(owner.auth.directory, "engine", engine)
        await cancellable_write(engine, state.recover, owner.auth)
        assert not await executor.run_one(owner.auth)
        assert not upstream.writes
        replay = (await confirm(owner, legacy)).json()["data"]
        assert replay["status"] == "expired" and replay["operationId"] == 1
        conflict(await confirm(owner, old_preview, "unused"), "READ_ONLY_PREVIEW")
        with Session(engine) as db:
            assert db.get_one(QuotaOperation, 1).started_at is None
            assert all(
                i.status == "not_sent" and i.released_at
                for i in db.scalars(select(QuotaOperationItem))
            )
            assert db.scalars(
                select(QuotaAudit).where(QuotaAudit.action == "reconfirm_required")
            ).one()
        assert await enqueue(owner, list(range(10, 31))) == 2
    child = multiprocessing.get_context("spawn").Process(target=crash_after_send, args=(tmp_path,))
    child.start()
    try:
        await asyncio.to_thread(child.join, 30)
        assert child.exitcode == 48
    finally:
        if child.is_alive():
            child.terminate()
            child.join()

    with pytest.raises(RuntimeError, match="发送意图"):
        command.downgrade(config, "0011")
    # 模拟上游保留第一批变更。恢复后只准发送最后一人，不得重发前 20 人。
    upstream.limits.update({i: {"cycleLimit": 50} for i in range(10, 30)})
    with open_database(tmp_path) as engine:
        fresh = Authentication(
            DirectorySync(
                engine, owner.auth.directory.client, clock=lambda: upstream.directory.now
            ),
            ORIGIN,
            quota_write_enabled=True,
        )
        await cancellable_write(engine, state.recover, fresh)
        assert not await executor.run_one(fresh)
        assert not upstream.writes
        upstream.directory.now += state.OBSERVATION_WINDOW
        assert await executor.run_one(fresh)
        assert not upstream.writes
        while await executor.run_one(fresh):
            pass
        with Session(engine) as db:
            assert db.get_one(QuotaOperation, 2).status == "succeeded"
            assert db.get_one(QuotaBatch, 1).affected_count is None
            assert db.get_one(QuotaBatch, 2).affected_count == 1
            assert db.scalar(text("PRAGMA integrity_check")) == "ok"
            assert not db.execute(text("PRAGMA foreign_key_check")).all()
    assert [w["userIds"] for w in upstream.writes] == [[str(UUID(int=30))]]


@pytest.mark.parametrize("outcome", ["refreshed", "disabled", "unavailable"])
async def test_directory_expires_during_precheck(
    owner: Browser, upstream: Writer, outcome: str
) -> None:
    await enqueue(owner)
    upstream.directory.calls.clear()
    upstream.release.clear()
    upstream.paused.clear()
    upstream.calls.clear()
    work = asyncio.create_task(executor.run_one(owner.auth))
    try:
        await asyncio.wait_for(upstream.paused.wait(), 5)
        upstream.directory.now += timedelta(minutes=16)
        if outcome == "disabled":
            upstream.directory.rows[2]["enabled"] = False
        elif outcome == "unavailable":
            upstream.directory.failed_page = 2
    finally:
        upstream.release.set()
        await work
    await drain(owner)
    assert upstream.directory.calls == [1, 2]
    assert len(upstream.writes) == int(outcome == "refreshed")
    if outcome == "refreshed":
        assert upstream.calls.count("usage/quota-cycle") == 2
    with Session(owner.auth.directory.engine) as db:
        result = db.get_one(QuotaOperationItem, 1)
        assert result.status == ("verified" if outcome == "refreshed" else "not_sent")
        assert result.released_at


async def test_read_only_mode_still_verifies_and_expires(owner: Browser, upstream: Writer) -> None:
    """CR-001 已发批次只读核实，禁发尾批，保留授权任务的排队截止时间。"""
    await enqueue(owner, list(range(10, 31)))
    assert await executor.run_one(owner.auth)
    pid = (await preview(owner, [6]))["id"]
    queued = (await confirm(owner, pid)).json()["data"]
    owner.auth.quota_write_enabled = False
    readonly = await preview(owner, [7])
    assert not readonly["canConfirm"] and not readonly["writeEnabled"]
    conflict(await confirm(owner, readonly["id"], "readonly"), "QUOTA_WRITE_DISABLED")
    assert (await confirm(owner, pid)).json()["data"] == queued
    await cancellable_write(owner.auth.directory.engine, state.recover, owner.auth)
    await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "partial"
        assert db.get_one(QuotaOperationItem, 21).status == "not_sent"
        assert db.get_one(QuotaOperation, 2).status == "queued"
    owner.auth.quota_write_enabled = True
    conflict(await confirm(owner, readonly["id"], "readonly"), "READ_ONLY_PREVIEW")
    owner.auth.quota_write_enabled = False
    upstream.directory.now += timedelta(minutes=10, microseconds=1)
    await drain(owner)
    assert (await confirm(owner, pid)).json()["data"]["status"] == "expired"
    assert len(upstream.writes) == 1


@pytest.mark.parametrize("offset", [0, 1000])
async def test_cycle_crossed_after_intent(
    owner: Browser, upstream: Writer, monkeypatch: pytest.MonkeyPatch, offset: int
) -> None:
    """CR-002 提交意图后恰到终点或跨期，明确未发送，恢复不能回查或重发。"""
    end = upstream.directory.now + timedelta(minutes=1)
    upstream.cycle.update(
        cycleEnd=(end - timedelta(seconds=1)).isoformat(),
        nextCycleStart=end.isoformat(),
    )
    upstream.directory.now = end - timedelta(milliseconds=1)
    await enqueue(owner, list(range(10, 31)))
    prepare = execution.prepare

    def advance(*args):
        intent = prepare(*args)
        assert intent is not None
        upstream.directory.now = end + timedelta(microseconds=offset)
        return intent

    monkeypatch.setattr(execution, "prepare", advance)
    await drain(owner)
    upstream.directory.now += timedelta(minutes=1)
    await cancellable_write(owner.auth.directory.engine, state.recover, owner.auth)
    assert not await executor.run_one(owner.auth)
    assert not upstream.writes
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "failed"
        assert all(
            i.status == "not_sent" and i.released_at for i in db.scalars(select(QuotaOperationItem))
        )
        batch = db.get_one(QuotaBatch, 1)
        assert batch.next_check_at is None and batch.attempts == 0
        assert batch.error == "已跨周期，未发送"
        assert db.scalar(select(QuotaAudit.id).where(QuotaAudit.action == "stop"))


async def test_resolution_invalidates_in_flight_preview(owner: Browser, upstream: Writer) -> None:
    """CR-003 部分目标人工结束，既要检查取数中重叠目标，也不能影响已核实成员。"""
    upstream.skip.add(2)
    await enqueue(owner, [2, 6])
    await drain(owner)
    for delay in state.RECHECK_DELAYS:
        upstream.directory.now += delay
        await drain(owner)
    unrelated = (await preview(owner, [8]))["id"]
    upstream.paused.clear()
    upstream.release.clear()
    pending = asyncio.create_task(owner.http.post(PREVIEWS, json=INPUT | {"memberIds": [2, 8]}))
    try:
        await asyncio.wait_for(upstream.paused.wait(), 5)
        response = await owner.http.post(
            "quota-operations/1/resolve",
            json={
                "executionStopped": True,
                "risk": "可能延迟",
                "reason": "停止等待",
                "evidence": "核对记录",
            },
        )
        assert response.status_code == 200
    finally:
        upstream.release.set()
    conflict(await pending, "TARGET_RESOLVED")
    assert (await confirm(owner, unrelated)).status_code == 202
    assert await enqueue(owner) == 3


@pytest.mark.parametrize("change", ["departed", "disabled", "expired"])
async def test_matching_placeholder_cannot_verify(
    owner: Browser, upstream: Writer, change: str
) -> None:
    """CR-004 即使 C4 匹配也要核对最新完整目录，保留观测与占用。"""
    upstream.skip.add(2)
    await enqueue(owner)
    assert await executor.run_one(owner.auth)
    upstream.limits[2] = {"cycleLimit": 50}
    if change == "expired":
        upstream.directory.now += timedelta(minutes=16)
        upstream.directory.failed_page = 2
    else:
        if change == "departed":
            del upstream.directory.rows[2]
        else:
            upstream.directory.rows[2]["enabled"] = False
        await owner.auth.directory.sync()
    await drain(owner)
    for delay in state.RECHECK_DELAYS:
        upstream.directory.now += delay
        await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "needs_review"
        item = db.get_one(QuotaOperationItem, 1)
        assert item.released_at is None and item.note
        checks = db.scalars(select(QuotaAudit).where(QuotaAudit.action == "verify")).all()
        assert len(checks) == 3
        for audit in checks:
            assert audit.evidence
            obs = audit.evidence["observations"][0]
            assert obs["limit"] == 50 and obs["difference"] == "invalid"


async def test_verified_rows_survive_truncated_page(owner: Browser, upstream: Writer) -> None:
    """CR-005 只回查缺失项，完整性异常仍记入审计。"""
    await enqueue(owner, [2, 6])
    assert await executor.run_one(owner.auth)
    upstream.missing.add(6)
    upstream.broken = True
    upstream.targets.clear()
    await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperationItem, 1).status == "verified"
        assert db.get_one(QuotaOperationItem, 1).released_at
        assert db.get_one(QuotaOperationItem, 2).released_at is None
        audit = db.scalars(select(QuotaAudit).where(QuotaAudit.action == "verify")).one()
        assert audit.evidence and audit.evidence["message"] == "本页人数不足"
        assert [r["difference"] for r in audit.evidence["observations"]] == ["target", "error"]
    upstream.missing.clear()
    upstream.broken = False
    upstream.directory.now += state.RECHECK_DELAYS[0]
    await drain(owner)
    assert upstream.targets == [2, 6, 6]
    assert len(upstream.writes) == 1


@pytest.mark.parametrize("delay", [25, 120])
async def test_persistent_retry_after_and_manual_recheck(
    owner: Browser, upstream: Writer, delay: int
) -> None:
    """短、长等待均由持久化调度负责，恢复与人工核实不得提前回查。"""
    await enqueue(owner)
    assert await executor.run_one(owner.auth)
    upstream.throttle = str(delay)
    start = upstream.directory.now
    for attempt in range(1, 4):
        # 首次 429 必须立即交回执行器，不能在客户端内存中等 25 秒。
        async with asyncio.timeout(5):
            assert await executor.run_one(owner.auth)
        assert upstream.limited_calls == attempt
        if attempt == 3:
            response = await owner.http.post("quota-operations/1/reconcile")
            assert response.status_code == 200
        engine = owner.auth.directory.engine
        engine.dispose()
        with Session(engine) as db:
            batch = db.get_one(QuotaBatch, 1)
            expected = timestamp(start + timedelta(seconds=delay * attempt))
            assert batch.next_check_at == batch.retry_not_before == expected
            assert db.get_one(QuotaThrottle, "demo").limits_not_before == expected
        await cancellable_write(owner.auth.directory.engine, state.recover, owner.auth)
        for second in [0, 2, 7, delay - 1]:
            upstream.directory.now = start + timedelta(seconds=(attempt - 1) * delay + second)
            assert not await executor.run_one(owner.auth)
        upstream.directory.now = start + timedelta(seconds=attempt * delay)
    upstream.throttle = None
    await drain(owner)
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "succeeded"
    assert upstream.limited_calls == 3 and len(upstream.writes) == 1


async def test_filter_preview_request_with_member_and_job(owner: Browser, upstream: Writer) -> None:
    """CR-007 任务、成员历史和审计按同一预览关联，筛选不能扩大结果。"""
    result = (await owner.http.post(PREVIEWS, json=INPUT)).json()
    rid = result["requestId"]
    await confirm(owner, result["data"]["id"])
    await enqueue(owner, [6])
    for path in ["jobs", "members/2/quota-history", "audit-logs"]:
        found = await owner.http.get(
            path, params={"operationId": 1, "memberId": 2, "requestId": rid}
        )
        assert found.status_code == 200 and found.json()["meta"]["total"] == 1
        missing = await owner.http.get(path, params={"operationId": 2, "requestId": rid})
        assert missing.json()["meta"]["total"] == 0
    assert (await owner.http.get(f"members/6/quota-history?requestId={rid}")).json()["data"] == []


async def test_execution_declaration_and_legacy_replay(owner: Browser, upstream: Writer) -> None:
    """本轮 CR-001。旧页面可生成新预览，但其确认请求没有执行授权。"""
    pid = (await preview(owner))["id"]
    headers = {"Idempotency-Key": "same"}
    body = {"previewId": pid}
    upstream.calls.clear()
    for extra in ({}, {"execute": False}):
        result = await owner.http.post(OPERATIONS, json=body | extra, headers=headers)
        conflict(result, "EXECUTION_REQUIRED")
    for invalid in (1, "true", None):
        result = await owner.http.post(
            OPERATIONS, json=body | {"execute": invalid}, headers=headers
        )
        assert result.status_code == 422
    assert not upstream.calls and not await executor.run_one(owner.auth)
    with Session(owner.auth.directory.engine) as db:
        assert not db.scalar(select(QuotaOperation))
        assert not db.scalar(select(QuotaOperationItem))
    response = await confirm(owner, pid, "same")
    assert response.status_code == 202
    upstream.calls.clear()
    legacy = await owner.http.post(OPERATIONS, json=body, headers=headers)
    assert legacy.status_code == 202 and legacy.json()["data"] == response.json()["data"]
    assert not upstream.calls
    await drain(owner)
    assert len(upstream.writes) == 1
    with Session(owner.auth.directory.engine) as db:
        assert db.scalars(select(QuotaOperation)).one().execution_confirmed


@pytest.mark.parametrize("delay", [25, 120, 601])
async def test_precheck_wait_without_batch(owner: Browser, upstream: Writer, delay: int) -> None:
    """本轮 CR-003。首个写前复读失败时没有批次，第二个任务仍遵守等待及原截止时间。"""
    await enqueue(owner)
    await enqueue(owner, [6])
    upstream.throttle = str(delay)
    start = upstream.directory.now
    async with asyncio.timeout(5):
        assert await executor.run_one(owner.auth)
    engine = owner.auth.directory.engine
    engine.dispose()
    await cancellable_write(engine, state.recover, owner.auth)
    assert not await executor.run_one(owner.auth)
    with Session(engine) as db:
        assert db.get_one(QuotaOperation, 1).status == "failed"
        assert db.get_one(QuotaOperation, 2).started_at is None
        assert not db.scalar(select(QuotaBatch))
        assert db.get_one(QuotaThrottle, "demo").limits_not_before == timestamp(
            start + timedelta(seconds=delay)
        )
    upstream.directory.now = start + timedelta(seconds=delay, microseconds=-1)
    assert not await executor.run_one(owner.auth)
    assert not upstream.writes and upstream.limited_calls == 1
    upstream.throttle = None
    upstream.directory.now = start + timedelta(seconds=delay)
    await drain(owner)
    with Session(engine) as db:
        second = db.get_one(QuotaOperation, 2)
        assert second.status == ("expired" if delay > 600 else "succeeded")
        assert (second.started_at is None) == (delay > 600)
    assert [w["userIds"] for w in upstream.writes] == ([] if delay > 600 else [[str(UUID(int=6))]])


async def test_write_wait_allows_only_reads(owner: Browser, upstream: Writer) -> None:
    """本轮 CR-004。写接口等待不阻塞已发批次的 C4 核实，不允许其他写任务提前发送。"""
    await enqueue(owner, list(range(10, 31)))
    await enqueue(owner, [6])
    upstream.write_throttle = "120"
    start = upstream.directory.now
    assert await executor.run_one(owner.auth)
    assert not await executor.run_one(owner.auth)
    engine = owner.auth.directory.engine
    engine.dispose()
    await cancellable_write(engine, state.recover, owner.auth)
    upstream.directory.now += state.OBSERVATION_WINDOW
    await drain(owner)
    with Session(engine) as db:
        throttle = db.get_one(QuotaThrottle, "demo")
        assert throttle.update_not_before == timestamp(start + timedelta(seconds=120))
        assert throttle.limits_not_before is None
        assert db.get_one(QuotaBatch, 1).attempts == 1
        assert db.get_one(QuotaOperation, 1).status == "partial"
        assert db.get_one(QuotaOperationItem, 21).status == "not_sent"
        assert db.get_one(QuotaOperation, 2).started_at is None
        assert not state.blocked(db, "other", timestamp(start), write=True)
    upstream.directory.now = start + timedelta(seconds=120, microseconds=-1)
    assert not await executor.run_one(owner.auth)
    assert len(upstream.writes) == 1
    upstream.write_throttle = None
    upstream.directory.now += timedelta(microseconds=1)
    await drain(owner)
    assert [w["userIds"] for w in upstream.writes] == [
        [str(UUID(int=i)) for i in range(10, 30)],
        [str(UUID(int=6))],
    ]


async def test_upgrade_0013_preserves_wait_and_indexes_audit(
    owner: Browser, upstream: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本轮 CR-001、002、005。升级含可写预览的旧库，验证原键、回查时限和审计计划。"""
    pid = (await preview(owner))["id"]
    assert (await confirm(owner, pid)).status_code == 202
    await enqueue(owner, [6])
    path = tmp_path / "console.sqlite3"
    with (
        closing(sqlite3.connect(upstream.directory.path)) as source,
        closing(sqlite3.connect(path)) as copy,
    ):
        source.backup(copy)
    monkeypatch.setenv("CODEBUDDY_DATA_DIR", str(tmp_path))
    config = Config(ALEMBIC_INI)
    command.downgrade(config, "0013")
    wait_until = timestamp(upstream.directory.now + timedelta(seconds=25))
    with closing(sqlite3.connect(path)) as old, old:
        old.execute("PRAGMA foreign_keys = ON")
        old.execute(
            "UPDATE quota_operations SET status='verifying', started_at=confirmed_at WHERE id=2"
        )
        old.execute("UPDATE quota_operation_items SET status='verifying' WHERE operation_id=2")
        old.execute(
            """INSERT INTO quota_batches
            (enterprise_id,operation_id,intent_at,next_check_at,retry_not_before,attempts)
            SELECT enterprise_id,id,confirmed_at,?,?,1 FROM quota_operations WHERE id=2""",
            (wait_until, wait_until),
        )
        old.execute("""INSERT INTO quota_batch_targets
            (enterprise_id,operation_id,member_id,batch_id)
            VALUES ('demo',2,6,1)""")
    command.upgrade(config, "head")
    command.check(config)
    with open_database(tmp_path) as engine, monkeypatch.context() as changes:
        changes.setattr(owner.auth.directory, "engine", engine)
        await cancellable_write(engine, state.recover, owner.auth)
        assert not await executor.run_one(owner.auth)
        legacy = await owner.http.post(
            OPERATIONS, json={"previewId": pid}, headers={"Idempotency-Key": "first"}
        )
        assert legacy.status_code == 202 and legacy.json()["data"]["status"] == "expired"
        with Session(engine) as db:
            assert db.get_one(QuotaThrottle, "demo").limits_not_before == wait_until
            assert db.get_one(QuotaOperationItem, 1).status == "not_sent"
            assert db.get_one(QuotaOperationItem, 2).released_at is None
            plan = db.execute(
                text("""EXPLAIN QUERY PLAN SELECT * FROM quota_audit_logs
                WHERE enterprise_id='demo' AND preview_id=1 ORDER BY id""")
            ).all()
            assert any("ix_quota_audit_preview" in r.detail for r in plan)
            assert not any("TEMP B-TREE" in r.detail for r in plan)
            assert not db.execute(text("PRAGMA foreign_key_check")).all()
        upstream.directory.now += timedelta(seconds=25)
        upstream.limits[6] = {"cycleLimit": 50}
        await drain(owner)
        with Session(engine) as db:
            assert db.get_one(QuotaOperation, 2).status == "succeeded"
    assert not upstream.writes


async def test_a15_retention_after_session_and_link_cleanup(
    owner: Browser, upstream: Writer
) -> None:
    """跨年清理后，按原任务读取长期证据，待复核成员仍占用且只能回查。"""
    await owner.link(await owner.open())
    await owner.link(1, "reset")
    done = await enqueue(owner, [2])
    await drain(owner)
    upstream.skip.add(6)
    pending = await enqueue(owner, [6])
    await drain(owner)
    for delay in state.RECHECK_DELAYS:
        upstream.directory.now += delay
        await drain(owner)

    async def detail(oid: int) -> dict:
        response = await owner.http.get(f"{OPERATIONS}/{oid}")
        assert response.status_code == 200
        return response.json()["data"]

    async def snapshot(pid: int) -> dict:
        response = await owner.http.get(f"{PREVIEWS}/{pid}")
        assert response.status_code == 200
        return response.json()["data"]

    before = [await detail(oid) for oid in (done, pending)]
    previews = [await snapshot(job["previewId"]) for job in before]
    assert [job["status"] for job in before] == ["succeeded", "needs_review"]
    assert before[1]["items"][0]["releasedAt"] is None
    assert all(job["batches"] and job["audit"][-1]["action"] == "verify" for job in before)
    with closing(sqlite3.connect(upstream.directory.path)) as db:
        assert {r[0] for r in db.execute("SELECT purpose FROM account_tokens")} == {
            "reset",
            "activation",
        }
        assert db.execute("SELECT count(*) FROM sessions WHERE account_id=1").fetchone()[0] > 0
        upstream.directory.now += timedelta(days=400)
        await owner.prepare()
        assert db.execute("SELECT count(*) FROM account_tokens").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM sessions WHERE account_id=1").fetchone()[0] == 0
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    await owner.login(OWNER)
    assert [await detail(oid) for oid in (done, pending)] == before
    assert [await snapshot(job["previewId"]) for job in before] == previews
    upstream.limits[6] = {"cycleLimit": 50}
    upstream.targets.clear()
    assert (await owner.http.post(f"{OPERATIONS}/{pending}/reconcile")).status_code == 200
    await drain(owner)
    result = await detail(pending)
    assert result["status"] == "succeeded" and result["items"][0]["releasedAt"]
    assert result["audit"][: len(before[1]["audit"])] == before[1]["audit"]
    assert upstream.targets == [6] and len(upstream.writes) == 2


@asynccontextmanager
async def release_instance(data_dir: Path, mock: Writer) -> AsyncIterator[Authentication]:
    """走正式 lifespan，包括目录锁、启动恢复、调度和正常关停。传输始终为模拟。"""
    from functools import partial

    @asynccontextmanager
    async def simulated(config: Path, *, profile):
        async with httpx.AsyncClient(
            base_url=BASE_URL, transport=httpx.MockTransport(mock)
        ) as http:
            yield CodeBuddyClient(http, "demo", mock.directory.token, profile=profile)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CODEBUDDY_DATA_DIR", str(data_dir))
        patch.setenv("CODEBUDDY_ENTERPRISE_FILE", str(data_dir / "unused.env"))
        patch.setenv("CODEBUDDY_PUBLIC_ORIGIN", ORIGIN)
        patch.setenv("CODEBUDDY_USAGE_PROFILE", "e1-20261215")
        patch.setenv("CODEBUDDY_QUOTA_WRITE_ENABLED", "true")
        patch.setattr(main, "enterprise_client", simulated)
        patch.setattr(
            main, "DirectorySync", partial(DirectorySync, clock=lambda: mock.directory.now)
        )
        async with main.lifespan(main.app) as app_state:
            auth = app_state["auth"]
            assert isinstance(auth, Authentication)
            yield auth


def stop_after_send(data_dir: Path) -> None:
    """模拟上游已收下写请求但尚未响应，此时正常停止服务并退出子进程。"""
    assert multiprocessing.parent_process() is not None

    async def run() -> None:
        mock = Writer(Directory(data_dir / "console.sqlite3"))
        mock.reply.clear()
        async with asyncio.timeout(10):
            async with release_instance(data_dir, mock):
                await mock.sent.wait()
        assert len(mock.writes) == 1 and mock.limits[2] == {"cycleLimit": 50}

    asyncio.run(run())


async def test_a20_normal_restart_does_not_replay(
    owner: Browser, upstream: Writer, tmp_path: Path
) -> None:
    oid = await enqueue(owner)
    path = tmp_path / "console.sqlite3"
    with (
        closing(sqlite3.connect(upstream.directory.path)) as source,
        closing(sqlite3.connect(path)) as copy,
    ):
        source.backup(copy)
    child = multiprocessing.get_context("spawn").Process(target=stop_after_send, args=(tmp_path,))
    child.start()
    try:
        await asyncio.to_thread(child.join, 45)
        assert child.exitcode == 0
    finally:
        if child.is_alive():
            child.terminate()
            child.join()

    mock = Writer(Directory(path))
    mock.limits[2] = {"cycleLimit": 50}
    async with asyncio.timeout(10):
        async with release_instance(tmp_path, mock) as auth:
            with Session(auth.directory.engine) as db:
                batch = db.scalars(select(QuotaBatch)).one()
                assert batch.error and batch.finished_at is None and not batch.attempts
            mock.directory.now += state.OBSERVATION_WINDOW
            # 由定时器唤醒只读回查。没有请求入口或人工调用 run_one。
            while True:
                with Session(auth.directory.engine) as db:
                    if db.get_one(QuotaOperation, oid).status == "succeeded":
                        break
                await asyncio.sleep(0.05)
        async with release_instance(tmp_path, mock) as auth:
            with Session(auth.directory.engine) as db:
                assert db.scalars(select(QuotaBatch)).one().attempts == 1
                actions = list(db.scalars(select(QuotaAudit.action)))
                assert actions.count("intent") == actions.count("verify") == 1
    assert mock.targets == [2] and not mock.writes
