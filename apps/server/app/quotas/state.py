"""调额的本地事务步骤。任务只由持有当前执行代次的执行器推进。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from app.accounts.auth import Authentication, Context, Denied
from app.accounts.lifecycle import timestamp
from app.quotas.models import (
    QuotaAudit,
    QuotaBatch,
    QuotaBatchTarget,
    QuotaOperation,
    QuotaOperationItem,
    QuotaPreview,
    QuotaPreviewItem,
    QuotaThrottle,
)
from app.quotas.operations import expire_queued
from app.quotas.schemas import Evidence, Resolution
from app.usage.reader import CycleObservation

WRITE_SIZE = 20
OBSERVATION_WINDOW = timedelta(seconds=2)
RECHECK_DELAYS = (timedelta(seconds=2), timedelta(seconds=5))


@dataclass(frozen=True)
class Target:
    member_id: int
    uid: UUID
    version: int
    old_type: str
    old_limit: int | None


@dataclass(frozen=True)
class Work:
    enterprise: str
    operation_id: int
    owner: str
    batch_id: int | None
    targets: tuple[Target, ...]


def audit(
    db: Session,
    op: QuotaOperation,
    action: str,
    now: datetime,
    *,
    evidence: Evidence | None = None,
    actor_id: int | None = None,
    request_id: str | None = None,
    cycle: CycleObservation | None = None,
) -> None:
    db.add(
        QuotaAudit(
            enterprise_id=op.enterprise_id,
            actor_id=actor_id,
            actor_role="super_admin" if actor_id else "system",
            action=action,
            preview_id=op.preview_id,
            operation_id=op.id,
            request_id=request_id or str(uuid4()),
            recorded_at=timestamp(now),
            cycle_request_id=cycle.request_id if cycle else None,
            cycle_observed_at=timestamp(cycle.observed_at) if cycle else None,
            evidence=evidence.model_dump() if evidence else None,
        )
    )


def operation(db: Session, enterprise: str, oid: int) -> QuotaOperation:
    op = db.scalar(
        select(QuotaOperation).where(
            QuotaOperation.enterprise_id == enterprise, QuotaOperation.id == oid
        )
    )
    if op is None:
        raise Denied(404, "NOT_FOUND", "调额任务不存在")
    return op


def owned(db: Session, work: Work) -> QuotaOperation:
    op = operation(db, work.enterprise, work.operation_id)
    if op.owner != work.owner or op.status not in ("running", "verifying"):
        raise Denied(409, "JOB_CHANGED", "任务执行代次已变化")
    return op


def items(op: QuotaOperation):
    return select(QuotaOperationItem).where(
        QuotaOperationItem.enterprise_id == op.enterprise_id,
        QuotaOperationItem.operation_id == op.id,
    )


def release(item: QuotaOperationItem, status: str, now: datetime, note: str | None = None) -> None:
    item.status = status
    item.note = note
    item.released_at = timestamp(now)


def summarize(db: Session, op: QuotaOperation) -> None:
    states = set(db.scalars(items(op).with_only_columns(QuotaOperationItem.status)))
    if "queued" in states:
        op.status = "running"
    elif "verifying" in states:
        op.status = "verifying"
    elif "needs_review" in states:
        op.status = "needs_review"
    elif states == {"verified"}:
        op.status = "succeeded"
    else:
        op.status = "partial" if "verified" in states else "failed"
    op.owner = None


def record_wait(
    db: Session,
    enterprise: str,
    now: datetime,
    delay: float | None,
    *,
    write: bool = False,
) -> str | None:
    """在当前检查点事务中延后同企业的请求，后到的短提示不能缩短已有时限。"""
    if not delay:
        return None
    try:
        until = timestamp(now + timedelta(seconds=delay))
    except OverflowError:
        until = timestamp(datetime.max.replace(tzinfo=UTC))
    throttle = db.get(QuotaThrottle, enterprise)
    if throttle is None:
        throttle = QuotaThrottle(enterprise_id=enterprise)
        db.add(throttle)
    if write:
        throttle.update_not_before = max(throttle.update_not_before or "", until)
        return throttle.update_not_before
    throttle.limits_not_before = max(throttle.limits_not_before or "", until)
    return throttle.limits_not_before


def blocked(db: Session, enterprise: str, at: str, *, write: bool) -> bool:
    throttle = db.get(QuotaThrottle, enterprise)
    if throttle is None:
        return False
    return (throttle.limits_not_before or "") > at or (
        write and (throttle.update_not_before or "") > at
    )


def recover(db: Session, auth: Authentication, owner: str | None = None) -> None:
    """仅在独占启动或单步异常退出后调用。不能清除仍在途的其他执行代次。"""
    now = auth.directory.clock()
    expire_queued(db, auth.enterprise, now, str(uuid4()))
    stmt = select(QuotaOperation).where(QuotaOperation.enterprise_id == auth.enterprise)
    if owner:
        stmt = stmt.where(QuotaOperation.owner == owner)
    else:
        # 停写重启时，已开始任务也要结束未发部分，避免一直占用或阻塞人工复核。
        paused = QuotaOperation.status == "running"
        if auth.quota_write_enabled:
            stmt = stmt.join(QuotaPreview)
            paused = paused & (
                QuotaPreview.write_enabled.is_(False)
                | QuotaOperation.execution_confirmed.is_(False)
            )
        stmt = stmt.where(QuotaOperation.owner.is_not(None) | paused)
    for op in db.scalars(stmt):
        if (
            not auth.quota_write_enabled
            or not op.execution_confirmed
            or not db.get_one(QuotaPreview, op.preview_id).write_enabled
        ):
            for item in db.scalars(items(op).where(QuotaOperationItem.status == "queued")):
                release(item, "not_sent", now, "写入未获授权，请重新预览")
        for batch in db.scalars(
            select(QuotaBatch).where(
                QuotaBatch.enterprise_id == op.enterprise_id,
                QuotaBatch.operation_id == op.id,
                QuotaBatch.finished_at.is_(None),
                QuotaBatch.next_check_at.is_not(None),
                QuotaBatch.attempts == 0,
            )
        ):
            batch.error = "执行中断，未取得写入响应"
            batch.next_check_at = timestamp(now + OBSERVATION_WINDOW)
        summarize(db, op)
        audit(db, op, "recover", now)


def claim(db: Session, auth: Authentication, owner: str) -> Work | None:
    """调用方已取得 BEGIN IMMEDIATE 写锁。先查到期回查，再处理未发目标。"""
    enterprise = auth.enterprise
    now = auth.directory.clock()
    at = timestamp(now)
    expire_queued(db, enterprise, now, owner)
    # 同企业的写前复读及其他批次回查也使用 C4，不能绕过服务端限流。
    if blocked(db, enterprise, at, write=False):
        return None
    available = select(QuotaOperation).where(
        QuotaOperation.enterprise_id == enterprise, QuotaOperation.owner.is_(None)
    )
    due = db.execute(
        available.join(QuotaBatch)
        .add_columns(QuotaBatch.id)
        .where(QuotaOperation.status.in_(("running", "verifying")), QuotaBatch.next_check_at <= at)
        .order_by(QuotaBatch.next_check_at, QuotaBatch.id)
        .limit(1)
    ).first()
    if due:
        op, batch_id = due
    elif not auth.quota_write_enabled or blocked(db, enterprise, at, write=True):
        return None
    else:
        # 上一批响应丢失时，先等观察窗口并完成首次回查，再继续同一任务的未发目标。
        awaiting_first_read = (
            select(QuotaBatch.id)
            .where(
                QuotaBatch.enterprise_id == enterprise,
                QuotaBatch.operation_id == QuotaOperation.id,
                QuotaBatch.attempts == 0,
                QuotaBatch.next_check_at.is_not(None),
            )
            .exists()
        )
        op = db.scalar(
            available.where(QuotaOperation.status.in_(("queued", "running")), ~awaiting_first_read)
            .order_by(QuotaOperation.id)
            .limit(1)
        )
        if op is None:
            return None
        batch_id = None

    first = op.status == "queued"
    take = (
        update(QuotaOperation)
        .where(
            QuotaOperation.enterprise_id == enterprise,
            QuotaOperation.id == op.id,
            QuotaOperation.status == op.status,
            QuotaOperation.owner.is_(None),
        )
        .values(owner=owner)
    )
    if first:
        take = take.where(
            QuotaOperation.started_at.is_(None), QuotaOperation.queue_deadline >= at
        ).values(status="running", started_at=at)
    if db.scalar(take.returning(QuotaOperation.id)) is None:
        return None
    if first:
        audit(db, op, "start", now, request_id=owner)
    stmt = (
        select(QuotaPreviewItem)
        .join(QuotaOperationItem)
        .where(
            QuotaOperationItem.enterprise_id == enterprise,
            QuotaOperationItem.operation_id == op.id,
            QuotaOperationItem.released_at.is_(None),
        )
        .order_by(QuotaPreviewItem.member_id)
    )
    if batch_id is not None:
        stmt = stmt.join_from(QuotaOperationItem, QuotaBatchTarget).where(
            QuotaBatchTarget.batch_id == batch_id, QuotaOperationItem.status == "verifying"
        )
    else:
        stmt = stmt.where(QuotaOperationItem.status == "queued").limit(WRITE_SIZE)
    targets = tuple(
        Target(r.member_id, UUID(r.user_id), r.member_version, r.old_type, r.old_limit)
        for r in db.scalars(stmt)
    )
    if not targets:
        raise RuntimeError("执行清单与任务状态不一致")
    return Work(enterprise, op.id, owner, batch_id, targets)


def review(ctx: Context, oid: int, request_id: UUID, resolution: Resolution | None) -> None:
    op = operation(ctx.db, ctx.actor.enterprise_id, oid)
    if op.status != "needs_review" or op.owner is not None:
        raise Denied(409, "NOT_IN_REVIEW", "仅可处理已停止执行的待复核任务")
    pending = ctx.db.scalars(items(op).where(QuotaOperationItem.status == "needs_review"))
    if resolution:
        for item in pending:
            release(item, "resolved", ctx.now, "人工结束，未核实目标")
    else:
        # 只唤醒未核实成员的原批次，保留尝试次数。手动回查不重置自动退避。
        for item in pending:
            item.status = "verifying"
        batch_ids = (
            select(QuotaBatchTarget.batch_id)
            .join(QuotaOperationItem)
            .where(
                QuotaBatchTarget.enterprise_id == op.enterprise_id,
                QuotaBatchTarget.operation_id == oid,
                QuotaOperationItem.status == "verifying",
            )
        )
        ctx.db.execute(
            update(QuotaBatch)
            .where(
                QuotaBatch.enterprise_id == op.enterprise_id,
                QuotaBatch.operation_id == oid,
                QuotaBatch.id.in_(batch_ids),
            )
            .values(
                next_check_at=case(
                    (QuotaBatch.retry_not_before > timestamp(ctx.now), QuotaBatch.retry_not_before),
                    else_=timestamp(ctx.now),
                )
            )
        )
    summarize(ctx.db, op)
    audit(
        ctx.db,
        op,
        "resolve" if resolution else "reconcile",
        ctx.now,
        actor_id=ctx.actor.id,
        request_id=str(request_id),
        evidence=Evidence(resolution=resolution),
    )
