import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, event

from app.core.database import ALEMBIC_INI, check_database, open_database


def test_upgrade_preserves_directory_and_downgrade(data_dir: Path) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0002")
    path = data_dir / "console.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""INSERT INTO members
            (enterprise_id, user_id, user_name, enabled, present, version)
            VALUES ('demo', '00000000-0000-0000-0000-000000000001', '同名', 1, 1, 3)""")
        before = db.execute("SELECT * FROM members").fetchall()
    command.upgrade(config, "0003")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM members").fetchall() == before
        assert db.execute("SELECT * FROM accounts").fetchall() == []
        assert db.execute("SELECT * FROM account_email_events").fetchall() == []
    command.downgrade(config, "0002")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM members").fetchall() == before
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'account%'"
        ).fetchall()
    command.upgrade(config, "head")
    command.check(config)


def test_constraints_and_restore(migrated_dir: Path, tmp_path: Path, head: str) -> None:
    restored = tmp_path / "恢复"
    restored.mkdir()
    with closing(sqlite3.connect(migrated_dir / "console.sqlite3")) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            """INSERT INTO members
            (enterprise_id, user_id, user_name, enabled, present, version)
            VALUES (?, ?, '同名', 1, 1, 1)""",
            [("demo", "a"), ("demo", "b"), ("other", "a")],
        )
        db.execute("""INSERT INTO directory_sync_runs
            (enterprise_id, status, scan, page_num, total_count, sampled_at)
            VALUES ('demo', 'published', 1, 1, 2, '2026-12-16T01:30:00.000000+00:00')""")
        insert = """INSERT INTO accounts
            (enterprise_id, member_id, role, status, session_version, login_email, normalized_email)
            VALUES (?, ?, 'super_admin', 'pending_activation', 1, ?, ?)"""
        email = "owner@example.com"
        new = "other@example.com"
        db.execute(insert, ("demo", 1, email, email))
        db.execute(insert, ("other", 3, email, email))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, ("demo", 1, new, new))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, ("demo", 2, email, email))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert, ("demo", 3, new, new))
        for change in (
            "role='member'",
            "status='active'",
            "normalized_email=' '",
            "session_version=0",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(f"UPDATE accounts SET {change}")
        event = """INSERT INTO account_email_events
            (enterprise_id, account_id, actor_id, run_id, kind, recorded_at,
             login_email, normalized_email)
            VALUES ('demo', ?, ?, 1, ?, '2026-12-16T01:30:00.000000+00:00', ?, ?)"""
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(event, (1, 2, "opened", email, email))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(event, (2, None, "bootstrap", email, email))
        db.execute(event, (1, None, "bootstrap", email, email))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("DELETE FROM accounts WHERE id=1")
        db.commit()
        with closing(sqlite3.connect(restored / "console.sqlite3")) as copy:
            db.backup(copy)

    with open_database(restored) as engine, engine.connect() as conn:
        assert check_database(engine) == head
        assert conn.exec_driver_sql("PRAGMA integrity_check").all() == [("ok",)]
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.exec_driver_sql("""SELECT a.role, a.status, e.kind, e.normalized_email
            FROM accounts a JOIN account_email_events e ON a.id = e.account_id""").all() == [
            ("super_admin", "pending_activation", "bootstrap", email)
        ]


def seed_prototype(data_dir: Path) -> Path:
    command.upgrade(Config(ALEMBIC_INI), "0003")
    path = data_dir / "console.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("""
            INSERT INTO members
                (id, enterprise_id, user_id, user_name, email, enabled, present, version)
            VALUES
                (11, 'demo', 'a', '同名', 'changed@example.com', 1, 1, 3),
                (22, 'demo', 'b', '同名', NULL, 1, 1, 1),
                (33, 'demo', 'c', '同名', 'unused@example.com', 1, 1, 1);
            INSERT INTO directory_sync_runs
                (enterprise_id, status, scan, page_num, total_count, sampled_at)
            VALUES ('demo', 'published', 1, 1, 3, '2026-12-14T01:30:00.000000+00:00'),
                   ('demo', 'running', 1, 1, 3, NULL);
            INSERT INTO directory_sync_items
                (enterprise_id, run_id, scan, page_num, user_id, user_name, email, enabled)
            VALUES ('demo', 2, 1, 1, 'a', '同名', 'staged@example.com', 1);
            INSERT INTO accounts
                (id, enterprise_id, member_id, role, status, session_version, password_hash,
                 login_email, normalized_email, email_source, email_review_required)
            VALUES
                (7, 'demo', 11, 'super_admin', 'active', 4, '模拟哈希',
                 ' Owner@Example.com ', 'owner@example.com', 'directory', 1),
                (9, 'demo', 22, 'admin', 'disabled', 2, NULL,
                 'local@example.com', 'local@example.com', 'manual', 0);
            INSERT INTO account_email_events
                (id, enterprise_id, account_id, actor_id, run_id, kind, recorded_at,
                 login_email, normalized_email, email_source, directory_email)
            VALUES
                (4, 'demo', 7, NULL, 1, 'bootstrap', '2026-12-14T01:30:00.000000+00:00',
                 ' Owner@Example.com ', 'owner@example.com', 'directory', 'Owner@Example.com'),
                (6, 'demo', 9, 7, 1, 'opened', '2026-12-14T01:35:00.000000+00:00',
                 'local@example.com', 'local@example.com', 'manual', NULL),
                (8, 'demo', 7, NULL, 1, 'source_changed', '2026-12-14T01:40:00.000000+00:00',
                 ' Owner@Example.com ', 'owner@example.com', 'directory', 'changed@example.com');
        """)
    return path


def account_snapshot(path: Path) -> list[list[tuple]]:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        return [
            db.execute(f"SELECT {fields} FROM {table} ORDER BY id").fetchall()
            for table, fields in [
                ("members", "id, enterprise_id, user_id, user_name, enabled, present, version"),
                ("directory_sync_items", "id, enterprise_id, run_id, user_id, scan, page_num"),
                (
                    "accounts",
                    "id, enterprise_id, member_id, role, status, session_version, "
                    "password_hash, login_email, normalized_email",
                ),
                (
                    "account_email_events",
                    "id, enterprise_id, account_id, actor_id, run_id, "
                    "kind, recorded_at, login_email, normalized_email",
                ),
            ]
        ]


def test_prototype_upgrade_preserves_bindings_and_history(data_dir: Path, tmp_path: Path) -> None:
    config = Config(ALEMBIC_INI)
    path = seed_prototype(data_dir)
    before = account_snapshot(path)
    command.upgrade(config, "head")
    assert account_snapshot(path) == before
    with closing(sqlite3.connect(path)) as db, closing(sqlite3.connect(tmp_path / "copy")) as copy:
        for table in ("members", "directory_sync_items", "accounts", "account_email_events"):
            fields = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            assert fields.isdisjoint(
                {"email", "email_source", "email_review_required", "directory_email"}
            )
        db.backup(copy)
    assert account_snapshot(tmp_path / "copy") == before

    command.downgrade(config, "0003")
    assert account_snapshot(path) == before
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(email) FROM members").fetchone() == (0,)
        assert db.execute(
            "SELECT DISTINCT email_source, email_review_required FROM accounts"
        ).fetchall() == [("manual", 0)]
    command.upgrade(config, "head")
    assert account_snapshot(path) == before
    command.check(config)


def test_interrupted_rebuild_restores_prototype(data_dir: Path) -> None:
    config = Config(ALEMBIC_INI)
    path = seed_prototype(data_dir)
    before = account_snapshot(path)

    def interrupt(_connection: object, _cursor: object, statement: str, *_: object) -> None:
        if statement.startswith("UPDATE alembic_version"):
            raise RuntimeError("模拟迁移中断")

    event.listen(Engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="模拟迁移中断"):
            command.upgrade(config, "0004")
    finally:
        event.remove(Engine, "before_cursor_execute", interrupt)
    assert account_snapshot(path) == before
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0003",)
        assert db.execute("SELECT email FROM members WHERE id=11").fetchone() == (
            "changed@example.com",
        )
        assert db.execute("SELECT email_review_required FROM accounts WHERE id=7").fetchone() == (
            1,
        )
    command.upgrade(config, "head")
    assert account_snapshot(path) == before


def test_sessions_upgrade_and_enterprise_constraints(data_dir: Path, tmp_path: Path) -> None:
    config = Config(ALEMBIC_INI)
    path = seed_prototype(data_dir)
    command.upgrade(config, "0004")
    before = account_snapshot(path)
    command.upgrade(config, "0005")
    assert account_snapshot(path) == before
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        for table in ("sessions", "account_tokens", "account_events"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
        insert = """INSERT INTO sessions
            (digest,enterprise_id,account_id,session_version,idle_until,expires_at)
            VALUES ('digest',?,7,4,'a','b')"""
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert, ("other",))
        db.execute(insert, ("demo",))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, ("demo",))
        db.execute("""INSERT INTO account_tokens
            (digest,enterprise_id,account_id,session_version,normalized_email,purpose,expires_at)
            VALUES ('digest','demo',7,4,'owner@example.com','reset','b')""")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute("UPDATE account_tokens SET revoked_at='a',consumed_at='a'")
        db.execute("""INSERT INTO account_events
            (enterprise_id,account_id,actor_id,run_id,kind,recorded_at)
            VALUES ('demo',7,7,1,'issue_reset','a')""")
        db.commit()
        with closing(sqlite3.connect(tmp_path / "copy")) as copy:
            db.backup(copy)
            for table in ("sessions", "account_tokens", "account_events"):
                assert copy.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (1,)
    assert account_snapshot(tmp_path / "copy") == before
