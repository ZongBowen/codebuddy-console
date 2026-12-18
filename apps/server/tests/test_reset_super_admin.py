"""M1-02 / A02–A04、A20。模拟部署终端、两页目录与本地登录。"""

import asyncio
import logging
import sqlite3
import sys
import warnings
from contextlib import closing
from functools import partial
from getpass import GetPassWarning
from secrets import token_urlsafe
from uuid import UUID

import httpx
import pytest
from conftest import ADMIN, ORIGIN, OWNER, Browser, Directory
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts.auth import Authentication, verify
from app.accounts.deployment import deliver, reset_super_admin
from app.accounts.lifecycle import digest, issue, record
from app.accounts.models import Account, AccountEmailEvent, AccountEvent, AccountToken, LoginSession
from app.accounts.routes import COOKIE
from app.accounts.service import AccountError, bootstrap, require_directory
from app.core.database import open_database
from app.departments.models import Assignment
from app.directory.models import Member
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.enterprise import BASE_URL, enterprise_client
from scripts import bootstrap_admin, deliver_admin
from scripts import reset_super_admin as command

pytestmark = pytest.mark.anyio
NEW = "Next@example.com"


def account_state(directory: DirectorySync) -> dict[str, str]:
    # 仅比较各表摘要，避免断言失败时输出密码哈希或会话数据。
    with directory.engine.connect() as conn:
        return {
            table: digest(repr(conn.exec_driver_sql(f"SELECT * FROM {table} ORDER BY 1").all()))
            for table in (
                "accounts",
                "account_email_events",
                "account_events",
                "sessions",
                "account_tokens",
            )
        }


@pytest.mark.parametrize("email", [OWNER, NEW], ids=["same", "changed"])
async def test_reset_self(
    owner: Browser, remote: Directory, directory: DirectorySync, email: str
) -> None:
    old = await owner.link(1, "reset")
    cookie = digest(owner.http.cookies[COOKIE])
    remote.calls.clear()
    password = token_urlsafe()
    await reset_super_admin(directory, UUID(int=1), email, password, password)
    assert remote.calls == [1, 2]
    assert (await owner.http.get("me")).status_code == 401
    await owner.consume(old, reset=True, status=422)
    await owner.login(email, 401)
    owner.password = password
    if email != OWNER:
        await owner.login(OWNER, 401)
    await owner.login(email)
    assert (await owner.http.get("accounts")).status_code == 200
    with Session(directory.engine) as db:
        account = db.scalars(select(Account)).one()
        assert (account.id, account.status, account.session_version) == (1, "active", 3)
        # pytest 会展开断言表达式，先把敏感检查转成布尔值。
        is_argon2id = (account.password_hash or "").startswith("$argon2id$")
        assert is_argon2id
        assert db.get_one(LoginSession, cookie).revoked_at
        assert db.get_one(AccountToken, digest(old.split("=")[1])).revoked_at
        history = db.scalars(select(AccountEmailEvent.login_email).order_by(AccountEmailEvent.id))
        assert list(history) == ([OWNER] if email == OWNER else [OWNER, email])
        latest = db.scalar(select(AccountEvent.kind).order_by(AccountEvent.id.desc()).limit(1))
        assert latest == "reset_super_admin"


