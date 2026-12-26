"""M2-03 / A16–A17。成功快照、当前授权与独立限额读取。"""

import asyncio
from datetime import timedelta
from uuid import UUID

import pytest
from conftest import Browser, Directory
from test_departments import create
from test_usage_access import denied, move
from test_usage_queries import CYCLE, options
from usage_support import PATH, Upstream, daily_events, finished, query, read, row, submit

from app.accounts.lifecycle import timestamp
from app.directory.sync import DirectorySync

pytestmark = pytest.mark.anyio


async def get(browser: Browser, result: dict, suffix: str):
    response = await browser.http.get(f"{PATH}/{result['id']}/{suffix}")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["data"]


async def refresh(browser: Browser, result: dict) -> dict:
    response = await browser.http.post(f"{PATH}/{result['id']}/refresh")
    assert response.status_code == 200
    created = response.json()["data"]
    assert created["id"] != result["id"]
    return await finished(browser, created)


async def test_four_members_and_permissions(owner: Browser, admin: Browser, e1: Upstream) -> None:
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    await move(owner, a, [2, 3])
    await move(owner, b, [5])
    admin.confirmation_time = "00:00"
    e1.items = [
        row(amount, userId=str(UUID(int=mid)))
        for mid, amount in [(2, 12.5), (3, 0), (5, 7.25), (1, 0.25)]
    ]
    whole = await finished(owner, await submit(owner, memberIds=[1, 2, 3, 5]))
    summary = await get(owner, whole, "members?pageSize=2&page=2")
    assert summary["summary"] == {
        "totalUsed": "20.00000000",
        "memberCount": 4,
        "activeCount": 3,
        "averageUsed": "5.00",
    }
    assert [r["memberId"] for r in summary["members"]] == [1, 3]
    groups = await get(owner, whole, "departments")
    assert [(g["departmentName"], g["totalUsed"]) for g in groups] == [
        ("甲处", "12.50000000"),
        ("乙处", "7.25000000"),
        (None, "0.25000000"),
    ]
    assert (await get(owner, whole, "members?unassigned=true"))["members"] == summary["members"][:1]
    group = await get(owner, whole, f"members?departmentId={a}")
    assert group["summary"] == {
        "totalUsed": "12.50000000",
        "memberCount": 2,
        "activeCount": 1,
        "averageUsed": "6.25",
    }
    local = await finished(
        admin,
        await query(admin, {"startAt": whole["startAt"], "endExclusive": whole["endExclusive"]}),
    )
    assert await get(admin, local, "members") == group
    assert (await admin.http.get(f"{PATH}/{local['id']}/departments")).status_code == 403
    for suffix in ("members/5", "members?unassigned=true", f"members?departmentId={b}"):
        denied(await admin.http.get(f"{PATH}/{local['id']}/{suffix}"))
    for suffix in ("members", "members/2"):
        denied(await admin.http.get(f"{PATH}/{whole['id']}/{suffix}"))
    denied(await admin.http.post(f"{PATH}/{whole['id']}/refresh"))
    assert not e1.limit_calls
    detail = await get(admin, local, "members/2")
    assert detail["currentLimit"] == 10 and detail["observedAt"]
    assert detail["remaining"] is None and detail["utilizationPercent"] is None
    assert "不可见" not in str(detail)
    assert (await refresh(owner, local))["total"] == 2

    await move(owner, b, [3], 2)
    denied(await admin.http.get(f"{PATH}/{local['id']}/members/2"))
    denied(await admin.http.post(f"{PATH}/{local['id']}/refresh"))
    assert len(e1.limit_calls) == 1
    assert await get(owner, whole, "departments") == groups
    updated = await refresh(owner, whole)
    assert updated["total"] == 4 and updated["collectedStart"] == whole["collectedStart"]
    assert (await get(owner, updated, f"members?departmentId={a}"))["summary"]["memberCount"] == 1
    assert len(e1.calls) == 1 and not e1.summaries


async def test_empty_and_exact_totals(owner: Browser, e1: Upstream) -> None:
    empty = await refresh(owner, await submit(owner, memberIds=[]))
    assert not e1.calls
    assert (await get(owner, empty, "members"))["summary"] == {
        "memberCount": 0,
        "activeCount": 0,
        "totalUsed": "0.00000000",
        "averageUsed": None,
    }
    assert await get(owner, empty, "departments") == []
    e1.items = [row(0.005, userId=str(UUID(int=i))) for i in [3, 2]]
    result = await finished(owner, await submit(owner, memberIds=[2, 3]))
    ranking = await get(owner, result, "members")
    assert ranking["summary"]["totalUsed"] == "0.01000000"
    assert ranking["summary"]["averageUsed"] == "0.01"
    assert [r["memberId"] for r in ranking["members"]] == [2, 3]


