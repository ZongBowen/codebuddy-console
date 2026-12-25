"""M2-01 升级、离开证据回填和查询名单隔离。"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.core.database import ALEMBIC_INI


def test_upgrade_0007_and_enterprise_boundaries(data_dir: Path) -> None:
    config = Config(ALEMBIC_INI)
    path = data_dir / "console.sqlite3"
    command.upgrade(config, "0007")
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO members (enterprise_id,user_id,user_name,present,enabled,version)
                VALUES ('a','u1','主管',1,1,1), ('a','u2','离开',0,1,2),
                       ('a','u3','待分配离开',0,1,2), ('b','u1','其他企业',0,1,2);
            INSERT INTO directory_sync_runs (enterprise_id,status,scan,page_num,sampled_at)
                VALUES ('a','published',2,1,'2026-12-06T00:00:00.000000+00:00');
            INSERT INTO department_events (enterprise_id,member_id,kind,request_id,recorded_at)
                VALUES ('a',2,'departed','directory:1','2026-12-04T00:00:00.000000+00:00');
            INSERT INTO accounts (enterprise_id,member_id,role,status,session_version,
                                  login_email,normalized_email)
                VALUES ('a',1,'super_admin','pending_activation',1,'a@example.com','a@example.com');
        """)
    command.upgrade(config, "head")
    command.check(config)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("""SELECT member_id, departed_at FROM member_departures
            ORDER BY member_id""").fetchall() == [
            (2, "2026-12-04T00:00:00.000000+00:00"),
            (3, "2026-12-06T00:00:00.000000+00:00"),
            (4, None),
        ]
        assert db.execute("""SELECT count(*) FROM sqlite_master WHERE type='index'
            AND name IN ('ix_member_departures','ix_quota_cycles_start')""").fetchone() == (2,)
        db.execute("""INSERT INTO usage_queries
            (enterprise_id,actor_id,unassigned,start_at,actual_end,end_exclusive,created_at,time_zone)
            VALUES ('a',1,0,'2026-12-01','2026-12-02','2026-12-03','2026-12-02','Asia/Shanghai')""")
        insert = """INSERT INTO usage_query_targets
            (enterprise_id,query_id,member_id,user_id,name,unknown_joined_at,present,member_version)
            VALUES (?,1,?,?,'同名',1,0,2)"""
        db.execute(insert, ("a", 2, "u2"))
        for args in (("a", 4, "u1"), ("b", 4, "u1")):
            with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
                db.execute(insert, args)
        for args in (("a", 2, "u3"), ("a", 3, "u2")):
            with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
                db.execute(insert, args)
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute("UPDATE usage_queries SET actual_end=start_at")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute("UPDATE usage_queries SET status='invalid'")
    command.downgrade(config, "0007")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM members").fetchone() == (4,)
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'usage_%'").fetchall()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_upgrade_preserves_each_departure_before_rejoining(data_dir: Path) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.accounts.auth import Context
    from app.accounts.models import Account, LoginSession
    from app.core.database import open_database
    from app.directory.models import DirectorySyncRun, MemberDeparture
    from app.usage.schemas import CustomQuery
    from app.usage.service import create

    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0007")
    with closing(sqlite3.connect(data_dir / "console.sqlite3")) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO members (enterprise_id,user_id,user_name,present,enabled,version,joined_at)
                VALUES ('a','u1','已回归',1,1,5,'2026-12-10T00:00:00.000000+00:00'),
                       ('a','u2','再次离开',0,1,4,'2026-12-03T00:00:00.000000+00:00'),
                       ('a','u3','从待分配离开',0,1,4,'2026-12-08T00:00:00.000000+00:00');
            INSERT INTO directory_sync_runs (enterprise_id,status,scan,page_num,sampled_at)
                VALUES ('a','published',2,1,'2026-12-12T00:00:00.000000+00:00');
            INSERT INTO department_assignments (enterprise_id,member_id,valid_from)
                SELECT enterprise_id,id,'2026-12-01T00:00:00.000000+00:00' FROM members;
            INSERT INTO department_events (enterprise_id,member_id,kind,request_id,recorded_at)
                SELECT enterprise_id,id,'departed','directory:1','2026-12-02T00:00:00.000000+00:00'
                FROM members;
            INSERT INTO department_events (enterprise_id,member_id,kind,request_id,recorded_at)
                SELECT enterprise_id,id,'departed','directory:2','2026-12-05T00:00:00.000000+00:00'
                FROM members WHERE id IN (1,2);
            INSERT INTO accounts (enterprise_id,member_id,role,status,session_version,
                                  login_email,normalized_email)
                VALUES ('a',1,'super_admin','pending_activation',1,'a@example.com','a@example.com');
        """)
    command.upgrade(config, "head")
    with open_database(data_dir) as engine, Session(engine) as db:
        ctx = Context(
            db,
            datetime(2026, 12, 12, tzinfo=UTC),
            LoginSession(),
            db.get_one(DirectorySyncRun, 1),
            db.get_one(Account, 1),
            None,
        )
        scope = create(
            ctx, CustomQuery(startAt="2026-12-04T00:00Z", endExclusive="2026-12-05T00:00Z"), None
        )
        assert [(t.memberId, t.unknownJoinedAt) for t in scope.targets] == [(1, True), (2, False)]
        gap = create(
            ctx, CustomQuery(startAt="2026-12-05T00:00Z", endExclusive="2026-12-10T00:00Z"), None
        )
        assert [t.memberId for t in gap.targets] == [3]
        rows = db.scalars(
            select(MemberDeparture).order_by(MemberDeparture.member_id, MemberDeparture.departed_at)
        )
        assert [
            (r.member_id, r.joined_at and r.joined_at[:10], r.departed_at and r.departed_at[:10])
            for r in rows
        ] == [
            (1, None, "2026-12-02"),
            (1, None, "2026-12-05"),
            (2, None, "2026-12-02"),
            (2, "2026-12-03", "2026-12-05"),
            (3, None, "2026-12-02"),
            (3, "2026-12-08", "2026-12-12"),
        ]


def test_downgrade_0009_preserves_query_targets(data_dir: Path) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0008")
    with closing(sqlite3.connect(data_dir / "console.sqlite3")) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO members (enterprise_id,user_id,user_name,present,enabled,version)
                VALUES ('a','u1','成员',1,1,1);
            INSERT INTO directory_sync_runs (enterprise_id,status,scan,page_num,sampled_at)
                VALUES ('a','published',1,1,'2026-12-16T00:00:00.000000+00:00');
            INSERT INTO accounts (enterprise_id,member_id,role,status,session_version,
                                  login_email,normalized_email)
                VALUES ('a',1,'super_admin','pending_activation',1,'a@example.com','a@example.com');
            INSERT INTO usage_queries
                (enterprise_id,actor_id,unassigned,start_at,actual_end,end_exclusive,
                 created_at,time_zone)
                VALUES ('a',1,0,'2026-12-15T00:00:00.000000+00:00',
                        '2026-12-16T00:00:00.000000+00:00',
                        '2026-12-16T00:00:00.000000+00:00',
                        '2026-12-16T01:00:00.000000+00:00','Asia/Shanghai');
            INSERT INTO usage_query_targets
                (enterprise_id,query_id,member_id,member_version,user_id,name,
                 unknown_joined_at,present)
                VALUES ('a',1,1,1,'u1','成员',0,1);
        """)
    command.upgrade(config, "head")
    with closing(sqlite3.connect(data_dir / "console.sqlite3")) as db:
        assert db.execute("SELECT status, session_digest FROM usage_queries").fetchall() == [
            ("scope_only", None)
        ]
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name='ix_usage_query_queue'"
        ).fetchone()
    command.downgrade(config, "0008")
    with closing(sqlite3.connect(data_dir / "console.sqlite3")) as db:
        assert db.execute(
            "SELECT enterprise_id,query_id,member_id,user_id,name FROM usage_query_targets"
        ).fetchall() == [("a", 1, 1, "u1", "成员")]
