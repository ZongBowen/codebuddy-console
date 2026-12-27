"""本企业调额记录（P6）和与历史隔离的当前限额（P2）。"""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select

from app.accounts.auth import Access, Context, Denied
from app.accounts.lifecycle import timestamp
from app.accounts.models import Account
from app.accounts.schemas import ListMeta, ListReply
from app.departments.history import current_members
from app.departments.models import Assignment
from app.directory.models import Member
from app.quotas import previews, state
from app.quotas.models import (
    QuotaAudit,
    QuotaBatch,
    QuotaBatchTarget,
    QuotaOperation,
    QuotaOperationItem,
    QuotaPreview,
)
from app.quotas.schemas import (
    AuditEntry,
    BatchInfo,
    CurrentQuota,
    QuotaDetail,
    QuotaJob,
    QuotaResult,
    QuotaSearch,
)
from app.usage.models import QuotaCycle
from app.usage.reader import UsageReader


def _job(op: QuotaOperation, preview: QuotaPreview, name: str) -> QuotaJob:
    return QuotaJob.model_validate(
        dict(
            operationId=op.id,
            status=op.status,
            confirmedAt=op.confirmed_at,
            queueDeadline=op.queue_deadline,
            actorId=op.actor_id,
            actorName=name,
            previewId=preview.id,
            reason=preview.reason,
            startedAt=op.started_at,
            limitType=preview.limit_type,
            newLimit=preview.new_limit,
        )
    )


def _entry(row: QuotaAudit) -> AuditEntry:
    return AuditEntry.model_validate(
        dict(
            id=row.id,
            actorId=row.actor_id,
            actorRole=row.actor_role,
            action=row.action,
            previewId=row.preview_id,
            operationId=row.operation_id,
            requestId=row.request_id,
            recordedAt=row.recorded_at,
            cycleRequestId=row.cycle_request_id,
            cycleObservedAt=row.cycle_observed_at,
            evidence=row.evidence,
        )
    )


def _logs(enterprise: str, query: QuotaSearch):
    stmt = select(QuotaAudit).where(QuotaAudit.enterprise_id == enterprise)
    # 预览审计早于任务创建，operation_id 必为空。按任务的预览引用统一关联。
    if query.operationId or query.memberId:
        previews = select(QuotaOperation.preview_id).where(
            QuotaOperation.enterprise_id == enterprise
        )
        if query.operationId:
            previews = previews.where(QuotaOperation.id == query.operationId)
        if query.memberId:
            previews = previews.join(QuotaOperationItem).where(
                QuotaOperationItem.member_id == query.memberId
            )
        stmt = stmt.where(QuotaAudit.preview_id.in_(previews))
    if query.requestId:
        upstream = func.json_each(QuotaAudit.evidence, "$.upstreamIds").table_valued("value")
        stmt = stmt.where(
            (QuotaAudit.request_id == query.requestId)
            | (QuotaAudit.cycle_request_id == query.requestId)
            | select(upstream.c.value).where(upstream.c.value == query.requestId).exists()
        )
    return stmt


def _meta(ctx: Context, stmt) -> ListMeta:
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    return ListMeta(total=total or 0, sampledAt=ctx.sampled_at)


def _page(stmt, query: QuotaSearch, column):
    return (
        stmt.order_by(column.desc() if query.sort == "newest" else column)
        .limit(query.pageSize)
        .offset((query.page - 1) * query.pageSize)
    )


def audit_logs(ctx: Context, query: QuotaSearch) -> ListReply[AuditEntry]:
    stmt = _logs(ctx.actor.enterprise_id, query)
    return ListReply(
        data=[_entry(row) for row in ctx.db.scalars(_page(stmt, query, QuotaAudit.id))],
        meta=_meta(ctx, stmt),
    )


def _jobs(enterprise: str):
    return (
        select(QuotaOperation, QuotaPreview, Member.user_name)
        .join_from(QuotaOperation, QuotaPreview)
        .join_from(QuotaPreview, Account)
        .join_from(Account, Member)
        .where(QuotaOperation.enterprise_id == enterprise)
    )


def jobs(ctx: Context, query: QuotaSearch) -> ListReply[QuotaJob]:
    enterprise = ctx.actor.enterprise_id
    stmt = _jobs(enterprise)
    if query.memberId:
        if not ctx.db.scalar(
            select(Member.id).where(
                Member.enterprise_id == enterprise,
                Member.id == query.memberId,
            )
        ):
            raise Denied(404, "NOT_FOUND", "成员不存在")
        stmt = stmt.join_from(QuotaOperation, QuotaOperationItem).where(
            QuotaOperationItem.member_id == query.memberId
        )
    if query.operationId:
        stmt = stmt.where(QuotaOperation.id == query.operationId)
    if query.requestId:
        stmt = stmt.where(
            QuotaOperation.preview_id.in_(
                _logs(enterprise, QuotaSearch(requestId=query.requestId)).with_only_columns(
                    QuotaAudit.preview_id
                )
            )
        )
    return ListReply(
        data=[_job(*row) for row in ctx.db.execute(_page(stmt, query, QuotaOperation.id))],
        meta=_meta(ctx, stmt),
    )


