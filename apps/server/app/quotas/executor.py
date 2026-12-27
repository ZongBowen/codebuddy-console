"""单实例调度。排队超时不等待在途网络响应，回查按数据库时刻唤醒。"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.accounts.auth import Authentication
from app.accounts.lifecycle import timestamp
from app.accounts.service import DirectoryExpired, require_directory
from app.core.transactions import cancellable_write, finish, submit_write
from app.integrations.codebuddy.client import CodeBuddyError
from app.quotas import execution, state
from app.quotas.models import QuotaBatch, QuotaOperation
from app.quotas.operations import expire_queued
from app.usage.reader import UsageReader

logger = logging.getLogger("uvicorn.app")


async def _intent(
    auth: Authentication, work: state.Work, reader: UsageReader
) -> execution.Intent | None:
    engine = auth.directory.engine
    if not await cancellable_write(engine, execution.ready, auth, work):
        return None
    current = await reader.cycle()
    if not await cancellable_write(engine, execution.ready, auth, work, current):
        return None
    assert current.window
    ids = [t.uid for t in work.targets]
    # C4 可能为无效 UUID 返回占位限额。另核对 C3 的明确无效声明。
    usage = None
    try:
        usage = (await reader.usage(ids, current.window)).report
    except ValueError:
        # 周期刚开始时可能没有完整的汇总窗口，仍须核对目录和 C4。
        pass
    limits = await reader.limits(ids)
    if not limits.pages_complete:
        # 失败路径不会创建意图。关停时也等限流与停止记录一起提交。
        return await finish(
            submit_write(engine, execution.prepare, auth, work, current, limits, usage)
        )
    return await cancellable_write(engine, execution.prepare, auth, work, current, limits, usage)


async def _send(auth: Authentication, work: state.Work, reader: UsageReader) -> None:
    directory = auth.directory
    engine = directory.engine
    try:
        try:
            intent = await _intent(auth, work, reader)
        except DirectoryExpired:
            # 只在意图提交前重做复核。目录刷新期间周期、原值和授权都可能变化。
            await directory.sync()
            intent = await _intent(auth, work, reader)
    except (DirectoryExpired, CodeBuddyError) as exc:
        await cancellable_write(
            engine,
            execution.stop,
            auth,
            work,
            "无法核实成员资格或当前周期",
            upstream_id=exc.request_id if isinstance(exc, CodeBuddyError) else None,
        )
        return
    if intent is None:
        return
    # 事务提交和事件循环调度可能跨期。这里到启动写调用之间不再等待其他工作。
    if not auth.quota_write_enabled or directory.clock() >= intent.end_exclusive:
        reason = "写入已关闭，未发送" if not auth.quota_write_enabled else "已跨周期，未发送"
        await finish(submit_write(engine, execution.skip_intent, auth, work, intent, reason))
        return
    try:
        result = await directory.client.update_quota(
            intent.uids, intent.cycle_type, intent.limit_type, intent.new_limit
        )
    except CodeBuddyError as exc:
        result = exc
    await finish(submit_write(engine, execution.response, auth, work, intent, result))


async def run_one(auth: Authentication, owner: str | None = None) -> bool:
    directory = auth.directory
    owner = owner or str(uuid4())
    work = await cancellable_write(directory.engine, state.claim, auth, owner)
    if not work:
        return False
    reader = UsageReader(
        directory.client, end_inclusive=True, retry_limits=False, clock=directory.clock
    )
    if work.batch_id is not None:
        try:
            await cancellable_write(directory.engine, require_directory, directory)
        except DirectoryExpired:
            try:
                await directory.sync()
            except CodeBuddyError:
                # 仍保留 C4 观测，提交时再次验证最新的完整目录。
                pass
        limits = await reader.limits(t.uid for t in work.targets)
        await finish(submit_write(directory.engine, execution.verify, auth, work, limits))
    else:
        await _send(auth, work, reader)
    return True


async def _worker(auth: Authentication) -> None:
    while True:
        auth.quota_ready.clear()
        owner = str(uuid4())
        try:
            if not await run_one(auth, owner):
                await auth.quota_ready.wait()
        except Exception:
            # 本实例只有一个调额执行器，此时上一步已退出。只恢复检查点，不重试写调用。
            logger.warning("调额执行中断，将从已提交的检查点恢复")
            while True:
                await asyncio.sleep(1)
                try:
                    await cancellable_write(auth.directory.engine, state.recover, auth, owner)
                    break
                except SQLAlchemyError:
                    logger.warning("调额检查点暂不可用")


async def _timer(auth: Authentication) -> None:
    def due() -> tuple[bool, bool]:
        # 空闲时只读索引。真正领取或过期仍须在取得写锁后重新取时和校验。
        with Session(auth.directory.engine) as db:
            deadline, running, check_at = db.execute(
                select(
                    select(func.min(QuotaOperation.queue_deadline))
                    .where(
                        QuotaOperation.enterprise_id == auth.enterprise,
                        QuotaOperation.status == "queued",
                    )
                    .scalar_subquery(),
                    select(QuotaOperation.id)
                    .where(
                        QuotaOperation.enterprise_id == auth.enterprise,
                        QuotaOperation.status == "running",
                    )
                    .exists(),
                    select(func.min(QuotaBatch.next_check_at))
                    .where(QuotaBatch.enterprise_id == auth.enterprise)
                    .scalar_subquery(),
                )
            ).one()
        now = timestamp(auth.directory.clock())
        return deadline is not None and deadline < now, (
            running or deadline is not None or (check_at is not None and check_at <= now)
        )

    def expire(db: Session) -> None:
        expire_queued(db, auth.enterprise, auth.directory.clock(), str(uuid4()))

    while True:
        await asyncio.sleep(1)
        try:
            expired, wake = await finish(asyncio.create_task(asyncio.to_thread(due)))
            if expired:
                await cancellable_write(auth.directory.engine, expire)
            if wake:
                auth.quota_ready.set()
        except SQLAlchemyError:
            logger.warning("调额排队超时检查暂不可用")


@asynccontextmanager
async def running(auth: Authentication) -> AsyncIterator[None]:
    await cancellable_write(auth.directory.engine, state.recover, auth)
    async with asyncio.TaskGroup() as group:
        worker = group.create_task(_worker(auth))
        timer = group.create_task(_timer(auth))
        try:
            yield
        finally:
            worker.cancel()
            timer.cancel()
