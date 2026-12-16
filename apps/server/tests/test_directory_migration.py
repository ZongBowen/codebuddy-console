import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, event

from app.core.database import ALEMBIC_INI


@pytest.mark.parametrize("interrupt_at", ["CREATE TABLE members", "UPDATE alembic_version"])
def test_interrupted_upgrade_rolls_back_and_retries(data_dir: Path, interrupt_at: str) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0001")

    def interrupt(_connection: object, _cursor: object, statement: str, *_: object) -> None:
        if statement.strip().startswith(interrupt_at):
            raise RuntimeError("模拟迁移中断")

    event.listen(Engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="模拟迁移中断"):
            command.upgrade(config, "0002")
    finally:
        event.remove(Engine, "before_cursor_execute", interrupt)

    with closing(sqlite3.connect(data_dir / "console.sqlite3")) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0001",)]
        tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        assert tables == [("alembic_version",)]
    command.upgrade(config, "head")
    command.check(config)


def test_directory_upgrade_constraints_and_downgrade(data_dir: Path) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0001")
    command.upgrade(config, "0002")
    path = data_dir / "console.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        insert_run = """INSERT INTO directory_sync_runs (enterprise_id, status, scan, page_num)
                        VALUES ('demo', 'running', 1, 0)"""
        db.execute(insert_run)
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert_run)
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute("UPDATE directory_sync_runs SET status = 'published'")
        insert_item = """INSERT INTO directory_sync_items
                         (enterprise_id, run_id, scan, page_num, user_id, user_name, enabled)
                         VALUES (?, 1, 1, 1, 'sample', '测试', 1)"""
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert_item, ("other",))
        db.execute(insert_item, ("demo",))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert_item, ("demo",))
        insert_member = """INSERT INTO members
                           (enterprise_id, user_id, user_name, enabled, present, version)
                           VALUES (?, 'sample', '测试', 1, 1, 1)"""
        db.execute(insert_member, ("demo",))
        db.execute(insert_member, ("other",))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert_member, ("demo",))
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    command.downgrade(config, "0001")
    with closing(sqlite3.connect(path)) as db:
        tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        assert tables == [("alembic_version",)]
    command.upgrade(config, "head")
    command.check(config)