async def test_missing_member_no_dashboard(owner: Browser, e1: Upstream) -> None:
    e1.zero = False
    e1.release.clear()
    pending = await submit(owner, memberIds=[1, 2])
    await asyncio.wait_for(e1.started.wait(), 5)
    for suffix in ("members", "departments", "members/1"):
        denied(await owner.http.get(f"{PATH}/{pending['id']}/{suffix}"))
    e1.release.set()
    result = await finished(owner, pending)
    assert result["status"] == "failed" and result["report"] is None
    for suffix in ("members", "departments", "members/1"):
        denied(await owner.http.get(f"{PATH}/{result['id']}/{suffix}"))
    assert not e1.limit_calls
    e1.zero = True
    retried = await refresh(owner, result)
    assert retried["status"] == "complete" and retried["total"] == 2
    assert e1.calls[0]["userIds"] == e1.calls[1]["userIds"]


async def test_cycle_limits_and_mixed_refresh(
    owner: Browser, e1: Upstream, remote: Directory
) -> None:
    e1.cycle = CYCLE
    e1.respond = daily_events
    cycle = (await options(owner))["currentId"]
    original = await finished(owner, await query(owner, {"cycleId": cycle, "memberIds": [3]}))
    assert len(e1.calls) == 2
    assert original["report"]["totalUsed"] == "15.00000000"
    e1.calls.clear()
    remote.now += timedelta(minutes=1)
    updated = await refresh(owner, original)
    assert len(e1.calls) == 1 and e1.calls[0]["timeRange"]["startTime"].startswith("2026-12-16")
    assert updated["actualEndExclusive"] == timestamp(remote.now)
    assert updated["cycleId"] == cycle and updated["total"] == 1
    for fields, kind, percent, remaining in [
        ({"cycleLimit": 10}, "limited", "150.00", "-5.00000000"),
        ({"cycleLimit": 90}, "limited", "16.67", "75.00000000"),
        ({"cycleLimit": -1}, "unlimited", None, None),
        ({}, "unknown", None, None),
    ]:
        e1.limit = fields
        detail = await get(owner, original, "members/3")
        assert detail["limitKind"] == kind and detail["observedAt"] == timestamp(remote.now)
        assert (detail["utilizationPercent"], detail["remaining"]) == (percent, remaining)
        assert detail["member"] == original["report"]["members"][0]
    e1.limit = {"cycleLimit": 90}
    e1.cycle = CYCLE | {"cycleStart": "", "cycleEnd": "", "nextCycleStart": ""}
    assert (await get(owner, original, "members/3"))["remaining"] is None
    assert e1.limit_calls == [[str(UUID(int=3))]] * 5
    assert await read(owner, original["id"]) == original
    assert len(e1.calls) == 1


async def test_transfer_during_limit_read(owner: Browser, admin: Browser, e1: Upstream) -> None:
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    await move(owner, a, [2, 3])
    e1.respond = daily_events
    result = await finished(admin, await submit(admin, memberIds=[2, 3]))
    e1.limit_release.clear()
    request = asyncio.create_task(admin.http.get(f"{PATH}/{result['id']}/members/2"))
    await asyncio.wait_for(e1.limit_started.wait(), 5)
    try:
        await move(owner, b, [3], 2)
    finally:
        e1.limit_release.set()
    denied(await request)


async def test_departed_and_unavailable_limit(
    owner: Browser, remote: Directory, directory: DirectorySync, e1: Upstream
) -> None:
    e1.items = [row(0, userId=str(UUID(int=3)))]
    result = await finished(owner, await submit(owner, memberIds=[3]))
    ranking = await get(owner, result, "members")
    assert ranking["summary"] == {
        "totalUsed": "0.00000000",
        "memberCount": 1,
        "activeCount": 0,
        "averageUsed": "0.00",
    }
    # 限额接口误返回另一人时不得采用其数值，也不影响原用量。
    e1.limit = {"cycleLimit": 123, "userId": str(UUID(int=2))}
    detail = await get(owner, result, "members/3")
    assert detail["limitKind"] == "unknown" and detail["currentLimit"] is None
    assert detail["observedAt"] is None
    remote.rows.pop(3)
    remote.now += timedelta(minutes=1)
    await directory.sync()
    assert (await get(owner, result, "members/3"))["limitKind"] == "departed"
    assert await get(owner, result, "members") == ranking
    assert len(e1.limit_calls) == 1


async def test_dashboard_requires_p2_and_csrf(owner: Browser, admin: Browser) -> None:
    scope = await submit(owner)
    assert scope["status"] == "scope_only"
    for suffix in ("members", "departments", "members/1"):
        path = f"{PATH}/{scope['id']}/{suffix}"
        denied(await owner.http.get(path))
        assert (await admin.http.get(path)).status_code == 403
    assert (await admin.http.post(f"{PATH}/{scope['id']}/refresh")).status_code == 403
    response = await owner.http.post(f"{PATH}/{scope['id']}/refresh", headers={"X-CSRF-Token": ""})
    assert response.status_code == 403 and response.json()["error"]["code"] == "CSRF"
