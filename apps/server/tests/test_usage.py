import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.usage import MemberLimit, TimeWindow
from app.usage.reader import UsageReader

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 15, 2, 30, tzinfo=UTC)
WINDOW = TimeWindow(NOW - timedelta(days=5), NOW)
A, B, C, D = USERS = tuple(UUID(int=i) for i in range(1, 5))
CYCLE = {
    "cycleMode": "natural_month",
    "cycleType": "MONTHLY",
    "cycleStart": "2026-11-01T00:00:00+08:00",
    "cycleEnd": "2026-11-30T23:59:59+08:00",
    "nextCycleStart": "2026-12-01T00:00:00+08:00",
}
PREFIX = "/api/v1/enterprises/demo/openapi/usage/"
READS = {("GET", "quota-cycle"), ("POST", "members/query"), ("POST", "members/limit-query")}
type Payload = dict[str, object]


def ok(data: Mapping[str, object], request_id: str = "req-demo") -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "requestId": request_id, "data": data})


def row(uid: UUID, **fields: object) -> Payload:
    return {"userId": str(uid), **fields}


def page(*items: Payload, **changes: object) -> httpx.Response:
    data: Payload = {"pageNum": 1, "pageSize": 500, "totalCount": len(items), "items": items}
    return ok(data | changes)


class Remote:
    def __init__(self) -> None:
        self.queue: deque[httpx.Response | Exception | Callable[[Payload], httpx.Response]] = (
            deque()
        )
        self.calls: list[tuple[str, Payload]] = []
        self.writes = 0
        self.now = NOW
        self.token = SecretStr(uuid4().hex)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(PREFIX)
        if (request.method, path) not in READS:
            self.writes += 1
            pytest.fail("只读测试中出现未授权的上游操作")
        assert request.url.host == "mock.invalid" and not request.url.params
        assert request.headers["Authorization"] == f"Bearer {self.token.get_secret_value()}"
        body = json.loads(request.content) if request.content else {}
        if path == "quota-cycle":
            assert not request.content
        else:
            keys = {"userIds", "pageNum", "pageSize"}
            if path == "members/query":
                keys.update({"startTime", "endTime"})
            assert body.keys() == keys and body["userIds"]
        self.calls.append((path, body))
        response = self.queue.popleft()
        if isinstance(response, Exception):
            raise response
        return response(body) if callable(response) else response


type Setup = tuple[CodeBuddyClient, Remote]


@pytest.fixture
async def setup() -> AsyncIterator[Setup]:
    remote = Remote()
    async with httpx.AsyncClient(
        base_url="https://mock.invalid/api/v1", transport=httpx.MockTransport(remote)
    ) as http:
        yield CodeBuddyClient(http, "demo", remote.token), remote
    assert remote.writes == 0
    assert not remote.queue


def reader(
    setup: Setup, *, inclusive: bool = True, batch: int = 500, size: int = 500
) -> UsageReader:
    client, remote = setup
    return UsageReader(
        client, end_inclusive=inclusive, clock=lambda: remote.now, batch_size=batch, page_size=size
    )


@pytest.mark.parametrize("inclusive", [True, False])
async def test_adjacent_windows_equal_combined(setup: Setup, inclusive: bool) -> None:
    _, remote = setup
    service = reader(setup, inclusive=inclusive)
    start = datetime.fromisoformat(CYCLE["cycleStart"])
    boundary = datetime.fromisoformat(CYCLE["nextCycleStart"])
    second = timedelta(seconds=1)
    events = [
        (start - second, 16),
        (start, 1),
        (boundary - second, 2),
        (boundary, 4),
        (boundary + second, 8),
    ]

    def aggregate(body: Payload) -> httpx.Response:
        left = datetime.fromisoformat(str(body["startTime"]))
        right = datetime.fromisoformat(str(body["endTime"]))
        assert left.utcoffset() is not None and right.utcoffset() is not None
        used = sum(n for t, n in events if t >= left and (t <= right if inclusive else t < right))
        return page(row(A, totalUsed=used))

    remote.now = start + second
    remote.queue.extend([ok(CYCLE), aggregate, aggregate, aggregate])
    cycle = await service.cycle()
    assert cycle.window is not None and cycle.window == TimeWindow(start, boundary)
    assert cycle.observed_at == remote.now and cycle.request_id == "req-demo"
    assert cycle.data.model_dump(by_alias=True) == CYCLE
    remote.now = NOW
    first = await service.usage([A], cycle.window)
    following = await service.usage([A], TimeWindow(boundary, boundary + second))
    combined = await service.usage([A], TimeWindow(start, boundary + second))
    assert first.obtained == 3 and following.obtained == 4
    assert combined.obtained == first.obtained + following.obtained == 7
    assert [path for path, _ in remote.calls] == ["quota-cycle"] + ["members/query"] * 3


