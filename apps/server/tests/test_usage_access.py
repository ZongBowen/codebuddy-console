"""M2-02 / A10。逐次鉴权，验证按当前归属复用历史和整份报表拒绝路径。"""

import asyncio
from datetime import timedelta

import httpx
import pytest
from conftest import ADMIN, OWNER, Browser, Directory
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_departments import MOVE, create, transfer
from usage_support import PATH, Upstream, daily_events, expand_directory, finished, query, read

from app.directory.sync import DirectorySync
from app.usage.models import UsageDayCoverage, UsageEvent, UsageQuery

pytestmark = pytest.mark.anyio
NOVEMBER = {"startAt": "2026-11-01T00:00+08:00", "endExclusive": "2026-12-01T00:00+08:00"}
WEEK = {"startAt": "2026-11-05T00:00+08:00", "endExclusive": "2026-11-12T00:00+08:00"}


def denied(response: httpx.Response, status: int = 404) -> None:
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"error", "requestId"}
    assert response.json()["error"] == {
        "code": "NOT_FOUND" if status == 404 else "UNAUTHORIZED",
        "message": "查询或所选范围不存在" if status == 404 else "会话已失效，请重新登录",
        "retryable": False,
    }


async def move(owner: Browser, group: int, members: list[int], version: int = 1) -> None:
    body = transfer(group, *[(mid, version) for mid in members])
    assert (await owner.http.post(MOVE, json=body)).status_code == 200


async def test_300_member_month_reused_for_current_department_and_old_ids(
    owner: Browser, admin: Browser, remote: Directory, directory: DirectorySync, e1: Upstream
) -> None:
    expand_directory(remote, 300)
    await directory.sync()
    e1.respond = daily_events
    admin.confirmation_time = "00:00"
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    original = list(range(2, 32))
    await move(owner, a, original)
    await move(owner, b, [32, 33])
    month = await finished(owner, await query(owner, NOVEMBER))
    assert month["report"]["totalUsed"] == f"{sum(range(1, 301)) * 30}.00000000"
    assert len(e1.calls) == 9
    with Session(directory.engine) as db:
        assert db.scalar(select(func.count()).select_from(UsageDayCoverage)) == 9000
        assert db.scalar(select(func.count()).select_from(UsageEvent)) == 9000
    e1.calls.clear()
    assert (await query(owner, WEEK | {"memberIds": [300]}))["report"][
        "totalUsed"
    ] == "2100.00000000"
    before = await query(admin, WEEK)
    assert before["total"] == before["report"]["memberCount"] == 30
    assert [r["memberId"] for r in before["report"]["members"]] == original
    assert before["report"]["totalUsed"] == f"{sum(original) * 7}.00000000"
    for qid in (month["id"], 99999):
        denied(await admin.http.get(f"{PATH}/{qid}"))
    for selection in (
        {"memberIds": [2, 32]},
        {"memberIds": [34]},
        {"memberIds": [99999]},
        {"departmentId": b},
        {"unassigned": True},
    ):
        denied(await admin.http.post(PATH, json=WEEK | selection))

    # 调出者在第二页。第一页和报表也必须全部拒绝。
    await move(owner, b, [31], 2)
    await move(owner, a, [32], 2)
    for page in [1, 2]:
        denied(await admin.http.get(f"{PATH}/{before['id']}?page={page}"))
    current = original[:-1] + [32]
    after = await query(admin, WEEK)
    assert after["id"] != before["id"]
    assert after["report"]["totalUsed"] == f"{sum(current) * 7}.00000000"
    assert [r["memberId"] for r in after["report"]["members"]] == current
    assert all(r["departmentId"] == a for r in after["report"]["members"])
    # 日内条件强制走事件筛选，整日与日内不能重复累计。
    partial = await query(admin, WEEK | {"startAt": "2026-11-05T00:01+08:00"})
    assert partial["report"]["totalUsed"] == f"{sum(current) * 6}.00000000"
    assert await read(owner, before["id"]) == before
    assert await read(owner, month["id"]) == month
    remote.now += timedelta(days=120)
    await owner.login(OWNER)
    await admin.login(ADMIN)
    assert await read(owner, before["id"]) == before
    assert await read(admin, after["id"]) == after
    denied(await admin.http.get(f"{PATH}/{before['id']}"))
    assert (await query(admin, WEEK))["report"] == after["report"]
    assert not e1.calls and not e1.summaries


