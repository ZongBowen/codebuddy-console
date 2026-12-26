"""P2 用量查询。创建时冻结范围，重新打开时检查全部目标后才允许分页。"""

from collections import defaultdict
from typing import cast

from sqlalchemy import func, select

from app.accounts.auth import Context, Denied
from app.accounts.lifecycle import timestamp
from app.accounts.schemas import Paging
from app.departments.history import current_members
from app.departments.models import Assignment, Department
from app.directory.models import Member, MemberDeparture
from app.integrations.codebuddy.usage import SHANGHAI
from app.usage.cycles import recorded_window
from app.usage.models import UsageQuery, UsageQueryTarget
from app.usage.schemas import CustomQuery, CycleQuery, QueryScope, QueryStatus, Target, UsageReport
from app.usage.windows import actual_window, custom_window


def not_found() -> Denied:
    return Denied(404, "NOT_FOUND", "查询或所选范围不存在")


def _targets(ctx: Context, query: UsageQuery) -> list[UsageQueryTarget]:
    enterprise = query.enterprise_id
    scope = ctx.readable_department_id
    if scope is not None and (query.unassigned or query.department_id not in (None, scope)):
        raise not_found()
    if query.unassigned and query.department_id is not None:
        raise Denied(422, "INVALID_INPUT", "研发处与待分配不能同时筛选")
    if query.department_id is not None and not ctx.db.scalar(
        select(Department.id).where(
            Department.enterprise_id == enterprise,
            Department.id == query.department_id,
            Department.archived_at.is_(None),
        )
    ):
        raise not_found()
    stmt = current_members(enterprise)
    if scope is not None:
        stmt = stmt.where(Assignment.department_id == scope, Member.present)
    elif query.unassigned:
        stmt = stmt.where(Assignment.department_id.is_(None))
    elif query.department_id is not None:
        stmt = stmt.where(Assignment.department_id == query.department_id)
    requested = query.requested_member_ids
    if requested is not None:
        stmt = stmt.where(Member.id.in_(requested))
    rows = ctx.db.execute(stmt.order_by(Member.id)).all()
    if requested is not None and len(rows) != len(set(requested)):
        raise not_found()

    # 只检查已授权人员的在册经历。未知加入日期可能早于本地首次同步。
    earlier: dict[int, list[str | None]] = defaultdict(list)
    departures = select(MemberDeparture).where(
        MemberDeparture.enterprise_id == enterprise,
        MemberDeparture.member_id.in_([member.id for member, _, _ in rows]),
        MemberDeparture.departed_at.is_(None) | (MemberDeparture.departed_at > query.start_at),
        MemberDeparture.joined_at.is_(None) | (MemberDeparture.joined_at < query.actual_end),
    )
    for departure in ctx.db.scalars(departures):
        earlier[departure.member_id].append(departure.joined_at)

    results = []
    for member, assignment, department in rows:
        joins = earlier[member.id]
        if member.present and (member.joined_at is None or member.joined_at < query.actual_end):
            joins.append(member.joined_at)
        if not joins:
            continue
        results.append(
            UsageQueryTarget(
                enterprise_id=enterprise,
                member_id=member.id,
                member_version=member.version,
                user_id=member.user_id,
                name=member.user_name,
                present=member.present,
                unknown_joined_at=None in joins,
                department_id=assignment.department_id,
                department_name=department.name if department else None,
                department_version=department.version if department else None,
            )
        )
    return results


def create(
    ctx: Context, body: CycleQuery | CustomQuery, confirmation_time: str | None
) -> QueryScope:
    requested = (
        recorded_window(ctx, body.cycleId)
        if isinstance(body, CycleQuery)
        else custom_window(body.startAt, body.endExclusive)
    )
    window = actual_window(requested, ctx.now, SHANGHAI)
    query = UsageQuery(
        enterprise_id=ctx.actor.enterprise_id,
        actor_id=ctx.actor.id,
        scope_department_id=ctx.readable_department_id,
        department_id=body.departmentId,
        unassigned=body.unassigned,
        requested_member_ids=body.memberIds if "memberIds" in body.model_fields_set else None,
        cycle_id=body.cycleId if isinstance(body, CycleQuery) else None,
        start_at=timestamp(requested.start),
        end_exclusive=timestamp(requested.end_exclusive),
        actual_end=timestamp(window.end_exclusive),
        created_at=timestamp(ctx.now),
        time_zone=SHANGHAI.key,
        confirmation_time=confirmation_time,
    )
    targets = _targets(ctx, query)
    # 校验整份范围后再写入，避免无效研发处先触发数据库外键异常。
    ctx.db.add(query)
    ctx.db.flush()
    for target in targets:
        target.query_id = query.id
    ctx.db.add_all(targets)
    return reopen(ctx, query.id, Paging())


