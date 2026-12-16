"""R1 / P4，模拟上游只允许目录读取，测试库的激活状态由夹具提供。"""

import asyncio
import sqlite3
import sys
import threading
import warnings
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from getpass import GetPassWarning
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts.models import Account, AccountEmailEvent
from app.accounts.service import AccountError, Actor, bootstrap, open_account
from app.core.database import open_database
from app.directory.models import Member
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from scripts import bootstrap_admin
from scripts.bootstrap_admin import run
from scripts.enterprise import BASE_URL

pytestmark = pytest.mark.anyio


class Directory:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.now = datetime(2026, 12, 16, 1, 30, tzinfo=UTC)
        self.token = SecretStr(uuid4().hex)
        self.calls: list[int] = []
        self.failed_page: int | None = None
        self.rows: dict[int, dict[str, object]] = {
            i: {
                "userId": str(UUID(int=i)),
                "userName": "同名成员",
                "enabled": i != 4,
            }
            for i in range(1, 202)
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path.endswith("/openapi/members")
        assert request.headers["Authorization"] == f"Bearer {self.token.get_secret_value()}"
        with closing(sqlite3.connect(self.path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
        page = int(request.url.params["pageNum"])
        self.calls.append(page)
        if page == self.failed_page:
            return httpx.Response(403)
        data = {
            "pageNum": page,
            "pageSize": 200,
            "totalCount": len(self.rows),
            "items": list(self.rows.values())[(page - 1) * 200 : page * 200],
        }
        return httpx.Response(200, json={"code": 0, "data": data})


@pytest.fixture
def remote(migrated_dir: Path) -> Directory:
    return Directory(migrated_dir / "console.sqlite3")


@pytest.fixture
async def directory(migrated_dir: Path, remote: Directory) -> AsyncIterator[DirectorySync]:
    with open_database(migrated_dir) as engine:
        async with httpx.AsyncClient(
            base_url=BASE_URL, transport=httpx.MockTransport(remote)
        ) as http:
            client = CodeBuddyClient(http, "demo", remote.token)
            yield DirectorySync(engine, client, clock=lambda: remote.now)


@pytest.fixture
async def owner(directory: DirectorySync) -> Actor:
    return await activate_owner(directory)


async def activate_owner(directory: DirectorySync) -> Actor:
    account_id = await bootstrap(directory, UUID(int=1), email="  Owner@Example.com ")
    with Session(directory.engine) as session, session.begin():
        account = session.get_one(Account, account_id)
        account.status = "active"
        account.password_hash = "模拟哈希"
        return Actor(account_id, account.session_version)


def counts(directory: DirectorySync) -> tuple[int, int]:
    with directory.engine.connect() as conn:
        return (
            conn.exec_driver_sql("SELECT count(*) FROM accounts").scalar_one(),
            conn.exec_driver_sql("SELECT count(*) FROM account_email_events").scalar_one(),
        )


async def test_deployment_command(
    remote: Directory, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "test.env"
    config.write_text(
        f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={remote.token.get_secret_value()}\n"
        "email=override@example.com\n"
    )
    original = config.read_bytes()
    transport = httpx.MockTransport(remote)
    remote.failed_page = 2
    assert await run(config, UUID(int=1), email="owner@example.com", transport=transport) == 1
    remote.failed_page = None
    assert await run(config, UUID(int=3), email="", transport=transport) == 1
    assert await run(config, UUID(int=201), email="Local@Example.com", transport=transport) == 0
    assert await run(config, UUID(int=1), email="owner@example.com", transport=transport) == 1
    assert config.read_bytes() == original
    assert remote.calls == [1, 2] * 3
    output = capsys.readouterr().out
    assert "同步失败" in output and "登录邮箱缺失" in output and "等待激活" in output
    assert "不能重复初始化" in output
    for value in [remote.token.get_secret_value(), str(UUID(int=201)), "@", "同名成员"]:
        assert value not in output
    with closing(sqlite3.connect(remote.path)) as db:
        assert db.execute(
            """SELECT user_id, role, status, password_hash, login_email, normalized_email
               FROM accounts JOIN members ON accounts.member_id = members.id"""
        ).fetchall() == [
            (
                str(UUID(int=201)),
                "super_admin",
                "pending_activation",
                None,
                "Local@Example.com",
                "local@example.com",
            )
        ]


async def test_bootstrap_requires_current_complete_run(
    directory: DirectorySync, remote: Directory
) -> None:
    await directory.sync()
    remote.failed_page = 2
    with pytest.raises(CodeBuddyError):
        await bootstrap(directory, UUID(int=1), email="  Owner@Example.com ")
    assert counts(directory) == (0, 0)
    assert remote.calls == [1, 2, 1, 2]


@pytest.mark.parametrize("target", [4, 999])
async def test_bootstrap_rejects_unavailable_member(directory: DirectorySync, target: int) -> None:
    with pytest.raises(AccountError, match="在册且启用"):
        await bootstrap(directory, UUID(int=target), email="owner@example.com")
    assert counts(directory) == (0, 0)


@pytest.mark.parametrize("email", ["", "   ", "invalid-email", "person <name@example.com>"])
async def test_email_required_at_both_entries(
    directory: DirectorySync, remote: Directory, email: str
) -> None:
    # 即使目录中意外提供了有效邮箱，仍然不能用它代替本地输入。
    remote.rows[1]["email"] = "remote@example.com"
    remote.rows[2]["email"] = "another@example.com"
    with pytest.raises(AccountError, match="登录邮箱缺失或无效"):
        await bootstrap(directory, UUID(int=1), email=email)
    assert counts(directory) == (0, 0)
    actor = await activate_owner(directory)
    with pytest.raises(AccountError, match="登录邮箱缺失或无效"):
        await open_account(directory, actor=actor, user_id=UUID(int=2), role="admin", email=email)
    assert counts(directory) == (1, 1)


async def test_bootstrap_race_and_pending_denied(directory: DirectorySync) -> None:
    results = await asyncio.gather(
        bootstrap(directory, UUID(int=1), email="  Owner@Example.com "),
        bootstrap(directory, UUID(int=2), email="other@example.com"),
        return_exceptions=True,
    )
    assert sum(isinstance(r, int) for r in results) == 1, results
    assert sum(isinstance(r, AccountError) for r in results) == 1
    with pytest.raises(AccountError, match="有效超级管理员"):
        await open_account(
            directory,
            actor=Actor(1, 1),
            user_id=UUID(int=5),
            role="admin",
            email="admin@example.com",
        )
    with Session(directory.engine) as session, session.begin():
        session.get_one(Account, 1).status = "disabled"
    with pytest.raises(AccountError, match="不能重复初始化"):
        await bootstrap(directory, UUID(int=5), email="other@example.com")
    assert counts(directory) == (1, 1)


def test_cli_reads_both_fields_without_echo(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    uid = UUID(int=201)
    answers = iter([str(uid), "local@example.com"])
    monkeypatch.setattr(sys, "argv", ["bootstrap_admin", "--env-file", "test.env"])
    monkeypatch.setattr(bootstrap_admin, "getpass", lambda prompt: next(answers))
    monkeypatch.setattr(bootstrap_admin.logging, "disable", lambda level: None)

    async def capture(config: Path, user_id: UUID, *, email: str) -> int:
        assert (config, user_id, email) == (Path("test.env"), uid, "local@example.com")
        return 0

    monkeypatch.setattr(bootstrap_admin, "run", capture)
    assert bootstrap_admin.main() == 0
    out, err = capsys.readouterr()
    assert str(uid) not in out + err and "@" not in out + err

    def insecure_terminal(prompt: str) -> str:
        warnings.warn("无法关闭回显", GetPassWarning, stacklevel=2)
        pytest.fail("禁止回退到明文输入")

    monkeypatch.setattr(bootstrap_admin, "getpass", insecure_terminal)
    assert bootstrap_admin.main() == 1
    assert "隐藏输入" in capsys.readouterr().out


async def test_open_and_trace_emails(
    directory: DirectorySync, owner: Actor, remote: Directory
) -> None:
    for i in (4, 999):
        with pytest.raises(AccountError, match="在册且启用"):
            await open_account(
                directory, actor=owner, user_id=UUID(int=i), role="admin", email="admin@example.com"
            )
    with pytest.raises(AccountError, match="管理角色无效"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=2), role="member", email="invalid@example.com"
        )
    admin_id = await open_account(
        directory, actor=owner, user_id=UUID(int=2), role="admin", email="admin@example.com"
    )
    manual_id = await open_account(
        directory, actor=owner, user_id=UUID(int=3), role="super_admin", email=" New@Example.COM "
    )
    with pytest.raises(AccountError, match="已开通"):
        await open_account(
            directory,
            actor=owner,
            user_id=UUID(int=2),
            role="super_admin",
            email="other@example.com",
        )
    with pytest.raises(AccountError, match="已被占用"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=5), role="admin", email="new@example.com"
        )
    assert remote.calls == [1, 2]
    with Session(directory.engine) as session:
        accounts = list(session.scalars(select(Account).order_by(Account.id)))
        assert [a.role for a in accounts] == ["super_admin", "admin", "super_admin"]
        assert [a.id for a in accounts] == [owner.account_id, admin_id, manual_id]
        assert all(
            a.status == "pending_activation" and a.password_hash is None for a in accounts[1:]
        )
        events = list(session.scalars(select(AccountEmailEvent).order_by(AccountEmailEvent.id)))
        assert [(e.kind, e.actor_id, e.run_id) for e in events] == [
            ("bootstrap", None, 1),
            ("opened", owner.account_id, 1),
            ("opened", owner.account_id, 1),
        ]
        assert [(e.login_email, e.normalized_email) for e in events] == [
            ("Owner@Example.com", "owner@example.com"),
            ("admin@example.com", "admin@example.com"),
            ("New@Example.COM", "new@example.com"),
        ]
        assert [e.account_id for e in events] == [a.id for a in accounts]
        assert all(e.recorded_at == remote.now.isoformat(timespec="microseconds") for e in events)


async def test_disabled_account_reserves_email_and_left_member_is_rejected(
    directory: DirectorySync, owner: Actor, remote: Directory
) -> None:
    aid = await open_account(
        directory, actor=owner, user_id=UUID(int=2), role="admin", email="Reserved@example.com"
    )
    with Session(directory.engine) as session, session.begin():
        session.get_one(Account, aid).status = "disabled"
    del remote.rows[5]
    await directory.sync()
    with pytest.raises(AccountError, match="在册且启用"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=5), role="admin", email="left@example.com"
        )
    with pytest.raises(AccountError, match="已被占用"):
        await open_account(
            directory,
            actor=owner,
            user_id=UUID(int=3),
            role="admin",
            email="  RESERVED@example.COM ",
        )
    assert counts(directory) == (2, 2)


@pytest.mark.parametrize(
    "reason", ["admin", "disabled", "absent", "revoked", "old_session", "unknown"]
)
async def test_p4_rechecked_before_target_lookup(
    directory: DirectorySync, owner: Actor, remote: Directory, reason: str
) -> None:
    with Session(directory.engine) as session, session.begin():
        account = session.get_one(Account, owner.account_id)
        member = session.get_one(Member, account.member_id)
        match reason:
            case "admin":
                account.role = "admin"
            case "disabled":
                account.status = "disabled"
            case "absent":
                member.present = False
            case "revoked":
                member.enabled = False
            case "old_session":
                account.session_version += 1
            case "unknown":
                owner = Actor(999, 1)
    remote.now += timedelta(hours=1)
    with pytest.raises(AccountError, match="有效超级管理员"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=999), role="super_admin", email="bad"
        )
    assert counts(directory) == (1, 1)
    assert remote.calls == [1, 2]


async def test_enterprise_scope(directory: DirectorySync, owner: Actor, remote: Directory) -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        other = DirectorySync(
            directory.engine, CodeBuddyClient(http, "other", remote.token), clock=lambda: remote.now
        )
        await bootstrap(other, UUID(int=1), email="owner@example.com")
        with pytest.raises(AccountError, match="有效超级管理员"):
            await open_account(
                other, actor=owner, user_id=UUID(int=2), role="admin", email="admin@example.com"
            )
        assert counts(directory) == (2, 2)


async def test_stale_directory_fails_closed_then_rechecks(
    directory: DirectorySync, owner: Actor, remote: Directory
) -> None:
    remote.now += timedelta(minutes=16)
    remote.failed_page = 2
    with pytest.raises(CodeBuddyError):
        await open_account(
            directory, actor=owner, user_id=UUID(int=2), role="admin", email="admin@example.com"
        )
    remote.failed_page = None
    remote.rows[1]["enabled"] = False
    with pytest.raises(AccountError, match="有效超级管理员"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=2), role="admin", email="admin@example.com"
        )
    assert counts(directory) == (1, 1)
    assert remote.calls == [1, 2] * 3