async def test_reset_password_unicode_limits(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    prefix = token_urlsafe(192)
    remote.calls.clear()
    for length in (11, 257):
        password = prefix[: length - 1] + "🔐"
        with pytest.raises(AccountError, match="12 至 256"):
            await reset_super_admin(directory, UUID(int=1), OWNER, password, password)
    assert not remote.calls

    for length in (12, 256):
        password = prefix[: length - 1] + "🔐"
        await reset_super_admin(directory, UUID(int=1), OWNER, password, password)
        owner.password = password
        await owner.login(OWNER)


async def test_replace_active_supervisor(
    owner: Browser, admin: Browser, directory: DirectorySync
) -> None:
    dept = (await owner.http.post("departments", json={"name": "甲处"})).json()["data"]["id"]
    move = {"departmentId": dept, "members": [{"memberId": 1, "version": 1}], "reason": "分配"}
    assert (await owner.http.post("department-assignments", json=move)).status_code == 200
    links = [await owner.link(aid, "reset") for aid in (1, 2)]
    sessions = [digest(b.http.cookies[COOKIE]) for b in (owner, admin)]
    password = token_urlsafe()
    await reset_super_admin(directory, UUID(int=2), f" {NEW} ", password, password)

    for browser, link in zip((owner, admin), links, strict=True):
        assert (await browser.http.get("me")).status_code == 401
        await browser.consume(link, reset=True, status=422)
    await owner.login(OWNER, 401)
    await admin.login(NEW, 401)
    admin.password = password
    await admin.login(ADMIN, 401)
    await admin.login(NEW.lower())
    assert (await admin.http.get("accounts")).status_code == 200

    with Session(directory.engine) as db:
        former, target = db.scalars(select(Account).order_by(Account.id)).all()
        assert (former.member_id, former.login_email, former.status) == (1, OWNER, "disabled")
        assert (target.member_id, target.login_email, target.status) == (2, NEW, "active")
        assert target.role == "super_admin"
        assert former.session_version == target.session_version == 3
        assert db.get_one(Member, 1).present and db.get_one(Member, 1).enabled
        assert list(
            db.scalars(
                select(Assignment.department_id)
                .where(Assignment.member_id == 1)
                .order_by(Assignment.id)
            )
        ) == [None, dept]
        assert all(db.get_one(LoginSession, key).revoked_at for key in sessions)
        assert all(
            db.get_one(AccountToken, digest(link.split("=")[1])).revoked_at for link in links
        )
        run_id = require_directory(db, directory).id
        events = db.scalars(select(AccountEvent).where(AccountEvent.run_id == run_id)).all()
        assert {(e.account_id, e.kind, e.actor_id) for e in events} == {
            (1, "recovery_superseded", None),
            (2, "reset_super_admin", None),
        }
        emails = db.scalars(select(AccountEmailEvent).order_by(AccountEmailEvent.id)).all()
        assert [(e.account_id, e.kind, e.login_email) for e in emails] == [
            (1, "bootstrap", OWNER),
            (2, "opened", ADMIN),
            (2, "recovered", NEW),
        ]
        assert emails[-1].run_id == run_id and emails[-1].actor_id is None


@pytest.mark.parametrize(
    "member,kind",
    [
        (2, "reset_super_admin"),
        (201, "reset_super_admin"),
        (2, "recovery_superseded"),
        (2, "recovered"),
    ],
)
async def test_audit_failure_rolls_back_both_accounts(
    owner: Browser, admin: Browser, directory: DirectorySync, member: int, kind: str
) -> None:
    await owner.link(1, "reset")
    await owner.link(2, "reset")
    before = account_state(directory)
    table = "account_email_events" if kind == "recovered" else "account_events"
    with directory.engine.begin() as conn:
        conn.exec_driver_sql(f"""CREATE TRIGGER interrupt BEFORE INSERT ON {table}
            WHEN NEW.kind='{kind}' BEGIN SELECT RAISE(ABORT, '模拟审计失败'); END""")
    password = token_urlsafe()
    with pytest.raises(IntegrityError, match="模拟审计失败"):
        await reset_super_admin(directory, UUID(int=member), NEW, password, password)
    assert account_state(directory) == before
    assert (await owner.http.get("accounts")).status_code == 200
    assert (await admin.http.get("accounts")).status_code == 403


async def test_complete_sync_required_and_revocation_survives_failure(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    await owner.link(1, "reset")
    before = account_state(directory)
    remote.rows[1]["enabled"] = False
    remote.failed_page = 2
    password = token_urlsafe()
    with pytest.raises(CodeBuddyError):
        await reset_super_admin(directory, UUID(int=201), NEW, password, password)
    assert account_state(directory) == before
    remote.failed_page = None
    with pytest.raises(AccountError, match="占用"):
        await reset_super_admin(directory, UUID(int=201), OWNER, password, password)
    assert (await owner.http.get("me")).status_code == 401
    with Session(directory.engine) as db:
        assert db.scalars(select(Account.status)).one() == "disabled"
        latest = db.scalar(select(AccountEvent.kind).order_by(AccountEvent.id.desc()).limit(1))
        assert latest == "directory_disabled"
    await reset_super_admin(directory, UUID(int=201), NEW, password, password)
    owner.password = password
    await owner.login(NEW)
    assert (await owner.http.get("me")).json()["data"]["userId"] == str(UUID(int=201))
    assert (await owner.http.get("accounts")).status_code == 200
    with Session(directory.engine) as db:
        new = db.get_one(Account, 2)
        assert (new.member_id, new.session_version, new.status) == (201, 1, "active")
        assert (
            db.scalars(
                select(AccountEmailEvent.kind).where(AccountEmailEvent.account_id == new.id)
            ).one()
            == "recovered"
        )


async def test_refuse_wrong_member_email_or_ambiguous_supervisor(
    owner: Browser, admin: Browser, directory: DirectorySync
) -> None:
    pending = await owner.open(NEW, 3, "super_admin")
    await owner.link(pending)
    await owner.link(1, "reset")
    before = account_state(directory)
    password = token_urlsafe()
    for member, email, reason in (
        (4, NEW, "禁用"),
        (999, ADMIN, "不在册"),
        (1, " ADMIN@example.com ", "占用"),
        (2, OWNER, "占用"),
        (201, NEW.lower(), "占用"),
    ):
        with pytest.raises(AccountError, match=reason):
            await reset_super_admin(directory, UUID(int=member), email, password, password)
    assert account_state(directory) == before

    assert (await owner.http.patch("accounts/2", json={"role": "super_admin"})).status_code == 200
    await admin.login(ADMIN)
    before = account_state(directory)
    with pytest.raises(AccountError, match="多名"):
        await reset_super_admin(directory, UUID(int=1), OWNER, password, password)
    assert account_state(directory) == before


async def test_stale_directory_rejected(
    owner: Browser, directory: DirectorySync, monkeypatch: pytest.MonkeyPatch
) -> None:
    sync = directory.sync

    async def superseded() -> int:
        run_id = await sync()
        await sync()
        return run_id

    monkeypatch.setattr(directory, "sync", superseded)
    before = account_state(directory)
    with pytest.raises(AccountError, match="目录已变化"):
        await reset_super_admin(directory, UUID(int=2), ADMIN, owner.password, owner.password)
    assert account_state(directory) == before


async def test_reset_scoped_to_initialized_enterprise(
    owner: Browser, directory: DirectorySync, remote: Directory
) -> None:
    link = await owner.link(1, "reset")
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        other = DirectorySync(
            directory.engine,
            CodeBuddyClient(http, "another", remote.token),
            clock=lambda: remote.now,
        )
        password = token_urlsafe()
        with pytest.raises(AccountError, match="尚未初始化"):
            await reset_super_admin(other, UUID(int=1), OWNER, password, password)
        await bootstrap(other, UUID(int=2), email=ADMIN)
        pending = await deliver(other, UUID(int=2), ADMIN, ORIGIN)
        await reset_super_admin(other, UUID(int=1), OWNER, password, password)
        guest = Browser(Authentication(other, ORIGIN))
        guest.password = password
        await guest.consume(pending, status=422)
        await guest.login(OWNER)
        assert (await guest.http.get("me")).json()["data"]["enterpriseId"] == "another"
        await guest.http.aclose()
    assert (await owner.http.get("accounts")).status_code == 200
    await owner.consume(link, reset=True)


async def test_legacy_candidate_replaced_but_p4_account_untouched(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    unrelated = await owner.open("colleague@example.com", 5, "super_admin")
    ordinary_link = await owner.link(unrelated)
    target = await owner.open(NEW, 3)
    activation = await owner.link(target)
    del remote.rows[1]
    run_id = await directory.sync()
    # 旧库遗留的接任账户，曾重发激活链接。
    with Session(directory.engine) as db, db.begin():
        candidate = Account(
            enterprise_id="demo",
            member_id=2,
            role="super_admin",
            status="pending_activation",
            session_version=1,
            login_email=ADMIN,
            normalized_email=ADMIN,
        )
        db.add(candidate)
        db.flush()
        record(db, candidate, "recover_super_admin", None, run_id, remote.now)
        old = issue(db, candidate, "activation", None, run_id, remote.now, ORIGIN)
    with pytest.raises(AccountError, match="首次激活"):
        await deliver(directory, UUID(int=5), "colleague@example.com", ORIGIN)
    password = token_urlsafe()
    before = account_state(directory)
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TRIGGER interrupt BEFORE INSERT ON account_events
            WHEN NEW.kind='reset_super_admin' BEGIN SELECT RAISE(ABORT, '模拟审计失败'); END""")
    with pytest.raises(IntegrityError, match="模拟审计失败"):
        await reset_super_admin(directory, UUID(int=3), NEW, password, password)
    assert account_state(directory) == before
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER interrupt")
    await reset_super_admin(directory, UUID(int=3), NEW, password, password)
    await owner.consume(old, status=422)
    await owner.consume(activation, status=422)
    owner.password = password
    await owner.login(NEW)
    assert (await owner.http.get("accounts")).status_code == 200
    with Session(directory.engine) as db:
        assert db.scalar(select(Account.status).where(Account.member_id == 2)) == "disabled"
        assert db.get_one(AccountToken, digest(old.split("=")[1])).revoked_at
        assert db.get_one(AccountToken, digest(activation.split("=")[1])).revoked_at
        assert db.get_one(Account, unrelated).status == "pending_activation"
        assert db.get_one(AccountToken, digest(ordinary_link.split("=")[1])).revoked_at is None


async def test_command_requires_hidden_input_and_never_prints_credentials(
    remote: Directory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    from argon2 import PasswordHasher

    config = remote.path.parent / "test.env"
    config.write_text(
        f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={remote.token.get_secret_value()}\n"
    )
    transport = httpx.MockTransport(remote)
    uid = UUID(int=1)
    assert await bootstrap_admin.run(config, uid, email=OWNER, transport=transport) == 0
    remote.calls.clear()
    monkeypatch.setattr(
        command, "enterprise_client", partial(enterprise_client, transport=transport)
    )
    monkeypatch.setattr(logging, "disable", lambda level: None)
    monkeypatch.setattr(sys, "argv", ["reset_super_admin", "--env-file", str(config)])
    password = token_urlsafe()
    other = token_urlsafe()
    monkeypatch.setenv("CODEBUDDY_PASSWORD", token_urlsafe())

    async def invoke(*fields: str) -> int:
        values = iter(fields)

        def read(prompt: str) -> str:
            assert "不回显" in prompt
            try:
                return next(values)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(command, "getpass", read)
        return await asyncio.to_thread(command.main)

    for fields in (
        ("",),
        ("invalid",),
        (str(uid), OWNER, password),
        (str(uid), "", password, password),
        (str(uid), "invalid", password, password),
        (str(uid), OWNER, password, other),
        (str(uid), OWNER, "", ""),
        (str(uid), OWNER, password[:11], password[:11]),
        (str(uid), OWNER, password * 7, password * 7),
    ):
        assert await invoke(*fields) == 1

    def echo(prompt: str) -> str:
        warnings.warn("无法关闭回显", GetPassWarning, stacklevel=2)
        pytest.fail("不得回退到可见输入")

    monkeypatch.setattr(command, "getpass", echo)
    assert await asyncio.to_thread(command.main) == 1
    assert not remote.calls

    # 目录锁被服务持有时不得请求上游。哈希计算时可独立取得 SQLite 写锁。
    with open_database(remote.path.parent):
        assert await invoke(str(uid), OWNER, password, password) == 1
    assert not remote.calls
    original = PasswordHasher.hash

    def checked_hash(self: PasswordHasher, value: str) -> str:
        with closing(sqlite3.connect(remote.path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
        return original(self, value)

    monkeypatch.setattr(PasswordHasher, "hash", checked_hash)
    assert await invoke(str(uid), OWNER, password, password) == 0
    assert await invoke(str(UUID(int=201)), NEW, other, other) == 0
    assert remote.calls == [1, 2, 1, 2]
    with closing(sqlite3.connect(remote.path)) as db:
        assert db.execute("SELECT count(*) FROM account_tokens").fetchone() == (0,)
        audit = str(db.execute("SELECT * FROM account_events").fetchall())
        assert db.execute("SELECT status FROM accounts ORDER BY id").fetchall() == [
            ("disabled",),
            ("active",),
        ]
        (encoded,) = db.execute(
            "SELECT password_hash FROM accounts WHERE status='active'"
        ).fetchone()
        # verify 捕获 Argon2 验密异常，断言失败时不展示哈希和密码参数。
        matched = verify(encoded, other)
        assert matched, "重设后的密码校验失败"
    out, err = capsys.readouterr()
    assert out.count("可用新凭据登录") == 2
    assert "支持隐藏输入" in out and "不一致" in out and "12 至 256" in out
    assert all(
        field not in out + err + caplog.text + audit
        for field in (
            password[:11],
            other,
            remote.token.get_secret_value(),
            str(uid),
            str(UUID(int=201)),
            OWNER,
            NEW,
            "#activation=",
            "#reset=",
            encoded,
        )
    )


async def test_reject_old_modes_and_credential_arguments(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = token_urlsafe()
    for module, extra in (
        (deliver_admin, ["reset"]),
        (deliver_admin, ["recover"]),
        (command, ["recover"]),
        (command, ["--password", secret]),
        (command, ["--email", OWNER]),
    ):
        monkeypatch.setattr(sys, "argv", [module.__name__, "--env-file", "test.env", *extra])
        with pytest.raises(SystemExit) as error:
            module.main()
        assert error.value.code == 2
    out, err = capsys.readouterr()
    assert all(value not in out + err for value in (secret, OWNER))
