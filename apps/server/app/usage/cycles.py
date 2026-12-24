"""C2 只记录观察到的周期，保留原始边界，按本地 ID 选择。"""

from datetime import datetime

from sqlalchemy import select

from app.accounts.auth import Context, Denied
from app.accounts.lifecycle import timestamp
from app.integrations.codebuddy.usage import SHANGHAI, CycleData, TimeWindow
from app.usage.models import QuotaCycle
from app.usage.schemas import CycleOption, CycleOptions


def _record(ctx: Context, data: CycleData, observed_at: datetime, profile: str) -> QuotaCycle:
    identity = dict(enterprise_id=ctx.actor.enterprise_id, profile=profile, **data.model_dump())
    row = ctx.db.scalar(select(QuotaCycle).filter_by(**identity))
    if row is None:
        row = QuotaCycle(**identity)
        ctx.db.add(row)
        try:
            window = data.window()
            if window and not any(
                t.astimezone(SHANGHAI).second for t in (window.start, window.end_exclusive)
            ):
                row.start_at = timestamp(window.start)
                row.end_exclusive = timestamp(window.end_exclusive)
        except ValueError, OverflowError:
            # 异常观测只留原文。没有规范化起止就不能用于查询。
            pass
    row.observed_at = max(row.observed_at or "", timestamp(observed_at))
    ctx.db.flush()
    return row


def options(
    ctx: Context, data: CycleData | None, observed_at: datetime, profile: str
) -> CycleOptions:
    current = None
    status = "unavailable"
    if data is not None:
        row = _record(ctx, data, observed_at, profile)
        if row.start_at is not None:
            current = row.id
            status = "available"
        elif data.cycle_start == data.cycle_end == data.next_cycle_start == "":
            status = "no_subscription"
        else:
            status = "invalid"
    rows = ctx.db.scalars(
        select(QuotaCycle)
        .where(
            QuotaCycle.enterprise_id == ctx.actor.enterprise_id, QuotaCycle.start_at.is_not(None)
        )
        .order_by(QuotaCycle.start_at.desc(), QuotaCycle.id.desc())
    )
    return CycleOptions(
        currentId=current,
        status=status,
        cycles=[
            CycleOption(
                id=r.id,
                startAt=r.start_at,
                endExclusive=r.end_exclusive,
                mode=r.cycle_mode,
                cycleType=r.cycle_type,
                observedAt=r.observed_at,
            )
            for r in rows
            if r.start_at and r.end_exclusive
        ],
    )


def recorded_window(ctx: Context, cycle_id: int) -> TimeWindow:
    row = ctx.db.scalar(
        select(QuotaCycle).where(
            QuotaCycle.enterprise_id == ctx.actor.enterprise_id, QuotaCycle.id == cycle_id
        )
    )
    if not row or not row.start_at or not row.end_exclusive:
        raise Denied(404, "NOT_FOUND", "周期不存在或不可用")
    return TimeWindow(
        datetime.fromisoformat(row.start_at), datetime.fromisoformat(row.end_exclusive)
    )