@pytest.mark.parametrize("same_member", [True, False])
async def test_concurrent_open(directory: DirectorySync, owner: Actor, same_member: bool) -> None:
    results = await asyncio.gather(
        open_account(
            directory, actor=owner, user_id=UUID(int=2), role="admin", email="user@example.com"
        ),
        open_account(
            directory,
            actor=owner,
            user_id=UUID(int=2 if same_member else 3),
            role="admin",
            email="other@example.com" if same_member else " USER@example.com ",
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(r, int) for r in results) == 1, results
    assert sum(isinstance(r, AccountError) for r in results) == 1
    assert counts(directory) == (2, 2)


async def test_upstream_email_is_ignored(
    directory: DirectorySync, owner: Actor, remote: Directory
) -> None:
    await open_account(
        directory, actor=owner, user_id=UUID(int=201), role="admin", email="new@example.com"
    )

    def snapshot() -> tuple[list[tuple], ...]:
        with directory.engine.connect() as conn:
            return tuple(
                [tuple(row) for row in conn.exec_driver_sql(f"SELECT * FROM {table} ORDER BY id")]
                for table in ("members", "accounts", "account_email_events")
            )

    before = snapshot()
    assert len(before[0]) == 201 and len(before[1]) == len(before[2]) == 2
    for extra in ("different@example.com", {"unexpected": True}):
        for row in remote.rows.values():
            row["email"] = extra
        await directory.sync()
        assert snapshot() == before
    assert remote.calls == [1, 2] * 3


@pytest.mark.parametrize("initial", [True, False])
async def test_event_failure_rolls_back_account_only(
    directory: DirectorySync, remote: Directory, initial: bool
) -> None:
    actor = None if initial else await activate_owner(directory)
    before = counts(directory)
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TRIGGER interrupt_event BEFORE INSERT ON account_email_events
            BEGIN SELECT RAISE(ABORT, '模拟记录失败'); END""")
    with pytest.raises(IntegrityError, match="模拟记录失败"):
        if actor is None:
            await bootstrap(directory, UUID(int=1), email="owner@example.com")
        else:
            await open_account(
                directory, actor=actor, user_id=UUID(int=2), role="admin", email="admin@example.com"
            )
    assert counts(directory) == before
    remote.rows[1]["email"] = "changed@example.com"
    remote.rows[1]["userName"] = "更新姓名"
    await directory.sync()
    with Session(directory.engine) as session:
        member = session.scalars(select(Member).where(Member.user_id == str(UUID(int=1)))).one()
        assert member.user_name == "更新姓名" and member.version == 2
    assert counts(directory) == before


@pytest.mark.parametrize("departed", [False, True], ids=["disabled", "departed"])
async def test_rejoin_does_not_restore_p4(
    directory: DirectorySync, owner: Actor, remote: Directory, departed: bool
) -> None:
    pending = await open_account(
        directory, actor=owner, user_id=UUID(int=2), role="admin", email="two@example.com"
    )
    saved = remote.rows[1].copy()
    if departed:
        del remote.rows[1]
    else:
        remote.rows[1]["enabled"] = False
    remote.rows[2]["enabled"] = False
    await directory.sync()
    await directory.sync()  # 重复确认同一撤权不应再次递增版本。

    remote.rows[1] = saved
    remote.rows[2]["enabled"] = True
    await directory.sync()

    with pytest.raises(AccountError, match="有效超级管理员"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=3), role="admin", email="three@example.com"
        )
    with Session(directory.engine) as session, session.begin():
        for account_id in (owner.account_id, pending):
            account = session.get_one(Account, account_id)
            member = session.get_one(Member, account.member_id)
            assert member.enabled and member.present
            assert (account.status, account.session_version) == ("disabled", 2)
        # 夹具模拟复核后恢复，原身份仍因会话版本不匹配而无效。
        session.get_one(Account, owner.account_id).status = "active"
    with pytest.raises(AccountError, match="有效超级管理员"):
        await open_account(
            directory, actor=owner, user_id=UUID(int=3), role="admin", email="three@example.com"
        )
    assert counts(directory) == (2, 2)


async def test_revocation_requires_successful_publication(
    directory: DirectorySync, owner: Actor, remote: Directory
) -> None:
    remote.rows[1]["enabled"] = False
    remote.failed_page = 2
    with pytest.raises(CodeBuddyError):
        await directory.sync()
    remote.failed_page = None
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TRIGGER abort_publication BEFORE DELETE ON directory_sync_items
            WHEN (SELECT status FROM directory_sync_runs WHERE id = OLD.run_id) = 'published'
            BEGIN SELECT RAISE(ABORT, '模拟发布失败'); END
        """)
    with pytest.raises(IntegrityError, match="模拟发布失败"):
        await directory.sync()
    with Session(directory.engine) as session:
        account = session.get_one(Account, owner.account_id)
        assert (account.status, account.session_version) == ("active", owner.session_version)
        assert session.get_one(Member, account.member_id).enabled
    assert counts(directory) == (1, 1)