@pytest.mark.parametrize("disable", [False, True], ids=["transfer", "disable"])
async def test_revoke_stops_access_to_old_results_and_inflight_work(
    owner: Browser, admin: Browser, e1: Upstream, directory: DirectorySync, disable: bool
) -> None:
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    await move(owner, a, [2, 3])
    await move(owner, b, [5])
    e1.respond = daily_events
    admin.confirmation_time = "00:00"
    cached = await finished(owner, await query(owner, WEEK | {"memberIds": [2, 3, 5]}))
    old = await query(admin, WEEK)
    assert old["status"] == "complete" and old["total"] == 2
    assert (await read(admin, old["id"])) == old

    e1.calls.clear()
    e1.started.clear()
    e1.release.clear()
    pending = await query(admin, NOVEMBER)
    await asyncio.wait_for(e1.started.wait(), 5)
    queued = await query(admin, NOVEMBER)
    assert (await read(admin, pending["id"]))["status"] == "running"
    assert queued["status"] == "queued"
    if disable:
        change = await owner.http.patch("accounts/2", json={"action": "disable"})
    else:
        change = await owner.http.post(MOVE, json=transfer(b, (2, 2)) | {"expectedDemotions": [2]})
    assert change.status_code == 200
    for target in (cached, old, pending, queued):
        denied(await admin.http.get(f"{PATH}/{target['id']}"), 401)
    for group in (a, b):
        denied(await admin.http.post(PATH, json=WEEK | {"departmentId": group}), 401)
    e1.release.set()
    for target in (pending, queued):
        result = await finished(owner, target)
        assert result["status"] == "failed" and result["report"] is None
        denied(await admin.http.get(f"{PATH}/{target['id']}"), 401)
    assert await read(owner, old["id"]) == old
    assert old["report"]["members"][0]["departmentName"] == "甲处"
    with Session(directory.engine) as db:
        assert db.scalar(select(func.count()).select_from(UsageQuery)) == 4
        assert db.scalar(select(func.count()).select_from(UsageDayCoverage)) == 21
        assert db.scalar(select(func.count()).select_from(UsageEvent)) == 21
    assert len(e1.calls) == 2 and not e1.summaries

    if not disable:
        account = (await owner.http.get("accounts", params={"email": ADMIN})).json()["data"][0]
        grant = {
            "action": "grant_admin",
            "version": account["version"],
            "memberVersion": account["memberVersion"],
        }
        assert (await owner.http.patch("accounts/2", json=grant)).status_code == 200
        await admin.consume(await owner.link(2))
        await admin.login(ADMIN)
        denied(await admin.http.get(f"{PATH}/{old['id']}"))
        denied(await admin.http.post(PATH, json=WEEK | {"memberIds": [3]}))
        new = await query(admin, WEEK)
        assert [m["memberId"] for m in new["report"]["members"]] == [2, 5]
        assert new["report"]["totalUsed"] == "49.00000000"
        assert len(e1.calls) == 2 and not e1.summaries


async def test_shared_id_hides_progress_and_failure(
    owner: Browser, admin: Browser, e1: Upstream
) -> None:
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    await move(owner, a, [2])
    await move(owner, b, [5])
    e1.release.clear()
    e1.respond = lambda _: httpx.Response(403)
    other = await query(owner, WEEK | {"departmentId": b})
    await asyncio.wait_for(e1.started.wait(), 5)
    enterprise = await query(owner, WEEK)
    assert (await read(owner, other["id"]))["status"] == "running"
    assert enterprise["status"] == "queued"
    for target in (other, enterprise):
        denied(await admin.http.get(f"{PATH}/{target['id']}"))
    e1.release.set()
    for target in (other, enterprise):
        assert (await finished(owner, target))["failureReason"] == "HTTP 403"
        denied(await admin.http.get(f"{PATH}/{target['id']}"))
    assert len(e1.calls) == 2
