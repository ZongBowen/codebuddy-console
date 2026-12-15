import asyncio
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Concatenate
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.directory import store
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError


def _now() -> datetime:
    return datetime.now(UTC)


async def _finish[T](future: asyncio.Future[T]) -> T:
    """先等在途工作退出，再向调用方传递取消。反复取消也不能提前释放目录锁。"""
    cancelled = None
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError as exc:
            cancelled = exc
    result = future.result()
    if cancelled is not None:
        raise cancelled
    return result


class DirectorySync:
    """每个企业共享一个同步服务。同一时刻的调用等待同一轮发布。"""

    def __init__(
        self, engine: Engine, client: CodeBuddyClient, *, clock: Callable[[], datetime] = _now
    ) -> None:
        self._engine = engine
        self._client = client
        self._clock = clock
        self._active: asyncio.Task[int] | None = None
        self._waiters = 0

    async def sync(self) -> int:
        # 上一轮已无人等待，正在取消和清理。新调用等它退出后再领取。
        while self._active is not None and not self._active.done() and self._waiters == 0:
            await asyncio.wait([self._active])
        if self._active is None or self._active.done():
            self._active = asyncio.create_task(self._sync())
            self._waiters = 0
        current = self._active
        self._waiters += 1
        try:
            return await asyncio.shield(current)
        finally:
            await self._leave(current)

    async def _leave(self, current: asyncio.Task[int]) -> None:
        if self._active is not current:
            return
        self._waiters -= 1
        if self._waiters:
            return
        try:
            if not current.done():
                current.cancel()
                await _finish(current)
        finally:
            # 收尾期间可能已有新一轮开始。
            if self._active is current:
                self._active = None

    def _submit[T, **P](
        self, step: Callable[Concatenate[Session, P], T], *args: P.args, **kwargs: P.kwargs
    ) -> asyncio.Future[T]:
        def execute() -> T:
            with Session(self._engine) as session, session.begin():
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                return step(session, *args, **kwargs)

        def write() -> T:
            try:
                return execute()
            except OperationalError as exc:
                if getattr(exc.orig, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise
                # 重新开事务并校验轮次，不能因此重发远端请求。
                return execute()

        return asyncio.get_running_loop().run_in_executor(None, write)

    async def _read_all(self, run_id: int) -> None:
        seen: set[UUID] = set()
        page_num = 1
        while True:
            page, request_id = await self._client.members(page_num)
            for item in page.items:
                if item.user_id in seen:
                    raise CodeBuddyError("重复的成员 UUID", request_id)
                seen.add(item.user_id)
            await _finish(self._submit(store.stage, run_id, page, request_id))
            if len(seen) == page.total_count:
                return
            page_num += 1

    async def _sync(self) -> int:
        retried = False
        while True:
            started = self._submit(store.start, self._client.enterprise_id)
            try:
                run_id = await _finish(started)
            except asyncio.CancelledError:
                # 即使在创建期间取消，线程仍有可能成功提交，需要取回轮次 ID。
                await _finish(self._submit(store.fail, started.result(), "同步中断"))
                raise
            rechecking = False
            try:
                await self._read_all(run_id)
                if not await _finish(self._submit(store.publish, run_id, self._clock())):
                    rechecking = True
                    await self._read_all(run_id)
                    await _finish(self._submit(store.publish, run_id, self._clock()))
                return run_id
            except CodeBuddyError as exc:
                await _finish(self._submit(store.fail, run_id, str(exc), exc.request_id))
                if rechecking or retried or exc.retry_after is None:
                    raise
                retried = True
                await asyncio.sleep(exc.retry_after)
            except Exception, asyncio.CancelledError:
                await _finish(self._submit(store.fail, run_id, "同步中断"))
                raise