async def test_empty_subscription_still_allows_custom_range(setup: Setup) -> None:
    _, remote = setup
    service = reader(setup)
    remote.queue.extend(
        [
            ok(dict(CYCLE, cycleMode="default", cycleStart="", cycleEnd="", nextCycleStart="")),
            page(row(A, totalUsed=0)),
        ]
    )
    cycle = await service.cycle()
    assert cycle.window is None and cycle.data.cycle_mode == "default"
    assert (await service.usage([A], WINDOW)).obtained == 0


async def test_subscription_dates_are_not_derived_from_monthly_tier(setup: Setup) -> None:
    _, remote = setup
    remote.now = datetime(2026, 12, 1, tzinfo=UTC)
    remote.queue.append(
        ok(
            dict(
                CYCLE,
                cycleMode="default",
                cycleStart="2026-11-12T00:00:00+08:00",
                cycleEnd="2026-12-11T23:59:59+08:00",
                nextCycleStart="2026-12-12T00:00:00+08:00",
            )
        )
    )
    cycle = await reader(setup).cycle()
    assert cycle.data.cycle_type == "MONTHLY"
    assert cycle.window == TimeWindow(
        datetime(2026, 11, 11, 16, tzinfo=UTC), datetime(2026, 12, 11, 16, tzinfo=UTC)
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"cycleStart": ""},
        {"cycleStart": None},
        {"cycleStart": CYCLE["nextCycleStart"]},
        {"cycleEnd": "2026-11-30T23:59:59"},
        {"cycleEnd": "2026-11-30T23:59:59.5+08:00"},
        {"nextCycleStart": "2026-12-01T00:00:01+08:00"},
        {"cycleMode": "other"},
        {"cycleType": ""},
    ],
)
async def test_bad_cycle_is_never_an_empty_subscription(setup: Setup, changes: Payload) -> None:
    _, remote = setup
    remote.queue.append(ok(CYCLE | changes))
    with pytest.raises(CodeBuddyError) as exc:
        await reader(setup).cycle()
    assert exc.value.request_id == "req-demo"


async def test_freeze_cutoff_across_pages_and_batches(setup: Setup) -> None:
    _, remote = setup
    remote.now = NOW.replace(microsecond=250000)
    service = reader(setup, batch=3, size=2)

    def advance(_: Payload) -> httpx.Response:
        remote.now += timedelta(minutes=10)
        return page(row(B, totalUsed=0), row(A, totalUsed=12.50), pageSize=2, totalCount=3)

    remote.queue.extend(
        [
            advance,
            page(row(C, totalUsed=7.25), pageSize=2, totalCount=3, pageNum=2),
            page(row(D, totalUsed=0.25), pageSize=2),
        ]
    )
    future = TimeWindow(WINDOW.start, NOW + timedelta(days=1))
    result = await service.usage([*USERS, A], future)
    assert result.window == WINDOW
    assert result.report.targets == USERS
    assert result.status == "complete" and result.obtained == Decimal("20.00")
    assert result.average == Decimal("5.00") and len(result.verified) == 4
    assert result.verified[A] + result.verified[B] == Decimal("12.50")
    assert result.report.batches[0].finished_at == remote.now
    assert [body for _, body in remote.calls] == [
        {
            "userIds": list(map(str, group)),
            "pageNum": number,
            "pageSize": 2,
            "startTime": WINDOW.start.isoformat(),
            "endTime": (NOW - timedelta(seconds=1)).isoformat(),
        }
        for group, number in [(USERS[:3], 1), (USERS[:3], 2), ((D,), 1)]
    ]


