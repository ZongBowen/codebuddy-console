"""P5 固定选人、事务外取数、复核后一次保存预览。"""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.accounts.auth import Access, Authentication, Context, Denied
from app.accounts.lifecycle import digest, timestamp
from app.accounts.schemas import Reply
from app.departments.history import current_members
from app.departments.models import Assignment, Department
from app.directory.models import Member
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.usage import MemberLimit
from app.quotas.models import (
    QuotaAudit,
    QuotaOperation,
    QuotaOperationItem,
    QuotaPreview,
    QuotaPreviewItem,
)
from app.quotas.schemas import NewPreview, PreviewItem, QuotaPreviewInfo
from app.usage import cycles
from app.usage.models import QuotaCycle
from app.usage.reader import UsageReader

PREVIEW_TTL = timedelta(minutes=10)


@dataclass(frozen=True)
class Candidate:
    id: int
    uid: UUID
    version: int
    name: str
    eligible: bool


def roster(
    ctx: Context, department_id: int | None, member_ids: list[int] | None, *, recheck: bool = False
) -> list[Candidate]:
    return candidates(ctx.db, ctx.actor.enterprise_id, department_id, member_ids, recheck=recheck)


def candidates(
    db: Session,
    enterprise: str,
    department_id: int | None,
    member_ids: list[int] | None,
    *,
    recheck: bool,
) -> list[Candidate]:
    stmt = current_members(enterprise)
    if department_id is not None:
        if not db.scalar(
            select(Department.id).where(
                Department.enterprise_id == enterprise,
                Department.id == department_id,
                Department.archived_at.is_(None),
            )
        ):
            if recheck:
                raise changed()
            raise Denied(404, "NOT_FOUND", "研发处不存在或已归档")
        stmt = stmt.where(Assignment.department_id == department_id, Member.present)
    else:
        stmt = stmt.where(Member.id.in_(member_ids or []))
    rows = [
        Candidate(m.id, UUID(m.user_id), m.version, m.user_name, m.present and m.enabled)
        for m, _, _ in db.execute(stmt.order_by(Member.id))
    ]
    if member_ids is not None and len(rows) != len(member_ids):
        if recheck:
            raise changed()
        raise Denied(404, "NOT_FOUND", "所选成员不存在")
    return rows


def roster_version(rows: list[Candidate]) -> str:
    return digest(",".join(f"{m.id}:{m.uid}:{m.version}" for m in rows))


def changed() -> Denied:
    return Denied(409, "MEMBER_CHANGED", "成员名单或状态已变化，请重新预览")


def owned(ctx: Context, preview_id: int) -> tuple[QuotaPreview, QuotaCycle]:
    row = ctx.db.execute(
        select(QuotaPreview, QuotaCycle)
        .join(QuotaCycle)
        .where(
            QuotaPreview.enterprise_id == ctx.actor.enterprise_id,
            QuotaPreview.actor_id == ctx.actor.id,
            QuotaPreview.id == preview_id,
        )
    ).one_or_none()
    if not row:
        raise Denied(404, "NOT_FOUND", "预览不存在")
    return row[0], row[1]


def items(ctx: Context, preview: QuotaPreview) -> list[QuotaPreviewItem]:
    return list(
        ctx.db.scalars(
            select(QuotaPreviewItem)
            .where(
                QuotaPreviewItem.enterprise_id == preview.enterprise_id,
                QuotaPreviewItem.preview_id == preview.id,
            )
            .order_by(QuotaPreviewItem.member_id)
        )
    )


def check_valid(
    ctx: Context, auth: Authentication, preview: QuotaPreview, cycle: QuotaCycle
) -> None:
    if preview.cycle_changed_at is not None:
        raise Denied(409, "CYCLE_CHANGED", "当前周期已变化，请重新预览")
    if not preview.created_at <= timestamp(ctx.now) < preview.expires_at:
        raise Denied(409, "PREVIEW_EXPIRED", "预览已过期，请重新生成预览。")
    if (
        auth.integration_version != preview.integration_version
        or auth.directory.client.profile.version != cycle.profile
    ):
        raise Denied(409, "CONFIG_CHANGED", "接入配置已变化，请重新预览")


