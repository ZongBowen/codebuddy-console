"""P2 看板与下钻。仅从完整报表计算统计值，限额按访问时的身份另读。"""

from collections import defaultdict
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext

from sqlalchemy import select

from app.accounts.auth import Context, Denied
from app.accounts.lifecycle import timestamp
from app.directory.models import Member
from app.integrations.codebuddy.usage import MemberLimit
from app.usage.models import UsageQuery, UsageQueryTarget
from app.usage.reader import exact_sum
from app.usage.schemas import (
    DepartmentUsage,
    MemberDetail,
    MemberUsage,
    RankedMember,
    RankingQuery,
    UsageRanking,
    UsageReport,
    UsageSummary,
)
from app.usage.service import authorized_query, not_found


def _report(ctx: Context, query_id: int) -> tuple[UsageQuery, UsageReport]:
    query = authorized_query(ctx, query_id)
    if query.status != "complete" or query.report is None:
        raise not_found()
    return query, UsageReport.model_validate(query.report)


def _ratio(amount: Decimal, count: int, factor: int = 1) -> str:
    # 合计可能超过默认 28 位精度。保留整数及足够的小数位，最后统一舍入。
    with localcontext() as context:
        context.prec = max(context.prec, len(amount.as_tuple().digits) + count.bit_length() + 4)
        context.rounding = ROUND_HALF_UP
        return format(amount * factor / count, ".2f")


def _summary(members: list[MemberUsage]) -> UsageSummary:
    amounts = [Decimal(row.totalUsed) for row in members]
    total = exact_sum(amounts)
    count = len(members)
    return UsageSummary(
        totalUsed=format(total, ".8f"),
        memberCount=count,
        activeCount=sum(value > 0 for value in amounts),
        averageUsed=_ratio(total, count) if count else None,
    )


def departments(ctx: Context, query_id: int) -> list[DepartmentUsage]:
    if ctx.readable_department_id is not None:
        raise Denied(403, "FORBIDDEN", "仅超级管理员可以比较研发处")
    _, report = _report(ctx, query_id)
    groups: dict[int | None, list[MemberUsage]] = defaultdict(list)
    for row in report.members:
        groups[row.departmentId].append(row)
    result = [
        DepartmentUsage(
            departmentId=key,
            departmentName=rows[0].departmentName,
            **_summary(rows).model_dump(),
        )
        for key, rows in groups.items()
    ]
    # 同额时按 ID 排序，待分配排在同额研发处之后。
    return sorted(
        result,
        key=lambda g: (Decimal(g.totalUsed).copy_negate(), g.departmentId is None, g.departmentId),
    )


def ranking(ctx: Context, query_id: int, filters: RankingQuery) -> UsageRanking:
    query, report = _report(ctx, query_id)
    members = report.members
    if filters.unassigned or filters.departmentId is not None:
        if filters.unassigned and filters.departmentId is not None:
            raise Denied(422, "INVALID_INPUT", "研发处与待分配不能同时筛选")
        members = [m for m in members if m.departmentId == filters.departmentId]
        if not members:
            raise not_found()
    members.sort(key=lambda m: (Decimal(m.totalUsed).copy_negate(), m.memberId))
    start = (filters.page - 1) * filters.pageSize
    page = members[start : start + filters.pageSize]
    # 补充查询时的在册状态，不能用当前目录覆盖旧名单。
    targets = ctx.db.scalars(
        select(UsageQueryTarget).where(
            UsageQueryTarget.enterprise_id == query.enterprise_id,
            UsageQueryTarget.query_id == query.id,
            UsageQueryTarget.member_id.in_([m.memberId for m in page]),
        )
    )
    by_id = {t.member_id: t for t in targets}
    return UsageRanking(
        summary=_summary(members),
        members=[
            RankedMember(
                **m.model_dump(),
                present=by_id[m.memberId].present,
                unknownJoinedAt=by_id[m.memberId].unknown_joined_at,
            )
            for m in page
        ],
    )


def member(ctx: Context, query_id: int, member_id: int) -> tuple[MemberUsage, bool, int | None]:
    query, report = _report(ctx, query_id)
    row = next((m for m in report.members if m.memberId == member_id), None)
    if row is None:
        raise not_found()
    present = ctx.db.scalar(
        select(Member.present).where(
            Member.enterprise_id == query.enterprise_id,
            Member.id == row.memberId,
            Member.user_id == row.userId,
        )
    )
    if present is None:
        raise not_found()
    return row, present, query.cycle_id


def detail(
    ctx: Context,
    query_id: int,
    member_id: int,
    limit: MemberLimit,
    observed_at: datetime | None,
    current_cycle_id: int | None,
) -> MemberDetail:
    row, present, cycle_id = member(ctx, query_id, member_id)
    if not present:
        return MemberDetail(member=row, limitKind="departed")
    result = MemberDetail(
        member=row,
        limitKind=limit.kind,
        currentLimit=limit.value,
        observedAt=timestamp(observed_at) if observed_at else None,
    )
    if cycle_id is not None and cycle_id == current_cycle_id and limit.value:
        amount = Decimal(row.totalUsed)
        result.utilizationPercent = _ratio(amount, limit.value, 100)
        result.remaining = format(exact_sum([Decimal(limit.value), amount.copy_negate()]), ".8f")
    return result
