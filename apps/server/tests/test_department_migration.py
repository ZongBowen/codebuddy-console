import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from app.core.database import ALEMBIC_INI


def test_upgrade_old_directory_and_restore(data_dir: Path, tmp_path: Path, head: str) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0005")
    path = data_dir / "console.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            INSERT INTO members (enterprise_id, user_id, user_name, enabled, present, version)
            VALUES ('demo', 'a', '在册', 1, 1, 3), ('other', 'b', '离开', 0, 0, 2);
            INSERT INTO accounts (enterprise_id,member_id,role,status,session_version,
                login_email,normalized_email)
            VALUES ('demo',1,'admin','pending_activation',1,'a@example.com','a@example.com');
        """)
    command.upgrade(config, "head")
    command.check(config)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        assert db.execute("SELECT version FROM members ORDER BY id").fetchall() == [(3,), (2,)]
        assert db.execute("SELECT member_id FROM accounts").fetchall() == [(1,)]
        rows = db.execute("""SELECT enterprise_id, member_id, department_id,valid_to
            FROM department_assignments ORDER BY member_id""").fetchall()
        assert rows == [("demo", 1, None, None), ("other", 2, None, None)]
        (start,) = db.execute("SELECT DISTINCT valid_from FROM department_assignments").fetchone()
        assert datetime.fromisoformat(start).tzinfo == UTC and len(start) == 32
        insert = """INSERT INTO department_assignments (enterprise_id,member_id,valid_from)
            VALUES ('demo',?,?)"""
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(insert, (1, start))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert, (2, start))
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute("UPDATE department_assignments SET valid_to=valid_from")
        create = """INSERT INTO departments (enterprise_id,name,normalized_name,version)
            VALUES (?, '甲处','甲处',1)"""
        db.execute(create, ("demo",))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(create, ("demo",))
        db.execute(create, ("other",))
        change = """UPDATE department_assignments SET department_id=?,department_name='甲处'
            WHERE member_id=1"""
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(change, (2,))
        db.execute(change, (1,))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("DELETE FROM departments WHERE id=1")
        db.commit()
        with closing(sqlite3.connect(tmp_path / "恢复.sqlite3")) as copy:
            db.backup(copy)
            assert copy.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert not copy.execute("PRAGMA foreign_key_check").fetchall()
            assert copy.execute("SELECT version_num FROM alembic_version").fetchone() == (head,)
            assert copy.execute("""SELECT department_id, valid_from FROM department_assignments
                WHERE member_id=1 AND valid_to IS NULL""").fetchone() == (1, start)
            with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
                copy.execute(insert, (1, start))
    command.downgrade(config, "0005")
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'department%'"
        ).fetchall()
        assert db.execute("SELECT member_id FROM accounts").fetchall() == [(1,)]
    command.upgrade(config, "head")
    command.check(config)


def test_offline_upgrade_sql() -> None:
    sql = StringIO()
    command.upgrade(Config(ALEMBIC_INI, output_buffer=sql), "head", sql=True)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(sql.getvalue())
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert (
            db.execute("SELECT sql FROM sqlite_master WHERE name='uq_assignment_open'")
            .fetchone()[0]
            .endswith("WHERE valid_to IS NULL")
        )


def test_upgrade_preserves_account_references_and_rejects_lossy_downgrade(data_dir: Path) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0006")
    path = data_dir / "console.sqlite3"
    tables = (
        "accounts",
        "account_email_events",
        "sessions",
        "account_tokens",
        "account_events",
        "department_assignments",
        "department_events",
    )
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA foreign_keys = ON;
            INSERT INTO directory_sync_runs (enterprise_id,status,scan,page_num,sampled_at)
                VALUES ('test','published',1,1,'2026-12-17T00:00:00.000000+00:00');
            INSERT INTO members (enterprise_id,user_id,user_name,enabled,present,version)
                VALUES ('test','demo','成员',1,1,2);
            INSERT INTO accounts (enterprise_id,member_id,role,status,password_hash,
                session_version,login_email,normalized_email)
                VALUES ('test',1,'admin','active','模拟哈希',2,'a@example.com','a@example.com');
            INSERT INTO account_email_events (enterprise_id,account_id,actor_id,run_id,kind,
                recorded_at,login_email,normalized_email)
                VALUES ('test',1,1,1,'opened','a','a@example.com','a@example.com');
            INSERT INTO sessions (digest,enterprise_id,account_id,session_version,
                idle_until,expires_at) VALUES ('session','test',1,2,'a','b');
            INSERT INTO account_tokens (digest,enterprise_id,account_id,session_version,
                normalized_email,purpose,expires_at)
                VALUES ('digest','test',1,2,'a@example.com','reset','b');
            INSERT INTO account_events (enterprise_id,account_id,actor_id,run_id,kind,recorded_at)
                VALUES ('test',1,1,1,'issue_reset','a');
            INSERT INTO departments (enterprise_id,name,normalized_name,version)
                VALUES ('test','甲处','甲处',1);
            INSERT INTO department_assignments (enterprise_id,member_id,department_id,
                department_name,actor_id,valid_from) VALUES ('test',1,1,'甲处',1,'a');
            INSERT INTO department_events (enterprise_id,recorded_at,request_id,actor_id,
                actor_role,kind,member_id,department_id)
                VALUES ('test','a','req',1,'super_admin','assigned',1,1);
        """)
        before = {table: db.execute(f"SELECT * FROM {table}").fetchone() for table in tables}
    # 此处验证 0007 自身的降级保护，模型一致性由升级到 head 的用例检查。
    command.upgrade(config, "0007")
    with closing(sqlite3.connect(path)) as db, db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        for table in tables:
            expected = before[table] + ((None,) if table == "account_events" else ())
            assert db.execute(f"SELECT * FROM {table}").fetchall() == [expected]
        for sql in (
            "role=NULL",
            "role=NULL,status='disabled'",
            "role=NULL,status='pending_activation',password_hash=NULL",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(f"UPDATE accounts SET {sql}")
        db.execute("UPDATE accounts SET role=NULL,status='disabled',password_hash=NULL")
    with pytest.raises(IntegrityError, match="NOT NULL"):
        command.downgrade(config, "0006")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0007",)
        assert db.execute("SELECT role,status FROM accounts").fetchone() == (None, "disabled")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert (
            db.execute("SELECT * FROM department_events").fetchone() == before["department_events"]
        )