def authorized_query(ctx: Context, query_id: int) -> UsageQuery:
    enterprise = ctx.actor.enterprise_id
    scope = ctx.readable_department_id
    query = ctx.db.scalar(
        select(UsageQuery).where(UsageQuery.enterprise_id == enterprise, UsageQuery.id == query_id)
    )
    if query is None or (scope is not None and query.scope_department_id != scope):
        raise not_found()
    targets = select(UsageQueryTarget).where(
        UsageQueryTarget.enterprise_id == enterprise, UsageQueryTarget.query_id == query_id
    )
    if scope is not None:
        visible = (
            select(Assignment.member_id)
            .join(Member)
            .where(
                Assignment.enterprise_id == enterprise,
                Assignment.valid_to.is_(None),
                Assignment.department_id == scope,
                Member.present,
            )
        )
        # 时间筛选可能已排除显式选择的成员，重开时仍须复核原始范围。
        if query.requested_member_ids:
            requested = set(query.requested_member_ids)
            allowed = visible.where(Assignment.member_id.in_(requested))
            if set(ctx.db.scalars(allowed)) != requested:
                raise not_found()
        outside = targets.where(
            UsageQueryTarget.department_id.is_distinct_from(scope)
            | UsageQueryTarget.member_id.not_in(visible)
        )
        if ctx.db.scalar(outside.limit(1)):
            raise not_found()
    return query


def reopen(ctx: Context, query_id: int, page: Paging) -> QueryScope:
    query = authorized_query(ctx, query_id)
    targets = select(UsageQueryTarget).where(
        UsageQueryTarget.enterprise_id == query.enterprise_id, UsageQueryTarget.query_id == query_id
    )
    total = ctx.db.scalar(select(func.count()).select_from(targets.subquery()))
    if page.sort == "name":
        targets = targets.order_by(UsageQueryTarget.name)
    rows = ctx.db.scalars(
        targets.order_by(UsageQueryTarget.member_id)
        .offset((page.page - 1) * page.pageSize)
        .limit(page.pageSize)
    )
    return QueryScope(
        id=query.id,
        cycleId=query.cycle_id,
        startAt=query.start_at,
        endExclusive=query.end_exclusive,
        actualEndExclusive=query.actual_end,
        createdAt=query.created_at,
        timeZone=query.time_zone,
        confirmationTime=query.confirmation_time,
        total=total or 0,
        status=cast(QueryStatus, query.status),
        failureReason=query.failure_reason,
        collectedStart=query.collected_start,
        collectedEnd=query.collected_end,
        report=UsageReport.model_validate(query.report) if query.report is not None else None,
        targets=[
            Target(
                memberId=t.member_id,
                userId=t.user_id,
                name=t.name,
                present=t.present,
                unknownJoinedAt=t.unknown_joined_at,
                departmentId=t.department_id,
                departmentName=t.department_name,
            )
            for t in rows
        ],
    )


def refresh(ctx: Context, query_id: int, confirmation_time: str | None) -> QueryScope:
    original = authorized_query(ctx, query_id)
    # 超管重查管理员的 ID 时也不能把原来的单处查询扩大到全企业。
    selection: dict[str, object] = dict(
        departmentId=original.department_id or original.scope_department_id,
        unassigned=original.unassigned,
    )
    if original.requested_member_ids is not None:
        selection["memberIds"] = original.requested_member_ids
    if original.cycle_id is not None:
        body = CycleQuery.model_validate(selection | {"cycleId": original.cycle_id})
    else:
        body = CustomQuery.model_validate(
            selection | {"startAt": original.start_at, "endExclusive": original.end_exclusive}
        )
    return create(ctx, body, confirmation_time)
