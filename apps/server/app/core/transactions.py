"""在工作线程执行 SQLite 短写事务。"""

import asyncio
import sqlite3
from collections.abc import Callable
from threading import Event
from typing import Concatenate

from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session


async def finish[T](future: asyncio.Future[T], *, cancel_requested: Event | None = None) -> T:
    """先等在途工作退出，再向调用方传递取消。反复取消也不能提前释放目录锁。"""
    cancelled = None
    while not future.done():
        try:
            # wait 等待完成但不转发工作线程异常，避免它覆盖已收到的取消。
            await asyncio.wait([future])
        except asyncio.CancelledError as exc:
            if cancel_requested is not None:
                cancel_requested.set()
            cancelled = exc
    if cancelled is not None:
        if not future.cancelled():
            future.exception()  # 取走异常，不能再据此启动重试或同步。
        raise cancelled
    return future.result()


def submit_write[T, **P](
    engine: Engine, step: Callable[Concatenate[Session, P], T], *args: P.args, **kwargs: P.kwargs
) -> asyncio.Future[T]:
    def execute() -> T:
        with Session(engine) as session, session.begin():
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            return step(session, *args, **kwargs)

    def write() -> T:
        try:
            return execute()
        except OperationalError as exc:
            if getattr(exc.orig, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                raise
            # 重新开事务并执行本地校验，不能因此重发远端请求。
            return execute()

    return asyncio.get_running_loop().run_in_executor(None, write)


async def cancellable_write[T, **P](
    engine: Engine, step: Callable[Concatenate[Session, P], T], *args: P.args, **kwargs: P.kwargs
) -> T:
    """拿到写锁后和交还事务提交前检查取消。已进入提交的事务仍须等待收尾。"""
    cancel_requested = Event()

    def execute(session: Session) -> T:
        if cancel_requested.is_set():
            raise asyncio.CancelledError
        result = step(session, *args, **kwargs)
        if cancel_requested.is_set():
            raise asyncio.CancelledError
        return result

    return await finish(submit_write(engine, execute), cancel_requested=cancel_requested)