async def test_empty_targets_and_invalid_time_do_not_query(setup: Setup) -> None:
    _, remote = setup
    service = reader(setup)
    result = await service.usage([], WINDOW)
    assert result.status == "complete" and result.average is None and not result.verified
    assert not (await service.limits([])).items
    for start in (NOW.replace(tzinfo=None), NOW.replace(microsecond=1), NOW):
        with pytest.raises(ValueError):
            TimeWindow(start, NOW)
    with pytest.raises(ValueError):
        await service.usage([A], TimeWindow(NOW, NOW + timedelta(hours=1)))
    assert not remote.calls


@pytest.mark.parametrize("kind", ["未返回", "无效", "截断", "中断", "无用量字段"])
async def test_partial_reconciliation(setup: Setup, kind: str) -> None:
    _, remote = setup
    service = reader(setup, size=2)
    first = [row(A, totalUsed=12.50), row(B, totalUsed=0, authStatus="unauthorized")]
    last = row(D, totalUsed=0.25)
    total = 3 if kind in {"未返回", "无效"} else 4
    invalid = [str(C)] if kind == "无效" else []
    common = {"pageSize": 2, "totalCount": total, "invalidUserIds": invalid}
    remote.queue.append(page(*first, **common))
    if kind == "中断":
        remote.queue.append(httpx.Response(401, json={"requestId": "req-auth"}))
    elif kind == "无用量字段":
        remote.queue.append(page(row(C), last, pageNum=2, **common))
    else:
        remote.queue.append(page(last, pageNum=2, **common))

    result = await service.usage(USERS, WINDOW)
    report = result.report
    assert result.status == "partial" and result.average is None
    assert result.verified[B] == 0
    assert report.items[B].auth_status == "unauthorized"
    assert report.invalid_ids == ({C} if kind == "无效" else set())
    assert report.pages_complete == (kind not in {"截断", "中断"})
    if kind == "中断":
        assert report.batches[0].failed_page == 2 and report.batches[0].error == "HTTP 401"
        assert report.batches[0].request_ids == ("req-demo", "req-auth")
        assert report.missing_ids == {C, D} and result.obtained == Decimal("12.50")
    else:
        assert len(result.verified) == 3 and result.obtained == Decimal("12.75")
        assert report.missing_ids == ({C} if kind in {"未返回", "截断"} else set())
        if kind == "无用量字段":
            assert report.items[C].total_used is None
        if kind == "截断":
            assert report.batches[0].error == "本页人数不足"


async def test_only_explicit_numeric_usage_counts(setup: Setup) -> None:
    _, remote = setup
    remote.queue.extend(
        [
            page(
                *(
                    row(uid, totalUsed=v)
                    for uid, v in zip(USERS, [None, "0", False, -1], strict=True)
                )
            ),
            page(totalCount=0, invalidUserIds=list(map(str, USERS))),
        ]
    )
    for invalid_ids in (set(), set(USERS)):
        result = await reader(setup).usage(USERS, WINDOW)
        assert result.status == "failed" and result.report.pages_complete
        assert not result.verified and result.obtained is None and result.average is None
        assert result.report.invalid_ids == invalid_ids and not result.report.missing_ids


async def test_decimal_is_parsed_from_json_text(setup: Setup) -> None:
    _, remote = setup
    raw = page(row(A, totalUsed="EXACT"), row(B, totalUsed=0.1)).content
    remote.queue.append(
        httpx.Response(200, content=raw.replace(b'"EXACT"', b"0.1234567890123456789"))
    )
    result = await reader(setup).usage([A, B], WINDOW)
    assert result.verified[A] == Decimal("0.1234567890123456789")
    assert result.obtained == Decimal("0.2234567890123456789")


