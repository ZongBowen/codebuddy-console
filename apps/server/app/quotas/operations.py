"""在 P5 的 BEGIN IMMEDIATE 事务中检查重放、占用成员并入队。"""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.accounts.auth import Access, Authentication, Context, Denied
from app.accounts.lifecycle import digest, timestamp
from app.accounts.schemas import Reply
from app.integrations.codebuddy.client import CodeBuddyError
from app.quotas import previews
from app.quotas.models import QuotaAudit, QuotaOperation, QuotaOperationItem, QuotaPreview
from app.quotas.schemas import ConfirmQuota, QuotaReceipt
from app.usage.models import QuotaCycle
from app.usage.reader import CycleObservation, UsageReader

QUEUE_TTL = timedelta(minutes=10)


def expire_queued(db: Session, enterprise: str, now: datetime, request_id: str) -> None:
    """条件更新只结束超过截止时间且从未开始的任务，释放和审计随事务提交。"""
    at = timestamp(now)
    expired = db.execute(
        update(QuotaOperation)
        .where(
            QuotaOperation.enterprise_id == enterprise,
            QuotaOperation.status == "queued",
            QuotaOperation.started_at.is_(None),
            QuotaOperation.queue_deadline < at,
        )
        .values(status="expired")
        .returning(QuotaOperation.id, QuotaOperation.preview_id)
    ).all()
    for operation_id, preview_id in expired:
        db.execute(
            update(QuotaOperationItem)
            .where(
                QuotaOperationItem.enterprise_id == enterprise,
                QuotaOperationItem.operation_id == operation_id,
                QuotaOperationItem.released_at.is_(None),
            )
            .values(status="not_sent", released_at=at)
        )
        db.add(
            QuotaAudit(
                enterprise_id=enterprise,
                actor_role="system",
                action="expired",
                preview_id=preview_id,
                operation_id=operation_id,
                request_id=request_id,
                recorded_at=at,
            )
        )


def _same_cycle(cycle: QuotaCycle, current: CycleObservation) -> bool:
    window = current.window
    return (
        window is not None
        and window.start <= current.observed_at < window.end_exclusive
        and timestamp(window.start) == cycle.start_at
        and timestamp(window.end_exclusive) == cycle.end_exclusive
        and current.data.cycle_mode == cycle.cycle_mode
        and current.data.cycle_type == cycle.cycle_type
    )


def _receipt(operation: QuotaOperation, request_id: UUID) -> Reply[QuotaReceipt]:
    return Reply(
        data=QuotaReceipt.model_validate(
            dict(
                operationId=operation.id,
                status=operation.status,
                confirmedAt=operation.confirmed_at,
                queueDeadline=operation.queue_deadline,
            )
        ),
        requestId=request_id,
    )


def _replay(
    ctx: Context, preview: QuotaPreview, key_digest: str, request_digest: str
) -> QuotaOperation | None:
    operation = ctx.db.scalar(
        select(QuotaOperation).where(
            QuotaOperation.enterprise_id == preview.enterprise_id,
            QuotaOperation.actor_id == ctx.actor.id,
            QuotaOperation.key_digest == key_digest,
        )
    )
    if operation is not None:
        if operation.request_digest != request_digest:
            raise Denied(409, "IDEMPOTENCY_CONFLICT", "幂等键已用于其他预览")
        return operation
    if ctx.db.scalar(
        select(QuotaOperation.id).where(
            QuotaOperation.enterprise_id == preview.enterprise_id,
            QuotaOperation.preview_id == preview.id,
        )
    ):
        raise Denied(409, "PREVIEW_CONSUMED", "预览已经确认，请勿重复提交")
    return None


def _available_targets(
    ctx: Context, auth: Authentication, preview: QuotaPreview, cycle: QuotaCycle
) -> list[int]:
    previews.check_valid(ctx, auth, preview, cycle)
    targets = previews.check_targets(ctx, preview, previews.items(ctx, preview))
    occupied = list(
        ctx.db.scalars(
            select(QuotaOperationItem.member_id)
            .where(
                QuotaOperationItem.enterprise_id == preview.enterprise_id,
                QuotaOperationItem.member_id.in_(targets),
                QuotaOperationItem.released_at.is_(None),
            )
            .order_by(QuotaOperationItem.member_id)
        )
    )
    if occupied:
        raise Denied(
            409,
            "TARGET_OCCUPIED",
            "部分成员已有未结束的调额任务，本次未入队",
            member_ids=occupied,
        )
    return targets


async def confirm(
    access: Access, body: ConfirmQuota, key: str, request_id: UUID
) -> Reply[QuotaReceipt]:
    key_digest = digest(key)
    request_digest = digest(body.model_dump_json())
    auth = access.auth
    directory = auth.directory

    def attempt(
        ctx: Context, current: CycleObservation | CodeBuddyError | None = None
    ) -> Reply[QuotaReceipt] | Denied | None:
        preview, cycle = previews.owned(ctx, body.previewId)
        enterprise = ctx.actor.enterprise_id
        expire_queued(ctx.db, enterprise, ctx.now, str(request_id))
        # 先判定业务冲突，提交旧任务超时和预览失效标记后再向调用方返回拒绝结果。
        try:
            operation = _replay(ctx, preview, key_digest, request_digest)
            if operation is not None:
                return _receipt(operation, request_id)
            if isinstance(current, CycleObservation) and not _same_cycle(cycle, current):
                # 防止原周期恢复或较早发出的复核晚到后重新启用预览。
                if preview.cycle_changed_at is None:
                    preview.cycle_changed_at = timestamp(current.observed_at)
            targets = _available_targets(ctx, auth, preview, cycle)
            if current is None:
                return None
            if isinstance(current, CodeBuddyError):
                raise Denied(503, "CYCLE_UNAVAILABLE", "无法核实当前周期，请稍后重试")
        except Denied as error:
            return error

        operation = QuotaOperation(
            enterprise_id=enterprise,
            actor_id=ctx.actor.id,
            preview_id=preview.id,
            key_digest=key_digest,
            request_digest=request_digest,
            status="queued",
            confirmed_at=timestamp(ctx.now),
            queue_deadline=timestamp(ctx.now + QUEUE_TTL),
        )
        ctx.db.add(operation)
        ctx.db.flush()
        ctx.db.add_all(
            QuotaOperationItem(
                enterprise_id=enterprise,
                operation_id=operation.id,
                preview_id=preview.id,
                member_id=member_id,
                status="queued",
            )
            for member_id in targets
        )
        ctx.db.add(
            QuotaAudit(
                enterprise_id=enterprise,
                actor_id=ctx.actor.id,
                actor_role=ctx.actor.role,
                action="confirm",
                preview_id=preview.id,
                operation_id=operation.id,
                request_id=str(request_id),
                recorded_at=operation.confirmed_at,
                cycle_request_id=current.request_id,
                cycle_observed_at=timestamp(current.observed_at),
            )
        )
        return _receipt(operation, request_id)

    result = await access.run("P5", attempt)
    if result is None:
        # 仅首次确认需要在事务外读取周期。等待期间可能已入队，即使读失败也先复核重放。
        reader = UsageReader(directory.client, end_inclusive=True, clock=directory.clock)
        try:
            observed = await reader.cycle()
        except CodeBuddyError as exc:
            observed = exc
        result = await access.run("P5", lambda ctx: attempt(ctx, observed))
    if isinstance(result, Denied):
        raise result
    assert result is not None
    return result
