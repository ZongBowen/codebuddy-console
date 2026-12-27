"""每个网络步骤之间用短事务核对执行代次。只有新提交的意图能触发一次写入。"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.auth import Authentication, Denied
from app.accounts.lifecycle import timestamp
from app.accounts.models import Account
from app.accounts.service import DirectoryExpired, require_directory
from app.directory.models import Member
from app.integrations.codebuddy.client import CodeBuddyError
from app.quotas import previews, state
from app.quotas.models import (
    QuotaBatch,
    QuotaBatchTarget,
    QuotaOperation,
    QuotaOperationItem,
    QuotaPreview,
)
from app.quotas.operations import same_cycle
from app.quotas.schemas import Evidence, Observation
from app.quotas.state import Work
from app.usage.models import QuotaCycle
from app.usage.reader import CycleObservation, MemberReport


@dataclass(frozen=True)
class Intent:
    id: int
    uids: tuple[UUID, ...]
    end_exclusive: datetime
    cycle_type: str
    limit_type: str
    new_limit: int | None


def _observations(
    work: Work,
    preview: QuotaPreview,
    limits: MemberReport,
) -> list[Observation]:
    batch = limits.batches[0]
    rows = []
    for t in work.targets:
        # 截断页中，读取器保留了已校验的行，并撤回重复或冲突的 UUID。
        value = (
            limits.items.get(t.uid) if work.batch_id is not None or limits.pages_complete else None
        )
        limit = value.cycle_limit if value else None
        if t.uid in limits.reported_invalid_ids:
            difference = "invalid"
        elif not value and not limits.pages_complete:
            difference = "error"
        elif not limit:
            difference = "missing"
        elif limit.kind == "unknown":
            difference = "unknown"
        elif (limit.kind, limit.value) == (preview.limit_type, preview.new_limit):
            difference = "target"
        elif (limit.kind, limit.value) == (t.old_type, t.old_limit):
            difference = "original"
        else:
            difference = "other"
        rows.append(
            Observation(
                memberId=t.member_id,
                limitType=limit.kind if limit else "unknown",
                limit=limit.value if limit else None,
                observedAt=timestamp(batch.finished_at),
                operator=value.operator if value else None,
                operatorId=value.operator_id if value else None,
                operatedAt=value.operated_at if value else None,
                difference=difference,
            )
        )
    return rows


def _live(
    db: Session,
    auth: Authentication,
    op: QuotaOperation,
    preview: QuotaPreview,
    cycle: QuotaCycle,
    now: datetime,
) -> str | None:
    if not auth.quota_write_enabled or not preview.write_enabled or not op.execution_confirmed:
        return "写入未获授权，请重新预览"
    if auth.integration_version != preview.integration_version or (
        auth.directory.client.profile.version != cycle.profile
    ):
        return "接入配置已变化"
    if not (
        cycle.start_at
        and cycle.end_exclusive
        and cycle.start_at <= timestamp(now) < cycle.end_exclusive
    ):
        return "已离开预览周期"
    if not db.scalar(
        select(Account.id)
        .join(Member)
        .where(
            Account.enterprise_id == op.enterprise_id,
            Account.id == op.actor_id,
            Account.status == "active",
            Account.role == "super_admin",
            Member.present,
            Member.enabled,
        )
    ):
        return "发起人已失去调额权限"
    if preview.department_id is not None:
        try:
            roster = previews.candidates(
                db, op.enterprise_id, preview.department_id, None, recheck=True
            )
        except Denied:
            return "研发处已归档"
        if previews.roster_version(roster) != preview.roster_version:
            return "研发处名单已变化"
    return None


def _stop(db: Session, op: QuotaOperation, now: datetime, reason: str) -> None:
    for item in db.scalars(state.items(op).where(QuotaOperationItem.status == "queued")):
        state.release(item, "not_sent", now, reason)
    state.summarize(db, op)


def stop(
    db: Session,
    auth: Authentication,
    work: Work,
    reason: str,
    *,
    upstream_id: str | None = None,
    current: CycleObservation | None = None,
) -> None:
    op = state.owned(db, work)
    now = auth.directory.clock()
    _stop(db, op, now, reason)
    state.audit(
        db,
        op,
        "stop",
        now,
        cycle=current,
        request_id=work.owner,
        evidence=Evidence(message=reason, upstreamIds=[upstream_id] if upstream_id else []),
    )


def ready(
    db: Session, auth: Authentication, work: Work, current: CycleObservation | None = None
) -> bool:
    op = state.owned(db, work)
    preview = db.get_one(QuotaPreview, op.preview_id)
    cycle = db.get_one(QuotaCycle, preview.cycle_id)
    reason = _live(db, auth, op, preview, cycle, auth.directory.clock())
    if current and not same_cycle(cycle, current):
        reason = "上游周期已变化"
    if reason:
        stop(db, auth, work, reason, current=current)
        return False
    require_directory(db, auth.directory)
    return True


def prepare(
    db: Session,
    auth: Authentication,
    work: Work,
    current: CycleObservation,
    limits: MemberReport,
    usage: MemberReport | None,
) -> Intent | None:
    op = state.owned(db, work)
    preview = db.get_one(QuotaPreview, op.preview_id)
    cycle = db.get_one(QuotaCycle, preview.cycle_id)
    now = auth.directory.clock()
    evidence = Evidence(
        observations=_observations(work, preview, limits),
        upstreamIds=[
            rid
            for report in (limits, usage)
            if report
            for batch in report.batches
            for rid in batch.request_ids
            if rid
        ],
    )
    reason = _live(db, auth, op, preview, cycle, now)
    if not same_cycle(cycle, current):
        reason = "上游周期已变化"
    if not limits.pages_complete:
        # 写前尚无发送批次，等待提示仍须对同企业的其他调额任务生效。
        state.record_wait(db, op.enterprise_id, now, limits.batches[0].retry_delay)
    if not limits.pages_complete or (usage and any(b.stop_batches for b in usage.batches)):
        reason = "上游读取失败，无法核实写入条件"
    if reason:
        evidence.message = reason
        _stop(db, op, now, reason)
        state.audit(db, op, "stop", now, evidence=evidence, cycle=current, request_id=work.owner)
        return None

    if state.blocked(db, op.enterprise_id, timestamp(now), write=True):
        # 领取后出现新的等待提示。让出代次，到期重新做完整复核。
        op.owner = None
        return None
    require_directory(db, auth.directory)
    ids = [t.member_id for t in work.targets]
    members = {m.id: m for m in previews.candidates(db, op.enterprise_id, None, ids, recheck=True)}
    active = {
        item.member_id: item
        for item in db.scalars(
            state.items(op).where(
                QuotaOperationItem.member_id.in_(ids),
                QuotaOperationItem.status == "queued",
                QuotaOperationItem.released_at.is_(None),
            )
        )
    }
    if len(active) != len(ids):
        stop(db, auth, work, "成员占用已变化", current=current)
        return None

    send = []
    for target, obs in zip(work.targets, evidence.observations, strict=True):
        item = active[target.member_id]
        member = members[item.member_id]
        if (
            not member.eligible
            or member.version != target.version
            or member.uid != target.uid
            or obs.difference == "invalid"
            or (usage and target.uid in usage.reported_invalid_ids)
        ):
            state.release(item, "not_sent", now, "成员资格或版本已变化")
        elif obs.difference in ("target", "other"):
            state.release(item, "conflict", now, "当前限额与预览原值不同")
        elif obs.difference != "original":
            state.release(item, "not_sent", now, "无法核实原限额")
        else:
            send.append(target)
    if not send:
        state.summarize(db, op)
        state.audit(
            db, op, "precheck", now, evidence=evidence, cycle=current, request_id=work.owner
        )
        return None

    batch = QuotaBatch(
        enterprise_id=op.enterprise_id,
        operation_id=op.id,
        intent_at=timestamp(now),
        next_check_at=timestamp(now + state.OBSERVATION_WINDOW),
        attempts=0,
    )
    db.add(batch)
    db.flush()
    for target in send:
        active[target.member_id].status = "verifying"
        db.add(
            QuotaBatchTarget(
                enterprise_id=op.enterprise_id,
                operation_id=op.id,
                batch_id=batch.id,
                member_id=target.member_id,
            )
        )
    evidence.batchId = batch.id
    state.audit(db, op, "intent", now, evidence=evidence, cycle=current, request_id=work.owner)
    assert current.window is not None
    return Intent(
        batch.id,
        tuple(t.uid for t in send),
        current.window.end_exclusive,
        cycle.cycle_type,
        preview.limit_type,
        preview.new_limit,
    )


def _batch(db: Session, op: QuotaOperation, batch_id: int) -> QuotaBatch:
    return db.scalars(
        select(QuotaBatch).where(
            QuotaBatch.id == batch_id,
            QuotaBatch.operation_id == op.id,
            QuotaBatch.enterprise_id == op.enterprise_id,
        )
    ).one()


def skip_intent(db: Session, auth: Authentication, work: Work, intent: Intent, reason: str) -> None:
    """意图已落库，但明确没有调用上游。只结束本批和剩余未发目标。"""
    op = state.owned(db, work)
    batch = _batch(db, op, intent.id)
    now = auth.directory.clock()
    batch.error = reason
    batch.next_check_at = None
    for item in db.scalars(
        state.items(op)
        .join(QuotaBatchTarget)
        .where(QuotaBatchTarget.batch_id == batch.id, QuotaOperationItem.status == "verifying")
    ):
        state.release(item, "not_sent", now, reason)
    _stop(db, op, now, reason)
    state.audit(db, op, "stop", now, evidence=Evidence(batchId=batch.id, message=reason))


def response(
    db: Session,
    auth: Authentication,
    work: Work,
    intent: Intent,
    result: tuple[int, str | None] | CodeBuddyError,
) -> None:
    op = state.owned(db, work)
    batch = _batch(db, op, intent.id)
    now = auth.directory.clock()
    batch.finished_at = timestamp(now)
    if isinstance(result, CodeBuddyError):
        state.record_wait(db, op.enterprise_id, now, result.retry_delay, write=True)
        batch.upstream_id = result.request_id
        batch.error = str(result)
        batch.next_check_at = timestamp(now + state.OBSERVATION_WINDOW)
        if result.stop_batches:
            _stop(db, op, now, "上游写入异常，后续批次未发送")
    else:
        batch.affected_count, batch.upstream_id = result
        batch.next_check_at = timestamp(now)
    state.summarize(db, op)
    state.audit(
        db,
        op,
        "response",
        now,
        evidence=Evidence(
            batchId=batch.id,
            message=batch.error,
            upstreamIds=[rid] if (rid := batch.upstream_id) else [],
        ),
    )


def verify(db: Session, auth: Authentication, work: Work, limits: MemberReport) -> None:
    """已发批次独立于原操作者权限，只核实仍占用的成员。"""
    assert work.batch_id is not None
    op = state.owned(db, work)
    preview = db.get_one(QuotaPreview, op.preview_id)
    batch = _batch(db, op, work.batch_id)
    now = auth.directory.clock()
    batch.attempts += 1
    batch.next_check_at = None
    rows = _observations(work, preview, limits)
    pending = {
        i.member_id: i
        for i in db.scalars(
            state.items(op)
            .join(QuotaBatchTarget)
            .where(
                QuotaBatchTarget.batch_id == batch.id,
                QuotaOperationItem.status == "verifying",
                QuotaOperationItem.released_at.is_(None),
            )
        )
    }
    try:
        require_directory(db, auth.directory)
        eligible = set(
            db.execute(
                select(Member.id, Member.user_id).where(
                    Member.enterprise_id == op.enterprise_id,
                    Member.id.in_(pending.keys()),
                    Member.present,
                    Member.enabled,
                )
            )
        )
    except DirectoryExpired:
        eligible = set()
    read = limits.batches[0]
    batch.retry_not_before = state.record_wait(db, op.enterprise_id, now, read.retry_delay)
    for target, row in zip(work.targets, rows, strict=True):
        item = pending[row.memberId]
        item.note = None
        if (target.member_id, str(target.uid)) not in eligible:
            # C4 可能为离开或无效的 UUID 返回占位值，保留读数但不能据此释放。
            row.difference = "invalid"
            item.note = "无法核实当前成员资格"
        if row.difference == "target":
            state.release(item, "verified", now)
        elif batch.attempts <= len(state.RECHECK_DELAYS):
            batch.next_check_at = max(
                timestamp(now + state.RECHECK_DELAYS[batch.attempts - 1]),
                batch.retry_not_before or "",
            )
        else:
            item.status = "needs_review"
    state.summarize(db, op)
    state.audit(
        db,
        op,
        "verify",
        now,
        request_id=work.owner,
        evidence=Evidence(
            batchId=batch.id,
            observations=rows,
            message=read.error,
            upstreamIds=[rid for rid in read.request_ids if rid],
        ),
    )