async def test_small_usage_survives_sum_and_invalid_exponent_is_not_zero(setup: Setup) -> None:
    _, remote = setup
    raw = page(row(A, totalUsed=1), row(B, totalUsed=1e-32), row(C, totalUsed="HUGE")).content
    remote.queue.append(httpx.Response(200, content=raw.replace(b'"HUGE"', b"1e1000000")))
    result = await reader(setup).usage([A, B, C], WINDOW)
    assert result.status == "partial" and C not in result.verified
    assert result.obtained == Decimal("1.00000000000000000000000000000001")


async def test_average_preserves_small_usage_before_display_rounding(setup: Setup) -> None:
    _, remote = setup
    remote.queue.append(page(row(A, totalUsed=0.01), row(B, totalUsed=1e-32)))
    result = await reader(setup).usage([A, B], WINDOW)
    assert result.obtained == Decimal("0.01000000000000000000000000000001")
    average = result.average
    assert average is not None
    assert average == Decimal("0.005000000000000000000000000000005")
    assert average.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN) == Decimal("0.01")


@pytest.mark.parametrize(
    "change",
    [
        {"pageNum": 1},
        {"pageSize": 3},
        {"totalCount": 3},
        {"totalCount": True},
        {"items": [row(C, totalUsed=7), row(C, totalUsed=7)]},
        {"items": [row(UUID(int=5), totalUsed=7), row(D, totalUsed=1)]},
        {"invalidUserIds": [str(UUID(int=5))]},
        {"invalidUserIds": ["bad-id"]},
    ],
)
async def test_invalid_second_page_never_completes(setup: Setup, change: Payload) -> None:
    _, remote = setup
    remote.queue.extend(
        [
            page(row(A, totalUsed=0), row(B, totalUsed=2), pageSize=2, totalCount=4),
            ok(
                {
                    "pageNum": 2,
                    "pageSize": 2,
                    "totalCount": 4,
                    "items": [row(C, totalUsed=7), row(D, totalUsed=1)],
                }
                | change
            ),
        ]
    )
    result = await reader(setup, size=2).usage(USERS, WINDOW)
    assert result.report.batches[0].failed_page == 2
    assert result.status == "partial" and result.verified == {A: 0, B: 2}
    assert result.report.missing_ids == {C, D}


@pytest.mark.parametrize("conflict", ["重复返回", "列为无效", "列为无效且总数变化"])
async def test_conflicting_previous_value_is_excluded(setup: Setup, conflict: str) -> None:
    _, remote = setup
    second = (
        page(row(A, totalUsed=3), pageNum=2, pageSize=2, totalCount=3)
        if conflict == "重复返回"
        else page(row(C, totalUsed=7), pageNum=2, pageSize=2, totalCount=3, invalidUserIds=[str(A)])
    )
    remote.queue.extend(
        [
            page(
                row(A, totalUsed=1),
                row(B, totalUsed=0),
                pageSize=2,
                totalCount=4 if conflict == "列为无效且总数变化" else 3,
            ),
            second,
        ]
    )
    result = await reader(setup, size=2).usage(USERS, WINDOW)
    assert result.status == "partial" and result.verified == {B: 0}
    assert not result.report.pages_complete and result.average is None


@pytest.mark.parametrize(
    "pagination", [{"pageNum": 1, "pageSize": 2}, {"pageNum": 2, "pageSize": 3}]
)
@pytest.mark.parametrize("invalid", [True, False])
async def test_bad_pagination_revokes_conflicting_values(
    setup: Setup, pagination: Payload, invalid: bool
) -> None:
    _, remote = setup
    service = reader(setup, size=2)
    for field in ("totalUsed", "cycleLimit"):
        first = page(row(A, **{field: 5}), row(B, **{field: 2}), pageSize=2, totalCount=3)
        second = page(
            row(C if invalid else A, **{field: 9}),
            invalidUserIds=[str(A)] if invalid else [],
            totalCount=3,
            **pagination,
        )
        remote.queue.extend([first, second])
        if field == "totalUsed":
            result = await service.usage(USERS, WINDOW)
            assert result.status == "partial" and result.obtained == 2
            report = result.report
        else:
            report = await service.limits(USERS)
            assert report.items[B].cycle_limit == MemberLimit("limited", 2)
        assert report.items.keys() == {B} and report.missing_ids == {A, C, D}
        assert report.reported_invalid_ids == ({A} if invalid else set())
        assert report.batches[0].failed_page == 2


