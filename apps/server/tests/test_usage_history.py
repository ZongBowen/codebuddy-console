"""M2-02 / A07–A10。按北京时间核对实际取数、历史事件与报表。"""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from conftest import OWNER, Browser, Directory
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_departments import MOVE, create, transfer
from test_usage_queries import CYCLE, options
from usage_support import (
    Upstream,
    daily_events,
    detail_page,
    event_fields,
    finished,
    query,
    read,
    row,
    submit,
)

from app.accounts.lifecycle import timestamp
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.usage import SHANGHAI
from app.main import create_app
from app.usage import executor
from app.usage.models import UsageDayCoverage, UsageEvent

pytestmark = pytest.mark.anyio


async def test_reuse_keeps_only_its_batch_and_date_segment(
    owner: Browser, e1: Upstream, remote: Directory
) -> None:
    e1.respond = daily_events
    e1.advance = timedelta(seconds=1)
    start = remote.now
    result = await finished(
        owner,
        await query(
            owner,
            {
                "startAt": "2026-11-14T00:00+08:00",
                "endExclusive": "2026-12-16T00:00+08:00",
            },
        ),
    )
    assert result["status"] == "complete"
    # 第一段 31 天，200 人 7 页，1 人 1 页。第二段两批各 1 页。
    assert len(e1.calls) == 10 and not e1.summaries
    assert result["collectedStart"] == timestamp(start)
    assert result["collectedEnd"] == timestamp(start + timedelta(seconds=10))
    for day, uid, begin, end in [(14, 1, 0, 7), (14, 201, 7, 8), (15, 1, 8, 9), (15, 201, 9, 10)]:
        one = await submit(
            owner,
            startAt=f"2026-12-{day}T00:00+08:00",
            endExclusive=f"2026-12-{day + 1}T00:00+08:00",
            memberIds=[uid],
        )
        assert one["report"]["totalUsed"] == f"{uid}.00000000"
        assert one["collectedStart"] == timestamp(start + timedelta(seconds=begin))
        assert one["collectedEnd"] == timestamp(start + timedelta(seconds=end))
    assert len(e1.calls) == 10


async def test_zero_check_does_not_extend_other_members_sample(
    owner: Browser, e1: Upstream, remote: Directory
) -> None:
    e1.advance = timedelta(seconds=1)
    start = remote.now
    both = await finished(owner, await submit(owner, memberIds=[1, 2]))
    assert both["collectedEnd"] == timestamp(start + timedelta(seconds=2))
    assert (await submit(owner))["collectedEnd"] == timestamp(start + timedelta(seconds=1))
    assert (await submit(owner, memberIds=[2]))["collectedEnd"] == both["collectedEnd"]
    assert len(e1.calls) == len(e1.summaries) == 1


def test_report_contract_limits_member_fields() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    report = schemas["QueryScope"]["properties"]["report"]["anyOf"][0]
    assert report == {"$ref": "#/components/schemas/UsageReport"}
    assert schemas["UsageReport"]["properties"]["members"]["items"] == {
        "$ref": "#/components/schemas/MemberUsage"
    }
    for name, fields in {
        "UsageReport": {"memberCount", "totalUsed", "members"},
        "Target": {
            "memberId",
            "userId",
            "name",
            "departmentId",
            "departmentName",
            "unknownJoinedAt",
            "present",
        },
        "MemberInfo": {
            "id",
            "name",
            "userId",
            "enabled",
            "present",
            "hasAccount",
            "isDepartmentAdmin",
            "version",
            "departmentId",
            "departmentName",
        },
        "MemberUsage": {
            "memberId",
            "userId",
            "name",
            "departmentId",
            "departmentName",
            "totalUsed",
        },
    }.items():
        assert schemas[name]["additionalProperties"] is False
        assert set(schemas[name]["properties"]) == fields == set(schemas[name]["required"])


def coverage(directory: DirectorySync) -> set[tuple[int, str]]:
    with Session(directory.engine) as db:
        return {(c.member_id, c.usage_date) for c in db.scalars(select(UsageDayCoverage))}