def check_resolutions(ctx: Context, preview: QuotaPreview, targets: list[int]) -> None:
    # 用审计顺序而非墙上时钟区分同一微秒内的取数和处置。只影响人工释放的目标。
    if ctx.db.scalar(
        select(QuotaAudit.id)
        .join(
            QuotaOperationItem,
            (QuotaOperationItem.enterprise_id == QuotaAudit.enterprise_id)
            & (QuotaOperationItem.operation_id == QuotaAudit.operation_id),
        )
        .where(
            QuotaAudit.enterprise_id == preview.enterprise_id,
            QuotaAudit.id > preview.audit_cursor,
            QuotaAudit.action == "resolve",
            QuotaOperationItem.member_id.in_(targets),
            QuotaOperationItem.status == "resolved",
        )
        .limit(1)
    ):
        raise Denied(409, "TARGET_RESOLVED", "目标成员已有人工处置，请重新预览")


def check_targets(ctx: Context, preview: QuotaPreview, rows: list[QuotaPreviewItem]) -> list[int]:
    targets = {row.member_id: row for row in rows if row.status == "ready"}
    if not targets:
        raise Denied(409, "NO_TARGETS", "没有需要调整的有效成员")
    if not preview.write_enabled:
        raise Denied(409, "READ_ONLY_PREVIEW", "该预览仅供查看，请在开放写入后重新预览")
    check_resolutions(ctx, preview, list(targets))
    if preview.department_id is not None:
        current = roster(ctx, preview.department_id, None, recheck=True)
        if roster_version(current) != preview.roster_version:
            raise changed()
    else:
        current = roster(ctx, None, list(targets), recheck=True)
    for member in current:
        target = targets.get(member.id)
        if target and (
            not member.eligible
            or str(member.uid) != target.user_id
            or member.version != target.member_version
        ):
            raise changed()
    return list(targets)


def describe(
    ctx: Context, auth: Authentication, preview: QuotaPreview, cycle: QuotaCycle
) -> QuotaPreviewInfo:
    result = []
    rows = items(ctx, preview)
    for row in rows:
        difference = None
        if preview.new_limit is not None and row.old_limit is not None:
            difference = preview.new_limit - row.old_limit
        result.append(
            PreviewItem.model_validate(
                dict(
                    memberId=row.member_id,
                    userId=row.user_id,
                    name=row.name,
                    oldLimitType=row.old_type,
                    oldLimit=row.old_limit,
                    limitType=preview.limit_type,
                    newLimit=preview.new_limit,
                    difference=difference,
                    totalUsed=row.total_used,
                    observedAt=row.observed_at,
                    status=row.status,
                )
            )
        )
    ready = sum(r.status == "ready" for r in result)
    operation_id = ctx.db.scalar(
        select(QuotaOperation.id).where(
            QuotaOperation.enterprise_id == preview.enterprise_id,
            QuotaOperation.preview_id == preview.id,
        )
    )
    can_confirm = auth.quota_write_enabled and ready > 0 and operation_id is None
    if can_confirm:
        try:
            check_valid(ctx, auth, preview, cycle)
            check_targets(ctx, preview, rows)
        except Denied:
            # 保留本人原始清单供核对。失效、归档或资格变化时禁止确认。
            can_confirm = False
    return QuotaPreviewInfo.model_validate(
        dict(
            id=preview.id,
            departmentId=preview.department_id,
            reason=preview.reason,
            cycleId=cycle.id,
            cycleType=cycle.cycle_type,
            startAt=cycle.start_at,
            endExclusive=cycle.end_exclusive,
            createdAt=preview.created_at,
            expiresAt=preview.expires_at,
            limitType=preview.limit_type,
            newLimit=preview.new_limit,
            items=result,
            readyCount=ready,
            operationId=operation_id,
            canConfirm=can_confirm,
            writeEnabled=auth.quota_write_enabled and preview.write_enabled,
        )
    )