async def test_later_batch_can_succeed_after_bad_page(setup: Setup) -> None:
    _, remote = setup
    remote.queue.extend(
        [
            page(row(A, totalUsed=1), totalCount=2, pageSize=1, invalidUserIds=[str(B)]),
            page(row(D, totalUsed=3), pageSize=1, invalidUserIds=[str(C)]),
        ]
    )
    result = await reader(setup, batch=2, size=1).usage(USERS, WINDOW)
    assert result.status == "partial" and result.verified == {D: 3}
    assert result.report.invalid_ids == {C} and result.report.missing_ids == {A, B}
    assert result.report.reported_invalid_ids == {B, C}
    assert [batch.failed_page for batch in result.report.batches] == [1, None]
    assert [payload["pageNum"] for _, payload in remote.calls] == [1, 1]


@pytest.mark.parametrize("bad_limit", [-1, 0, -5, True, "10", 2.0, 1_000_000_000])
async def test_both_limit_sources_distinguish_explicit_null(
    setup: Setup, bad_limit: object
) -> None:
    _, remote = setup
    service = reader(setup, size=2)
    limits = [
        row(
            A,
            userName="",
            cycleLimit=999_999_999,
            operatorId=str(B),
            operator="模拟管理员",
            operatedAt="2026-12-01T00:00:00+08:00",
        ),
        row(B, userName="", cycleLimit=None, operatorId="", operator="", operatedAt=""),
        row(C, cycleLimitDisplay="不限量"),
        row(D, cycleLimit=bad_limit),
    ]
    for with_usage in (True, False):
        rows = [dict(item, totalUsed=0) for item in limits] if with_usage else limits
        remote.queue.extend(
            [
                page(*rows[:2], pageSize=2, totalCount=4),
                page(*rows[2:], pageSize=2, pageNum=2, totalCount=4),
            ]
        )
    result = await service.usage(USERS, WINDOW)
    assert result.status == "complete"
    report = await service.limits(USERS)
    assert report.pages_complete
    for items in (result.report.items, report.items):
        assert items[A].cycle_limit == MemberLimit("limited", 999_999_999)
        assert items[B].cycle_limit == MemberLimit("unlimited")
        assert items[C].cycle_limit == items[D].cycle_limit == MemberLimit("unknown")
    assert report.items[A].operator_id == str(B) and report.items[A].operator == "模拟管理员"
    assert report.items[A].operated_at == "2026-12-01T00:00:00+08:00"
    assert report.items[B].operator == "" and report.items[B].total_used is None
    assert [path for path, _ in remote.calls] == ["members/query"] * 2 + ["members/limit-query"] * 2


async def test_default_batch_boundary_and_empty_last_page(setup: Setup) -> None:
    _, remote = setup
    ids = [UUID(int=i) for i in range(1, 502)]
    remote.queue.extend(
        [
            page(*(row(uid, cycleLimit=1) for uid in ids[:500])),
            page(totalCount=1),
        ]
    )
    report = await reader(setup).limits(ids)
    assert not report.pages_complete and report.missing_ids == {ids[-1]}
    assert len(report.items) == 500 and report.items[A].cycle_limit == MemberLimit("limited", 1)
    assert [payload["userIds"] for _, payload in remote.calls] == [
        list(map(str, ids[:500])),
        [str(ids[-1])],
    ]