async def test_cycle_rechecks_unconfirmed_days_and_freezes_cutoff_at_creation(
    owner: Browser, upstream: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    upstream.cycle = CYCLE
    owner.confirmation_time = "03:00"
    cycle = (await options(owner))["currentId"]
    # 同一实时日读数会变化，只有确认后重新采集的值才能永久复用。
    amount = 0

    def events(body: dict) -> httpx.Response:
        window = body["timeRange"]
        first = datetime.fromisoformat(window["startTime"]).day
        last = datetime.fromisoformat(window["endTime"]).day
        return detail_page([row(amount, f"2026-12-{d} 00:00:00") for d in range(first, last + 1)])

    upstream.respond = events
    saved = []
    for when, total, last_day in [
        ("18T10:00", 7, 17),
        ("18T15:00", 8, 17),
        ("19T02:59", 12, 17),
        ("19T03:00", 14, 18),
    ]:
        amount += 1
        remote.now = datetime.fromisoformat(f"2026-12-{when}:00+08:00").astimezone(UTC)
        if when != "19T03:00":
            await owner.login(OWNER)
        pending = await query(owner, {"cycleId": cycle, "memberIds": [1]})
        assert pending["status"] == "queued"
        cutoff = timestamp(remote.now)
        if when == "19T02:59":
            remote.now += timedelta(minutes=1)
        async with executor.running(owner.auth):
            result = await finished(owner, pending)
        assert result["actualEndExclusive"] == cutoff
        assert result["report"]["totalUsed"] == f"{total}.00000000"
        assert coverage(directory) == {(1, f"2026-12-{d}") for d in range(12, last_day + 1)}
        saved.append(result)

    remote.now += timedelta(hours=6)
    await owner.login(OWNER)
    window = {"startAt": "2026-12-13T00:00+08:00", "endExclusive": "2026-12-16T00:00+08:00"}
    refresh = await submit(owner, **window)
    assert refresh["report"]["totalUsed"] == "3.00000000"
    assert refresh["collectedEnd"] == saved[0]["collectedEnd"]
    assert len({r["id"] for r in [*saved, refresh]}) == 5
    assert await read(owner, saved[2]["id"]) == saved[2]
    assert not upstream.summaries
    assert [(call["userIds"], call["timeRange"]) for call in upstream.calls] == [
        (
            [str(UUID(int=1))],
            {"startTime": f"2026-12-{first}T00:00:00+08:00", "endTime": f"2026-12-{last}+08:00"},
        )
        for first, last in [
            (12, "17T23:59:59"),
            (18, "18T09:59:59"),
            (18, "18T14:59:59"),
            (18, "18T23:59:59"),
            (19, "19T02:58:59"),
            (18, "18T23:59:59"),
            (19, "19T02:59:59"),
        ]
    ]


async def test_midnight_confirmation_and_member_day_gaps(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    remote.now = datetime(2026, 12, 18, tzinfo=SHANGHAI).astimezone(UTC)
    await owner.login(OWNER)
    e1.respond = daily_events
    end = "2026-12-18T00:00+08:00"
    # 甲有三天，乙缺最后一天，丙全缺。
    for member, stop in [(1, end), (2, "2026-12-17T00:00+08:00")]:
        initial = await finished(owner, await submit(owner, memberIds=[member], endExclusive=stop))
        assert initial["status"] == "complete"
    assert (1, "2026-12-17") in coverage(directory)
    e1.calls.clear()
    result = await finished(owner, await submit(owner, memberIds=[1, 2, 3], endExclusive=end))
    assert result["report"]["totalUsed"] == "18.00000000"
    assert len(coverage(directory)) == 9
    assert [(c["userIds"], c["timeRange"]) for c in e1.calls] == [
        (
            [str(UUID(int=i)) for i in ids],
            {
                "startTime": f"2026-12-{first}T00:00:00+08:00",
                "endTime": f"2026-12-{last}T23:59:59+08:00",
            },
        )
        for ids, first, last in [([3], 15, 16), ([2, 3], 17, 17)]
    ]
    assert not e1.summaries


async def test_departed_member_still_has_billed_history(
    owner: Browser, e1: Upstream, remote: Directory, directory: DirectorySync
) -> None:
    remote.rows.pop(201)
    remote.now += timedelta(minutes=1)
    await directory.sync()
    e1.respond = daily_events
    result = await finished(owner, await submit(owner, memberIds=[201]))
    assert result["targets"][0]["present"] is False
    assert result["report"]["totalUsed"] == "201.00000000"
    remote.now += timedelta(minutes=1)
    empty = await submit(
        owner,
        memberIds=[201],
        startAt="2026-12-16T09:31+08:00",
        endExclusive="2026-12-16T09:32+08:00",
    )
    assert empty["total"] == 0 and empty["report"]["members"] == []
    assert len(e1.calls) == 1 and e1.calls[0]["userIds"] == [str(UUID(int=201))]
    assert coverage(directory) == {(201, "2026-12-15")}


async def test_event_fields_round_trip_without_changing_local_identity(
    owner: Browser, admin: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    group = await create(owner, "本地研发处")
    assert (await owner.http.post(MOVE, json=transfer(group, (2, 1)))).status_code == 200
    admin.confirmation_time = "00:00"
    uid = str(UUID(int=2))
    fields = event_fields()
    first = row(1000, userId=uid) | fields
    assert len(first) == 25
    e1.items = [
        first,
        row(200, userId=uid, consumptionType="custom", packageId="extra"),
        {"principalType": "app", "creditConsumed": 50},
    ]
    result = await finished(admin, await submit(admin, memberIds=[2]))
    assert result["report"]["members"] == [
        {
            "name": "同名成员",
            "userId": uid,
            "memberId": 2,
            "departmentId": group,
            "departmentName": "本地研发处",
            "totalUsed": "1200.00000000",
        }
    ]
    assert "external-" not in json.dumps(result)
    assert (await admin.http.get("me")).json()["data"]["departmentName"] == "本地研发处"
    assert (await admin.http.get("members")).json()["data"][0]["name"] == "同名成员"
    with Session(directory.engine) as db:
        fixed, extra = db.scalars(select(UsageEvent).order_by(UsageEvent.id))
        assert fixed.missing_fields == []
        assert (fixed.user_id, fixed.usage_time_raw, fixed.principal_type) == (
            uid,
            first["usageTime"],
            "user",
        )
        assert json.loads(fixed.department_info or "") == fields["departmentInfo"]
        for name in (
            "user_name",
            "record_id",
            "request_id",
            "event_id",
            "event_type",
            "message_id",
            "trigger_id",
            "consumption_type",
            "package_id",
            "model_name",
            "client",
            "client_id",
            "app_name",
            "app_type",
            "instance_id",
            "oneid_user_id",
            "oneid_union_id",
            "oneid_alias_id",
            "oneid_username",
            "department_id",
        ):
            prefix, *suffix = name.split("_")
            key = prefix + "".join(part.title() for part in suffix)
            assert getattr(fixed, name) == fields[key]
        assert extra.package_id == "extra"
        coverage = db.scalars(select(UsageDayCoverage)).one()
        assert coverage.event_count == 2 and coverage.total_consumed == "1200.00000000"
        assert Decimal(fixed.credit_consumed) + Decimal(extra.credit_consumed) == 1200


async def test_credit_precision_checked_before_sum(
    owner: Browser, e1: Upstream, directory: DirectorySync
) -> None:
    e1.items = [row(1e-9), row(9e-9)]
    failed = await finished(owner, await submit(owner))
    assert failed["failureReason"] == "用量精度异常" and failed["report"] is None
    assert not coverage(directory)
    e1.items = [row(2), row(0.12), row(0.00000001)]
    saved = await finished(owner, await submit(owner))
    assert saved["report"]["totalUsed"] == "2.12000001"
    with Session(directory.engine) as db:
        assert db.scalars(select(UsageEvent.credit_consumed).order_by(UsageEvent.id)).all() == [
            "2.00000000",
            "0.12000000",
            "0.00000001",
        ]
        assert db.scalars(select(UsageDayCoverage.total_consumed)).one() == "2.12000001"
