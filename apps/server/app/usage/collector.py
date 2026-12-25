"""M2-02 的自然日采集、完整性校验和整次提交。

远程明细读取始终发生在数据库事务之外。该模块把读取结果暂存在内存，
只有所有成员、日期和分页都核实成功后才写入覆盖、事件和报表快照。
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, Inexact, localcontext
from functools import lru_cache
from itertools import batched
from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.accounts.auth import Context
from app.accounts.lifecycle import timestamp
from app.core.transactions import finish
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.details import MemberEvent
from app.integrations.codebuddy.usage import SHANGHAI, TimeWindow
from app.usage import service
from app.usage.details import read_details
from app.usage.models import UsageDayCoverage, UsageEvent, UsageQuery, UsageQueryTarget
from app.usage.reader import UsageReader, exact_sum
from app.usage.schemas import QueryScope

QUANTUM = Decimal("0.00000001")
OPTIONAL_FIELDS = {
    "user_name": "userName",
    "record_id": "recordId",
    "request_id": "requestId",
    "event_id": "eventId",
    "event_type": "eventType",
    "message_id": "messageId",
    "trigger_id": "triggerId",
    "consumption_type": "consumptionType",
    "package_id": "packageId",
    "model_name": "modelName",
    "client": "client",
    "client_id": "clientId",
    "app_name": "appName",
    "app_type": "appType",
    "instance_id": "instanceId",
    "oneid_user_id": "oneidUserId",
    "oneid_union_id": "oneidUnionId",
    "oneid_alias_id": "oneidAliasId",
    "oneid_username": "oneidUsername",
    "department_id": "departmentId",
    "department_info": "departmentInfo",
}
DEPARTMENT_FIELDS = ("departmentId", "departmentName", "displayName", "fullPath", "parentId")


class CollectionError(Exception):
    """可向操作者展示的脱敏采集失败。"""


@dataclass(frozen=True)
class PlanTarget:
    member_id: int
    user_id: UUID
    name: str
    department_id: int | None
    department_name: str | None


@dataclass(frozen=True)
class RemoteSegment:
    user_ids: tuple[UUID, ...]
    window: TimeWindow
    # 这些日期均请求完整自然日，因而需要逐人核实空结果。
    full_dates: tuple[date, ...]
    # 只有确认日才写入永久覆盖，未确认日仍只进入本次报表。
    persist_dates: tuple[date, ...]


@dataclass
class QueryPlan:
    query_id: int
    enterprise_id: str
    actual_window: TimeWindow
    targets: tuple[PlanTarget, ...]
    segments: tuple[RemoteSegment, ...]


type DayKey = tuple[int, str]
type EventRow = tuple[str | None, ...]


@dataclass
class CoverageDraft:
    total: str
    evidence: str
    rows: list[EventRow]


@dataclass
class CollectionResult:
    plan: QueryPlan
    drafts: dict[DayKey, CoverageDraft] = field(default_factory=dict)
    # 含实时部分和历史缺口，只统计本次窗口内的金额。
    amounts: dict[DayKey, Decimal] = field(default_factory=dict)
    remote_started_at: datetime | None = None
    remote_finished_at: datetime | None = None
    remote_ranges: list[SampleRange] = field(default_factory=list)
    coverage_ranges: dict[DayKey, SampleRange] = field(default_factory=dict)


@dataclass
class SampleRange:
    start: datetime
    end: datetime
    keys: set[DayKey]


def _day_window(day: date) -> TimeWindow:
    start = datetime.combine(day, time.min, SHANGHAI).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, SHANGHAI).astimezone(UTC)
    return TimeWindow(start, end)


def _bounds(window: TimeWindow) -> tuple[date, date]:
    start = window.start.astimezone(SHANGHAI).date()
    end = (window.end_exclusive - timedelta(microseconds=1)).astimezone(SHANGHAI).date()
    return start, end


def _confirmed(day: date, created_at: datetime, confirmation: str | None) -> bool:
    if not confirmation:
        return False
    try:
        hour, minute = (int(part) for part in confirmation.split(":"))
        point = datetime.combine(day + timedelta(days=1), time(hour, minute), SHANGHAI)
    except TypeError, ValueError, OverflowError:
        return False
    return point <= created_at.astimezone(SHANGHAI)


def _full_day(window: TimeWindow, day: date) -> bool:
    full = _day_window(day)
    return window.start <= full.start and window.end_exclusive >= full.end_exclusive


def _coverages(db: Session, query: UsageQuery, window: TimeWindow) -> list[UsageDayCoverage]:
    first, last = _bounds(window)
    members = select(UsageQueryTarget.member_id).where(
        UsageQueryTarget.enterprise_id == query.enterprise_id,
        UsageQueryTarget.query_id == query.id,
    )
    return list(
        db.scalars(
            select(UsageDayCoverage).where(
                UsageDayCoverage.enterprise_id == query.enterprise_id,
                UsageDayCoverage.member_id.in_(members),
                UsageDayCoverage.usage_date.between(first.isoformat(), last.isoformat()),
            )
        )
    )


def _targets(db: Session, query: UsageQuery) -> tuple[PlanTarget, ...]:
    rows = db.scalars(
        select(UsageQueryTarget)
        .where(
            UsageQueryTarget.enterprise_id == query.enterprise_id,
            UsageQueryTarget.query_id == query.id,
        )
        .order_by(UsageQueryTarget.member_id)
    )
    return tuple(
        PlanTarget(t.member_id, UUID(t.user_id), t.name, t.department_id, t.department_name)
        for t in rows
    )


def _window(query: UsageQuery) -> TimeWindow:
    return TimeWindow(
        datetime.fromisoformat(query.start_at), datetime.fromisoformat(query.actual_end)
    )


def schedule(ctx: Context, scope: QueryScope, *, enabled: bool) -> QueryScope:
    """与冻结名单同一事务。仅有缺口的 E1 查询需要后台执行。"""
    if scope.total and not enabled:
        return scope
    query = service.authorized_query(ctx, scope.id)
    actual = _window(query)
    first, last = _bounds(actual)
    existing = _coverages(ctx.db, query, actual)
    if len(existing) == scope.total * ((last - first).days + 1):
        plan = QueryPlan(query.id, query.enterprise_id, actual, _targets(ctx.db, query), ())
        _complete(ctx.db, query, CollectionResult(plan), existing)
    else:
        query.status = "queued"
        query.session_digest = ctx.session.digest
    return service.reopen(ctx, scope.id, service.Paging())


def _owned(ctx: Context, query_id: int, status: str) -> UsageQuery:
    query = service.authorized_query(ctx, query_id)
    if (
        query.status != status
        or query.actor_id != ctx.actor.id
        or query.session_digest != ctx.session.digest
    ):
        raise CollectionError("查询状态已变化")
    return query


def claim(ctx: Context, query_id: int) -> QueryPlan:
    """单实例在写锁内领取，按当前已提交覆盖重新规划。"""
    query = _owned(ctx, query_id, "queued")
    query.status = "running"
    targets = _targets(ctx.db, query)
    actual = _window(query)
    created_at = datetime.fromisoformat(query.created_at)
    first, last = _bounds(actual)
    existing = {(row.member_id, row.usage_date) for row in _coverages(ctx.db, query, actual)}
    segments: list[RemoteSegment] = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        key = day.isoformat()
        user_ids = tuple(t.user_id for t in targets if (t.member_id, key) not in existing)
        if not user_ids:
            continue
        full = _day_window(day)
        if full.start < ctx.now - timedelta(days=90):
            raise CollectionError("明细起点超出滚动 90 天")
        confirmed = _confirmed(day, created_at, query.confirmation_time)
        full_fetch = confirmed or _full_day(actual, day)
        window = (
            full
            if full_fetch
            else TimeWindow(
                max(actual.start, full.start),
                min(actual.end_exclusive, full.end_exclusive),
            )
        )
        full_dates = (day,) if full_fetch else ()
        persist_dates = (day,) if confirmed else ()
        if (
            segments
            and segments[-1].user_ids == user_ids
            and segments[-1].window.end_exclusive == window.start
            and segments[-1].full_dates
            and full_dates
        ):
            prior = segments.pop()
            segments.append(
                RemoteSegment(
                    user_ids,
                    TimeWindow(prior.window.start, window.end_exclusive),
                    prior.full_dates + full_dates,
                    prior.persist_dates + persist_dates,
                )
            )
        else:
            segments.append(RemoteSegment(user_ids, window, full_dates, persist_dates))
    return QueryPlan(query.id, query.enterprise_id, actual, targets, tuple(segments))


def _quantize(value: Decimal) -> Decimal:
    if not value.is_finite() or value < 0:
        raise CollectionError("用量数值无效")
    with localcontext() as context:
        context.prec = max(context.prec, value.adjusted() + 1 - QUANTUM.adjusted())
        context.traps[Inexact] = True
        try:
            return value.quantize(QUANTUM)
        except Inexact:
            raise CollectionError("用量精度异常") from None


def _event_date(event: MemberEvent) -> date:
    return event.usage_time.utc.astimezone(SHANGHAI).date()


async def _zero_evidence(
    client: CodeBuddyClient,
    user_ids: list[UUID],
    window: TimeWindow,
    clock: Callable[[], datetime],
) -> None:
    if not user_ids:
        return
    # 只有完整自然日的明确汇总零值能证明明细空结果为零。
    checked = _checked_clock(window.start, clock)
    reader = UsageReader(client, end_inclusive=True, batch_size=200, page_size=500, clock=clock)
    try:
        result = await reader.usage(user_ids, window, before_request=checked)
    except (CodeBuddyError, ValueError) as exc:
        raise CollectionError("无法核实零用量") from exc
    verified = result.verified
    if result.status != "complete" or any(verified.get(uid) != 0 for uid in user_ids):
        raise CollectionError("无法核实零用量")


# 字段顺序与 _event_row 对应。入库时只补企业和覆盖主键，避免在写锁内逐行转换 JSON。
_EVENT_FIELDS = (
    "enterprise_id",
    "coverage_id",
    "user_id",
    "usage_time_raw",
    "usage_time",
    "credit_consumed",
    "principal_type",
    *OPTIONAL_FIELDS,
    "missing_fields",
)
_INSERT_EVENT = (
    f"INSERT INTO usage_events ({', '.join(_EVENT_FIELDS)}) "
    f"VALUES ({', '.join('?' for _ in _EVENT_FIELDS)})"
)


@lru_cache(maxsize=128)
def _missing_fields(fields: frozenset[str]) -> str:
    # 只缓存字段名组合，不保留事件内容。
    return json.dumps([key for name, key in OPTIONAL_FIELDS.items() if name not in fields])


def _event_row(event: MemberEvent, amount: Decimal) -> EventRow:
    department_info = None
    if event.department_info is not None:
        department_info = json.dumps(
            {
                key: event.department_info[key]
                for key in DEPARTMENT_FIELDS
                if key in event.department_info
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    return (
        str(event.user_id),
        event.usage_time.raw,
        timestamp(event.usage_time.utc),
        format(amount, "f"),
        event.principal_type,
        *(
            department_info if name == "department_info" else getattr(event, name)
            for name in OPTIONAL_FIELDS
        ),
        _missing_fields(frozenset(event.model_fields_set)),
    )


def _prepare(
    result: CollectionResult, segment: RemoteSegment, events: list[MemberEvent], profile: str
) -> dict[date, list[UUID]]:
    """逐人、逐日准备本次读数和历史事件，返回仍需核实的整日零值。"""
    members = {t.user_id: t.member_id for t in result.plan.targets}
    grouped: dict[tuple[date, UUID], list[MemberEvent]] = defaultdict(list)
    for event in events:
        grouped[_event_date(event), event.user_id].append(event)
    events.clear()
    missing: dict[date, list[UUID]] = defaultdict(list)
    window = result.plan.actual_window
    for day in segment.full_dates or (_bounds(segment.window)[0],):
        persist = day in segment.persist_dates
        for uid in segment.user_ids:
            items = grouped.pop((day, uid), [])
            if not items:
                if not segment.full_dates:
                    raise CollectionError("无法核实实时用量")
                missing[day].append(uid)
            key = members[uid], day.isoformat()
            amounts = [_quantize(item.credit_consumed) for item in items]
            result.amounts[key] = exact_sum(
                [
                    amount
                    for item, amount in zip(items, amounts, strict=True)
                    if window.start <= item.usage_time.utc < window.end_exclusive
                ]
            )
            if persist:
                evidence = json.dumps(
                    {"type": "detail" if items else "zero_summary", "profile": profile}
                )
                result.drafts[key] = CoverageDraft(
                    format(exact_sum(amounts), ".8f"),
                    evidence,
                    [_event_row(item, amount) for item, amount in zip(items, amounts, strict=True)],
                )
    if grouped:
        raise CollectionError("明细包含范围外成员或日期")
    return missing


def _checked_clock(start: datetime, clock: Callable[[], datetime]) -> Callable[[], datetime]:
    midnight = _day_window(start.astimezone(SHANGHAI).date()).start

    def check() -> datetime:
        now = clock()
        if midnight < now - timedelta(days=90):
            raise CollectionError("明细起点超出滚动 90 天")
        return now

    return check


async def collect_plan(
    plan: QueryPlan,
    client: CodeBuddyClient,
    *,
    clock: Callable[[], datetime],
) -> CollectionResult:
    result = CollectionResult(plan)
    for segment in plan.segments:
        segment_started_at = clock()
        if result.remote_started_at is None:
            result.remote_started_at = segment_started_at
        try:
            details = await read_details(
                client,
                segment.user_ids,
                segment.window,
                clock=clock,
            )
        except CodeBuddyError as exc:
            raise CollectionError(str(exc)) from exc
        except ValueError as exc:
            raise CollectionError("明细读取失败") from exc
        member_ids = {target.user_id: target.member_id for target in plan.targets}
        segment_range = SampleRange(
            segment_started_at,
            clock(),
            {
                (member_ids[uid], day.isoformat())
                for day in (segment.full_dates or (_bounds(segment.window)[0],))
                for uid in segment.user_ids
            },
        )
        result.remote_ranges.append(segment_range)
        result.remote_finished_at = segment_range.end
        missing = await finish(
            asyncio.create_task(
                asyncio.to_thread(_prepare, result, segment, details.events, client.profile.version)
            )
        )
        for key in result.drafts:
            if key in segment_range.keys:
                result.coverage_ranges[key] = segment_range
        for day, users in missing.items():
            window = _day_window(day)
            await _zero_evidence(client, users, window, clock)
            segment_range.end = clock()
            result.remote_finished_at = segment_range.end
    return result


def _insert_history(
    db: Session, result: CollectionResult, keys: set[DayKey]
) -> None:
    enterprise = result.plan.enterprise_id
    rows = []
    for key, draft in result.drafts.items():
        if key not in keys:
            continue
        sample = result.coverage_ranges[key]
        start = timestamp(sample.start)
        end = timestamp(sample.end)
        rows.append(
            dict(
                enterprise_id=enterprise,
                member_id=key[0],
                usage_date=key[1],
                event_count=len(draft.rows),
                total_consumed=draft.total,
                collected_at=end,
                collected_start=start,
                collected_end=end,
                evidence=draft.evidence,
            )
        )
    if not rows:
        return
    # RETURNING 的行序没有保证，按成员和日期分配覆盖主键。
    inserted = db.execute(
        insert(UsageDayCoverage).returning(
            UsageDayCoverage.member_id, UsageDayCoverage.usage_date, UsageDayCoverage.id
        ),
        rows,
    )
    events = (
        (enterprise, coverage_id, *row)
        for member_id, day, coverage_id in inserted
        for row in result.drafts[member_id, day].rows
    )
    connection = db.connection()
    for batch in batched(events, 1000, strict=False):
        connection.exec_driver_sql(_INSERT_EVENT, list(batch))


def _local_amounts(
    db: Session, plan: QueryPlan, existing: list[UsageDayCoverage]
) -> dict[int, list[Decimal]]:
    amounts: dict[int, list[Decimal]] = {t.member_id: [] for t in plan.targets}
    partial: dict[int, int] = {}
    first, last = _bounds(plan.actual_window)
    partial_days = {
        day.isoformat() for day in (first, last) if not _full_day(plan.actual_window, day)
    }
    for coverage in existing:
        if coverage.usage_date in partial_days:
            partial[coverage.id] = coverage.member_id
        else:
            amounts[coverage.member_id].append(Decimal(coverage.total_consumed))
    if partial:
        rows = db.execute(
            select(UsageEvent.coverage_id, UsageEvent.credit_consumed).where(
                UsageEvent.enterprise_id == plan.enterprise_id,
                UsageEvent.coverage_id.in_(list(partial)),
                UsageEvent.usage_time >= timestamp(plan.actual_window.start),
                UsageEvent.usage_time < timestamp(plan.actual_window.end_exclusive),
            )
        )
        for coverage_id, credit in rows:
            amounts[partial[coverage_id]].append(Decimal(credit))
    return amounts


def _report(plan: QueryPlan, amounts: dict[int, list[Decimal]]) -> dict[str, object]:
    totals = {member_id: exact_sum(values) for member_id, values in amounts.items()}
    members = [
        {
            "memberId": target.member_id,
            "userId": str(target.user_id),
            "name": target.name,
            "departmentId": target.department_id,
            "departmentName": target.department_name,
            "totalUsed": format(totals[target.member_id], ".8f"),
        }
        for target in plan.targets
    ]
    total = exact_sum(list(totals.values()))
    return {"totalUsed": format(total, ".8f"), "memberCount": len(members), "members": members}


def _complete(
    db: Session, query: UsageQuery, result: CollectionResult, existing: list[UsageDayCoverage]
) -> None:
    plan = result.plan
    # 规划之后提交的覆盖也优先于本次暂存，避免重复写入或重复计量。
    used = result.amounts.keys() - {(c.member_id, c.usage_date) for c in existing}
    first, last = _bounds(plan.actual_window)
    if len(existing) + len(used) != len(plan.targets) * ((last - first).days + 1):
        raise CollectionError("无法核实全部成员用量")
    amounts = _local_amounts(db, plan, existing)
    samples = []
    for coverage in existing:
        samples.extend(
            (
                coverage.collected_start or coverage.collected_at,
                coverage.collected_end or coverage.collected_at,
            )
        )
    if used:
        for sample in result.remote_ranges:
            if sample.keys & used:
                samples.extend((timestamp(sample.start), timestamp(sample.end)))
        for key in used:
            amounts[key[0]].append(result.amounts[key])
        _insert_history(db, result, used)
    query.report = _report(plan, amounts)
    query.collected_start = min(samples, default=None)
    query.collected_end = max(samples, default=None)
    query.session_digest = None
    query.status = "complete"


def commit(ctx: Context, result: CollectionResult) -> None:
    plan = result.plan
    query = _owned(ctx, plan.query_id, "running")
    existing = _coverages(ctx.db, query, plan.actual_window)
    _complete(ctx.db, query, result, existing)
