"""同企业只有一个用量执行器。数据库保存队列，内存事件仅用于唤醒。"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from sqlalchemy import Engine, Update, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.accounts.auth import Authentication, Denied
from app.core.transactions import finish, submit_write
from app.usage import collector
from app.usage.models import UsageQuery

logger = logging.getLogger("uvicorn.app")
INTERRUPTED = "采集进程已中断，请重新查询"


def _failure(reason: str) -> Update:
    return update(UsageQuery).values(
        status="failed",
        failure_reason=reason[:200],
        session_digest=None,
        report=None,
        collected_start=None,
        collected_end=None,
    )


def recover_running(engine: Engine) -> None:
    """取得单实例锁后执行。排队记录由执行器重新检查发起人的资格。"""
    with Session(engine) as db, db.begin():
        db.execute(_failure(INTERRUPTED).where(UsageQuery.status == "running"))


def _next(auth: Authentication) -> tuple[int, str | None] | None:
    with Session(auth.directory.engine) as db:
        row = db.execute(
            select(UsageQuery.id, UsageQuery.session_digest)
            .where(UsageQuery.enterprise_id == auth.enterprise, UsageQuery.status == "queued")
            .order_by(UsageQuery.id)
            .limit(1)
        ).first()
        return (row.id, row.session_digest) if row else None


async def _fail(auth: Authentication, query_id: int, reason: str) -> None:
    # 即使原会话已失效也须收尾。取消与成功提交相遇时，不能改写已提交的结果。
    def fail(db: Session) -> None:
        db.execute(
            _failure(reason).where(
                UsageQuery.enterprise_id == auth.enterprise,
                UsageQuery.id == query_id,
                UsageQuery.status.in_(("queued", "running")),
            )
        )

    while True:
        try:
            await finish(submit_write(auth.directory.engine, fail))
            return
        except SQLAlchemyError:
            # 只重试本地收尾，不能重发远程读取。关停时由下次启动恢复。
            worker = asyncio.current_task()
            if worker and worker.cancelling():
                raise asyncio.CancelledError from None
            logger.warning("用量任务收尾暂时不可用，稍后重试")
            await asyncio.sleep(1)


async def _execute(auth: Authentication, query_id: int, session_digest: str | None) -> None:
    try:
        if not session_digest or not auth.directory.client.profile.e1_details:
            raise collector.CollectionError("采集配置已变化，请重新查询")
        plan = await auth.run_with_session(
            session_digest, "P2", lambda ctx: collector.claim(ctx, query_id)
        )
        result = await collector.collect_plan(
            plan, auth.directory.client, clock=auth.directory.clock
        )
        await auth.run_with_session(session_digest, "P2", lambda ctx: collector.commit(ctx, result))
        return
    except asyncio.CancelledError:
        await _fail(auth, query_id, INTERRUPTED)
        worker = asyncio.current_task()
        if worker and worker.cancelling():
            raise
        return
    except Denied:
        reason = "发起会话已失效或查询范围已变化，请重新查询"
    except collector.CollectionError as error:
        reason = str(error)
    except Exception:
        reason = "用量采集失败，请重新查询"
    await _fail(auth, query_id, reason)


async def _worker(auth: Authentication) -> None:
    while True:
        auth.usage_ready.clear()
        try:
            job = await finish(asyncio.create_task(asyncio.to_thread(_next, auth)))
            if job is None:
                await auth.usage_ready.wait()
            else:
                await _execute(auth, *job)
        except SQLAlchemyError:
            logger.warning("用量任务状态暂时不可用，稍后重试")
            await asyncio.sleep(1)


@asynccontextmanager
async def running(auth: Authentication) -> AsyncIterator[None]:
    worker = asyncio.create_task(_worker(auth))
    try:
        yield
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