async def test_bounded_retries_only_on_transient_reads(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, remote = setup
    service = reader(setup)
    sleeps: list[float] = []

    async def record(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", record)
    remote.queue.extend(
        [
            httpx.ReadTimeout("不应记录"),
            ok(CYCLE),
            httpx.Response(429, headers={"Retry-After": "2"}),
            page(row(A, totalUsed=3)),
            httpx.Response(503),
            httpx.Response(503),
        ]
    )
    assert (await service.cycle()).window is not None
    assert (await service.usage([A], WINDOW)).obtained == 3
    report = await service.limits([A])
    assert not report.pages_complete and report.batches[0].error == "HTTP 503"
    assert sleeps == [1, 2, 1]
    assert remote.calls[2] == remote.calls[3] and remote.calls[4] == remote.calls[5]


@pytest.mark.parametrize("status", [401, 403, 429, 503])
async def test_access_failure_or_retry_budget_stops_later_batches(
    setup: Setup, status: int
) -> None:
    _, remote = setup
    remote.queue.append(httpx.Response(status, headers={"Retry-After": "60"}))
    result = await reader(setup, batch=2).usage(USERS, WINDOW)
    assert len(remote.calls) == 1 and not result.report.pages_complete
    assert result.status == "failed" and result.report.missing_ids == set(USERS)
    assert result.report.batches[0].error == f"HTTP {status}"


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    ("retry", "reason", "request_id"),
    [
        (httpx.ReadTimeout("不应记录"), "上游超时", None),
        (
            httpx.Response(200, json={"code": 1, "requestId": "req-retry"}),
            "业务码异常",
            "req-retry",
        ),
        (ok({}, "req-invalid"), "响应字段无效", "req-invalid"),
    ],
)
async def test_failed_retry_still_stops_later_batches(
    setup: Setup,
    status: int,
    retry: httpx.Response | Exception,
    reason: str,
    request_id: str | None,
) -> None:
    _, remote = setup
    remote.queue.extend([httpx.Response(status, headers={"Retry-After": "0"}), retry])
    result = await reader(setup, batch=2).usage(USERS, WINDOW)
    assert len(remote.calls) == 2 and remote.calls[0] == remote.calls[1]
    assert result.status == "failed" and result.report.missing_ids == set(USERS)
    (batch,) = result.report.batches
    assert batch.stop_batches and batch.error and reason in batch.error
    assert batch.request_ids == (request_id,)


async def test_successful_retry_allows_later_batches(setup: Setup) -> None:
    _, remote = setup
    remote.queue.extend(
        [
            httpx.Response(429, headers={"Retry-After": "0"}),
            page(row(A, totalUsed=1)),
            page(row(B, totalUsed=2)),
        ]
    )
    result = await reader(setup, batch=1).usage([A, B], WINDOW)
    assert result.status == "complete" and result.obtained == 3
    assert [body["userIds"] for _, body in remote.calls] == [[str(A)], [str(A)], [str(B)]]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(400, json={"msg": "不应记录"}),
        httpx.Response(302, headers={"location": "https://mock.invalid/redirect"}),
        httpx.Response(429, headers={"Retry-After": "45"}),
        httpx.Response(200, json={"code": False, "msg": "不应记录"}),
        httpx.Response(200, json={"code": 1, "requestId": "不应记录"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"code": 0, "data": {"items": ["不应记录"]}}),
    ],
)
async def test_no_fallback_or_sensitive_diagnostics(setup: Setup, response: httpx.Response) -> None:
    _, remote = setup
    remote.queue.append(response)
    report = await reader(setup).limits([A])
    assert len(remote.calls) == 1 and remote.calls[0][0] == "members/limit-query"
    assert not report.pages_complete and not report.items
    assert "不应记录" not in repr(report) and remote.token.get_secret_value() not in repr(report)


async def test_invalid_page_excludes_only_explicit_batch_members(setup: Setup) -> None:
    _, remote = setup
    remote.queue.extend(
        [
            page(row(A, totalUsed=5), pageSize=1, totalCount=2),
            page(
                pageNum=2,
                pageSize=1,
                totalCount=-1,
                invalidUserIds=["malformed", None, str(A), str(C), str(A)],
            ),
            page(row(C, totalUsed=1), pageSize=1, totalCount=1),
        ]
    )
    result = await reader(setup, batch=2, size=1).usage(USERS, WINDOW)
    assert result.report.reported_invalid_ids == {A}
    assert not result.report.invalid_ids and result.report.missing_ids == {A, B, D}
    assert result.verified == {C: 1} and result.status == "partial"
    assert result.report.batches[0].failed_page == 2
    assert str(A) not in str(result.report.batches[0].error)