@pytest.mark.parametrize("expired", [True, False], ids=["expired", "fresh"])
async def test_cancel_open_waiting_for_write_lock(
    directory: DirectorySync, owner: Actor, remote: Directory, expired: bool
) -> None:
    if expired:
        remote.now += timedelta(minutes=16)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()

    def observe_begin(_conn: object, _cursor: object, statement: str, *_: object) -> None:
        if statement == "BEGIN IMMEDIATE":
            loop.call_soon_threadsafe(entered.set)

    # 第二个连接占住写锁。等工作线程实际尝试取锁后再取消，不依赖固定延时。
    with closing(sqlite3.connect(remote.path)) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        event.listen(directory.engine, "before_cursor_execute", observe_begin)
        try:
            task = asyncio.create_task(
                open_account(
                    directory,
                    actor=owner,
                    user_id=UUID(int=2),
                    role="admin",
                    email="two@example.com",
                )
            )
            await asyncio.wait_for(entered.wait(), timeout=3)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            event.remove(directory.engine, "before_cursor_execute", observe_begin)
    result = await asyncio.gather(task, return_exceptions=True)
    assert (remote.calls, counts(directory)) == ([1, 2], (1, 1))
    assert isinstance(result[0], asyncio.CancelledError)


@pytest.mark.parametrize("expired", [True, False], ids=["expired", "fresh"])
async def test_cancel_open_during_qualification_check(
    directory: DirectorySync, owner: Actor, remote: Directory, expired: bool
) -> None:
    # 线程已进入校验。取消后让它返回 DirectoryExpired 或继续到写入，均不能提交。
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def paused_clock() -> datetime:
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(timeout=5)
        return remote.now

    directory.clock = paused_clock
    if expired:
        remote.now += timedelta(minutes=16)
    task = asyncio.create_task(
        open_account(
            directory, actor=owner, user_id=UUID(int=2), role="admin", email="two@example.com"
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=3)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert remote.calls == [1, 2]
    assert counts(directory) == (1, 1)
