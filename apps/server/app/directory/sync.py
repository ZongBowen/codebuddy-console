import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Engine

from app.core.transactions import finish, submit_write
from app.directory import store
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError


def _now() -> datetime:
    return datetime.now(UTC)


class DirectorySync:
    """每个企业共享一个同步服务。同一时刻的调用等待同一轮发布。"""

    def __init__(
        self, engine: Engine, client: CodeBuddyClient, *, clock: Callable[[], datetime] = _now
    ) -> None:
        self.engine = engine
        self._client = client
        self.clock = clock
        self._active: asyncio.Task[int] | None = None
        self._waiters = 0

    @property
    def enterprise_id(self) -> str:
        return self._client.enterprise_id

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
                await finish(current)
        finally:
            # 收尾期间可能已有新一轮开始。
            if self._active is current:
                self._active = None

    async def _read_all(self, run_id: int) -> None:
        seen: set[UUID] = set()
        page_num = 1
        while True:
            page, request_id = await self._client.members(page_num)
            for item in page.items:
                if item.user_id in seen:
                    raise CodeBuddyError("重复的成员 UUID", request_id)
                seen.add(item.user_id)
            await finish(submit_write(self.engine, store.stage, run_id, page, request_id))
            if len(seen) == page.total_count:
                return
            page_num += 1

    async def _sync(self) -> int:
        retried = False
        while True:
            started = submit_write(self.engine, store.start, self._client.enterprise_id)
            try:
                run_id = await finish(started)
            except asyncio.CancelledError:
                # 即使在创建期间取消，线程仍有可能成功提交，需要取回轮次 ID。
                if not started.cancelled() and started.exception() is None:
                    await finish(
                        submit_write(self.engine, store.fail, started.result(), "同步中断")
                    )
                raise
            rechecking = False
            try:
                await self._read_all(run_id)
                if not await finish(submit_write(self.engine, store.publish, run_id, self.clock())):
                    rechecking = True
                    await self._read_all(run_id)
                    await finish(submit_write(self.engine, store.publish, run_id, self.clock()))
                return run_id
            except CodeBuddyError as exc:
                await finish(
                    submit_write(self.engine, store.fail, run_id, str(exc), exc.request_id)
                )
                if rechecking or retried or exc.retry_after is None:
                    raise
                retried = True
                await asyncio.sleep(exc.retry_after)
            except Exception, asyncio.CancelledError:
                await finish(submit_write(self.engine, store.fail, run_id, "同步中断"))
                raise
