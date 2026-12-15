import fcntl
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import ConnectionPoolEntry

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


class Base(DeclarativeBase):
    """业务模型共用的迁移元数据。"""


@contextmanager
def lock_directory(data_dir: Path) -> Iterator[None]:
    # 直接锁定目录，关闭描述符或进程退出时由 Linux 释放。
    fd = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("数据目录已被占用，请先停止其他实例或迁移进程") from exc
        yield
    finally:
        os.close(fd)


@contextmanager
def open_database(data_dir: Path, *, mode: Literal["ro", "rw", "rwc"] = "rw") -> Iterator[Engine]:
    """应用读写现有库，诊断只读，显式迁移才允许建库并初始化 WAL。"""
    # 先解析符号链接，再处理其后的 ..，让目录锁和 SQLite 使用同一实际路径。
    data_dir = data_dir.resolve()
    path = data_dir / "console.sqlite3"
    if mode == "rwc":
        data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not path.is_file():
        raise RuntimeError("数据库不存在，请先核对数据目录并执行 alembic upgrade head")

    with lock_directory(data_dir):
        url = URL.create("sqlite", database=path.as_uri(), query={"uri": "true", "mode": mode})
        engine = create_engine(url, connect_args={"timeout": 5.0}, hide_parameters=True)

        @event.listens_for(engine, "connect")
        def configure_sqlite(db: sqlite3.Connection, _: ConnectionPoolEntry) -> None:
            db.execute("PRAGMA foreign_keys = ON")
            if mode == "rwc":
                journal = db.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                if journal != "wal":
                    raise RuntimeError("无法启用 SQLite WAL 模式")

        try:
            yield engine
        finally:
            engine.dispose()


def check_database(engine: Engine) -> str:
    expected = ScriptDirectory.from_config(Config(ALEMBIC_INI)).get_current_head()
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_heads()
        if not expected or current != (expected,):
            raise RuntimeError(
                f"数据库迁移版本不匹配，期望 {expected}，实际 {current}，请核对部署版本和迁移"
            )
        if connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() != "wal":
            raise RuntimeError("数据库未启用 WAL，请检查迁移和本地磁盘配置")
    return expected