async def create(access: Access, body: NewPreview) -> Reply[QuotaPreviewInfo]:
    auth = access.auth
    directory = auth.directory

    def begin(ctx: Context) -> tuple[list[Candidate], int]:
        selected = roster(ctx, body.departmentId, body.memberIds)
        cursor = ctx.db.scalar(
            select(func.max(QuotaAudit.id)).where(
                QuotaAudit.enterprise_id == ctx.actor.enterprise_id
            )
        )
        return selected, cursor or 0

    selected, cursor = await access.run("P5", begin)
    write_enabled = auth.quota_write_enabled
    reader = UsageReader(directory.client, end_inclusive=True, clock=directory.clock)
    profile = directory.client.profile.version
    integration_version = auth.integration_version
    try:
        cycle = await reader.cycle()
    except CodeBuddyError:
        raise Denied(503, "CYCLE_UNAVAILABLE", "无法核实当前周期，请稍后重试") from None
    window = cycle.window
    if (
        not window
        or not window.start <= cycle.observed_at < window.end_exclusive
        or window.start.second
        or window.end_exclusive.second
    ):
        raise Denied(409, "NO_CURRENT_CYCLE", "当前无可用周期，暂时不能调额")

    ids = [m.uid for m in selected if m.eligible]
    limits = await reader.limits(ids)
    if not limits.pages_complete:
        raise Denied(503, "LIMIT_UNAVAILABLE", "限额读取不完整，请稍后重试")
    observed = {uid: timestamp(b.finished_at) for b in limits.batches for uid in b.user_ids}
    # 周期累计只在调额页作参考。没有读数时不推断为零，也不用汇总中的限额替代 C4。
    usage = None
    try:
        usage = await reader.usage([uid for uid in ids if uid not in limits.invalid_ids], window)
    except ValueError:
        # 周期刚开始或该配置不支持此时间区间。
        pass
    used = usage.verified if usage and usage.report.pages_complete else {}
    invalid = limits.invalid_ids | (usage.report.reported_invalid_ids if usage else set())
    target = MemberLimit(body.limitType, body.newLimit if body.limitType == "limited" else None)
    request_id = uuid4()

    def save(ctx: Context) -> Reply[QuotaPreviewInfo]:
        if roster(ctx, body.departmentId, body.memberIds, recheck=True) != selected:
            raise changed()
        record = cycles.record(ctx, cycle.data, cycle.observed_at, profile)
        if not record.end_exclusive or not cycle.observed_at <= ctx.now < window.end_exclusive:
            raise Denied(409, "CYCLE_CHANGED", "周期已变化，请重新预览")
        preview = QuotaPreview(
            enterprise_id=ctx.actor.enterprise_id,
            actor_id=ctx.actor.id,
            department_id=body.departmentId,
            roster_version=roster_version(selected),
            run_id=ctx.run.id,
            cycle_id=record.id,
            integration_version=integration_version,
            write_enabled=write_enabled and auth.quota_write_enabled,
            audit_cursor=cursor,
            limit_type=target.kind,
            new_limit=target.value,
            reason=body.reason,
            created_at=timestamp(ctx.now),
            expires_at=min(timestamp(ctx.now + PREVIEW_TTL), record.end_exclusive),
            upstream_requests={
                "cycle": cycle.request_id,
                "limits": [rid for b in limits.batches for rid in b.request_ids],
                "usage": [rid for b in usage.report.batches for rid in b.request_ids]
                if usage
                else [],
            },
        )
        check_valid(ctx, auth, preview, record)
        ready = []
        ctx.db.add(preview)
        ctx.db.flush()
        for m in selected:
            reading = limits.items.get(m.uid)
            old = reading.cycle_limit if reading else MemberLimit("unknown")
            if not m.eligible or m.uid in invalid:
                status = "invalid"
            elif old.kind == "unknown":
                status = "unknown"
            elif old == target:
                status = "unchanged"
            else:
                status = "ready"
                ready.append(m.id)
            ctx.db.add(
                QuotaPreviewItem(
                    enterprise_id=preview.enterprise_id,
                    preview_id=preview.id,
                    member_id=m.id,
                    member_version=m.version,
                    user_id=str(m.uid),
                    name=m.name,
                    old_type=old.kind,
                    old_limit=old.value,
                    status=status,
                    total_used=format(used[m.uid], "f") if m.uid in used else None,
                    observed_at=observed.get(m.uid),
                )
            )
        if preview.write_enabled and ready:
            check_resolutions(ctx, preview, ready)
        ctx.db.add(
            QuotaAudit(
                enterprise_id=preview.enterprise_id,
                actor_id=ctx.actor.id,
                actor_role=ctx.actor.role,
                action="preview",
                preview_id=preview.id,
                request_id=str(request_id),
                recorded_at=preview.created_at,
            )
        )
        return Reply(data=describe(ctx, auth, preview, record), requestId=request_id)

    return await access.run("P5", save)