def batches(ctx: Context, oid: int) -> list[BatchInfo]:
    enterprise = ctx.actor.enterprise_id
    state.operation(ctx.db, enterprise, oid)
    targets: dict[int, list[int]] = defaultdict(list)
    for target in ctx.db.scalars(
        select(QuotaBatchTarget)
        .where(QuotaBatchTarget.enterprise_id == enterprise, QuotaBatchTarget.operation_id == oid)
        .order_by(QuotaBatchTarget.member_id)
    ):
        targets[target.batch_id].append(target.member_id)
    return [
        BatchInfo(
            id=b.id,
            memberIds=targets[b.id],
            intentAt=b.intent_at,
            finishedAt=b.finished_at,
            upstreamId=b.upstream_id,
            affectedCount=b.affected_count,
            error=b.error,
            nextCheckAt=b.next_check_at,
            attempts=b.attempts,
        )
        for b in ctx.db.scalars(
            select(QuotaBatch)
            .where(
                QuotaBatch.enterprise_id == enterprise,
                QuotaBatch.operation_id == oid,
            )
            .order_by(QuotaBatch.id)
        )
    ]


def detail(ctx: Context, oid: int) -> QuotaDetail:
    enterprise = ctx.actor.enterprise_id
    row = ctx.db.execute(_jobs(enterprise).where(QuotaOperation.id == oid)).one_or_none()
    if row is None:
        raise Denied(404, "NOT_FOUND", "调额任务不存在")
    op, preview, name = row
    cycle = ctx.db.get_one(QuotaCycle, preview.cycle_id)
    executed = {i.member_id: i for i in ctx.db.scalars(state.items(op))}
    results = []
    for item in previews.items(ctx, preview):
        actual = executed.get(item.member_id)
        results.append(
            QuotaResult.model_validate(
                dict(
                    memberId=item.member_id,
                    userId=item.user_id,
                    name=item.name,
                    oldLimitType=item.old_type,
                    oldLimit=item.old_limit,
                    status=actual.status if actual else item.status,
                    note=actual.note if actual else None,
                    releasedAt=actual.released_at if actual else None,
                )
            )
        )
    audit = ctx.db.scalars(
        select(QuotaAudit)
        .where(QuotaAudit.enterprise_id == enterprise, QuotaAudit.preview_id == preview.id)
        .order_by(QuotaAudit.id)
    )
    return QuotaDetail.model_validate(
        dict(
            **_job(op, preview, name).model_dump(),
            cycleType=cycle.cycle_type,
            startAt=cycle.start_at,
            endExclusive=cycle.end_exclusive,
            items=results,
            batches=batches(ctx, oid),
            audit=[_entry(a) for a in audit],
        )
    )


async def current(access: Access, member_id: int) -> CurrentQuota:
    def visible(ctx: Context) -> CurrentQuota:
        scope = ctx.readable_department_id
        stmt = current_members(ctx.actor.enterprise_id).where(Member.id == member_id)
        if scope is not None:
            stmt = stmt.where(Assignment.department_id == scope, Member.present)
        row = ctx.db.execute(stmt).one_or_none()
        if not row:
            raise Denied(404, "NOT_FOUND", "成员不存在")
        member, _, department = row
        return CurrentQuota(
            memberId=member.id,
            userId=member.user_id,
            name=member.user_name,
            departmentName=department.name if department else None,
            limitKind="unknown" if member.present else "departed",
            currentLimit=None,
            observedAt=None,
        )

    initial = await access.run("P2", visible)
    if initial.limitKind == "departed":
        return initial
    directory = access.auth.directory
    reader = UsageReader(directory.client, end_inclusive=True, clock=directory.clock)
    uid = UUID(initial.userId)
    report = await reader.limits([uid])
    result = await access.run("P2", visible)
    if (
        result.limitKind != "departed"
        and result.userId == initial.userId
        and report.pages_complete
        and uid in report.items
    ):
        limit = report.items[uid].cycle_limit
        result.limitKind = limit.kind
        result.currentLimit = limit.value
        result.observedAt = timestamp(report.batches[0].finished_at)
    return result
