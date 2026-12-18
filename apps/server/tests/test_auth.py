"""R1 / A02–A04。HTTP 只向本地 ASGI 应用发送请求，目录使用模拟上游。"""

import asyncio
from datetime import timedelta
from secrets import token_urlsafe
from uuid import UUID

import httpx
import pytest
from conftest import ADMIN, ORIGIN, OWNER, Browser, Directory
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.auth import Authentication
from app.accounts.lifecycle import digest
from app.accounts.models import Account, AccountEmailEvent, AccountEvent, AccountToken, LoginSession
from app.accounts.routes import COOKIE
from app.accounts.service import AccountError, bootstrap
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.enterprise import BASE_URL
from scripts.deliver_admin import deliver

pytestmark = pytest.mark.anyio


async def test_csrf_p1_and_privacy(
    owner: Browser, admin: Browser, directory: DirectorySync
) -> None:
    http = admin.http
    assert (await http.get("me")).json()["data"]["email"] == ADMIN
    assert "P4" not in (await http.get("me")).json()["data"]["capabilities"]
    assert (await http.get("accounts")).status_code == 403
    for path, body in (
        ("accounts", {"email": OWNER, "memberId": 3, "role": "admin"}),
        ("accounts/1/reset", {"email": OWNER, "version": 2}),
        ("accounts/1/activation", {"email": OWNER, "version": 2}),
    ):
        assert (await http.post(path, json=body)).status_code == 403
    for body in ({"role": "super_admin"}, {"email": "x@example.com"}, {"action": "disable"}):
        assert (await http.patch("accounts/2", json=body)).status_code == 403
    for headers in (
        {"Origin": "https://other.example.com"},
        {"X-CSRF-Token": ""},
        {"X-CSRF-Token": owner.http.headers["X-CSRF-Token"]},
    ):
        assert (await http.post("auth/logout", headers=headers)).status_code == 403
    secret = token_urlsafe(18)
    data = {"currentPassword": admin.password, "password": secret}
    invalid = await http.post("me/change-password", json={**data, "accountId": 1})
    assert invalid.status_code == 422 and secret not in invalid.text
    assert (
        await http.post("me/change-password", json={**data, "currentPassword": secret})
    ).status_code == 422
    second = Browser(owner.auth)
    second.password = admin.password
    await second.login(ADMIN)
    cookie = http.cookies[COOKIE]
    assert (await http.post("me/change-password", json=data)).status_code == 200
    assert (await second.http.get("me")).status_code == 401
    with Session(directory.engine) as db:
        assert db.get_one(LoginSession, digest(cookie)).revoked_at
        assert (db.get_one(Account, 2).password_hash or "").startswith("$argon2id$")
    await admin.login(ADMIN, 401)
    admin.password = secret
    await admin.login(ADMIN)
    cookie = http.cookies[COOKIE]
    assert (await http.post("auth/logout")).status_code == 200
    assert (await http.get("me", headers={"Cookie": f"{COOKIE}={cookie}"})).status_code == 401
    assert (await http.get("accounts")).status_code == 401
    await second.http.aclose()


async def test_search_open_rebind_and_reactivate(
    owner: Browser, admin: Browser, directory: DirectorySync
) -> None:
    http = owner.http
    for term in ("同名", str(UUID(int=201))):
        page = await http.get("members", params={"q": term, "pageSize": 1, "sort": "name"})
        assert page.status_code == 200 and "email" not in page.text
        assert page.json()["meta"]["total"] == (201 if term == "同名" else 1)
    assert (await http.get("members?pageSize=101")).status_code == 422
    assert (await http.get("accounts?email=ADMIN")).json()["data"][0]["id"] == 2
    link = await owner.link(2, "reset")
    for invalid in ({}, {"email": " "}, {"email": "invalid"}, {"email": " OWNER@example.COM "}):
        assert (
            await http.post("accounts", json={**invalid, "role": "admin", "memberId": 3})
        ).status_code == 422
        assert (await http.patch("accounts/2", json=invalid)).status_code == 422
    assert (await admin.http.get("me")).json()["data"]["email"] == ADMIN
    info = {"token": link.split("=")[1], "purpose": "reset"}
    assert (await admin.http.post("auth/link", json=info)).json()["data"] == {"email": ADMIN}
    new = "new@example.com"
    assert (await http.patch("accounts/2", json={"email": new})).status_code == 200
    assert (await admin.http.get("me")).status_code == 401
    await admin.consume(link, reset=True, status=422)
    await admin.login(ADMIN, 401)
    await admin.login(new, 401)
    pending = await owner.link(2)
    assert (await http.patch("accounts/2", json={"email": ADMIN})).status_code == 200
    await admin.consume(pending, status=422)
    await admin.consume(await owner.link(2))
    await admin.login(ADMIN)
    with Session(directory.engine) as db:
        assert list(
            db.scalars(select(AccountEmailEvent.kind).where(AccountEmailEvent.account_id == 2))
        ) == ["opened", "rebound", "rebound"]


@pytest.mark.parametrize("purpose", ["reset", "activation"])
async def test_link_binding_expiry_and_concurrent_consumption(
    owner: Browser, remote: Directory, purpose: str
) -> None:
    aid = 1 if purpose == "reset" else await owner.open()
    subject = Browser(owner.auth)
    expired = await owner.link(aid, purpose)
    remote.now += timedelta(hours=24)
    await subject.consume(expired, reset=purpose == "reset", status=422)
    await owner.login(OWNER)
    old = await owner.link(aid, purpose)
    link = await owner.link(aid, purpose)
    await subject.consume(old, reset=purpose == "reset", status=422)
    await subject.consume(link, reset=purpose != "reset", status=422)
    path = "auth/reset-password" if purpose == "reset" else "auth/activate"
    payload = {"token": link.split("=")[1], "password": subject.password}
    response = await subject.http.post(path, json={**payload, "email": "other@example.com"})
    assert response.status_code == 422 and payload["token"] not in response.text

    async def consume() -> int:
        return (await subject.http.post(path, json=payload)).status_code

    assert sorted(await asyncio.gather(consume(), consume())) == [200, 422]
    assert await consume() == 422
    if purpose == "reset":
        assert (await owner.http.get("me")).status_code == 401
    await subject.login(OWNER if purpose == "reset" else ADMIN)
    await subject.http.aclose()


async def test_last_supervisor_and_restore(owner: Browser, admin: Browser) -> None:
    http = owner.http
    await owner.open("pending@example.com", 3, "super_admin")
    for body in ({"email": "other@example.com"}, {"action": "disable"}, {"role": "admin"}):
        assert (await http.patch("accounts/1", json=body)).status_code == 422
    assert (await http.patch("accounts/2", json={"role": "super_admin"})).status_code == 200
    assert (await admin.http.get("me")).status_code == 401
    await admin.login(ADMIN)
    assert (await admin.http.get("accounts")).status_code == 200
    assert (await http.patch("accounts/2", json={"role": "admin"})).status_code == 200
    assert (await admin.http.get("accounts")).status_code == 401
    await admin.login(ADMIN)
    old = await owner.link(2, "reset")
    assert (await http.patch("accounts/2", json={"action": "disable"})).status_code == 200
    assert (await admin.http.get("me")).status_code == 401
    await admin.consume(old, reset=True, status=422)
    assert (await http.patch("accounts/2", json={"action": "restore"})).status_code == 200
    await admin.login(ADMIN, 401)
    await admin.consume(await owner.link(2))
    await admin.login(ADMIN)


@pytest.mark.parametrize("missing", [True, False])
async def test_sync_failure_then_revocation(
    owner: Browser, admin: Browser, remote: Directory, missing: bool
) -> None:
    old = await owner.link(2, "reset")
    remote.now += timedelta(minutes=16)
    remote.failed_page = 2
    remote.rows[2]["enabled"] = False
    response = await admin.http.get("me")
    assert response.status_code == 503 and response.json()["error"]["retryable"]
    with Session(owner.auth.directory.engine) as db:
        assert db.get_one(Account, 2).status == "active"
        assert db.get_one(AccountToken, digest(old.split("=")[1])).revoked_at is None
    remote.failed_page = None
    row = remote.rows[2]
    if missing:
        del remote.rows[2]
    remote.calls.clear()
    assert (await owner.http.post("members/sync")).status_code == 200
    assert remote.calls == ([1, 1] if missing else [1, 2])
    assert (await admin.http.get("me")).status_code == 401
    assert (await owner.http.patch("accounts/2", json={"action": "restore"})).status_code == 404
    row["enabled"] = True
    remote.rows[2] = row
    assert (await owner.http.post("members/sync")).status_code == 200
    await admin.login(ADMIN, 401)
    await admin.consume(old, reset=True, status=422)


async def test_uniform_feedback_and_limits(owner: Browser, remote: Directory) -> None:
    remote.now += timedelta(minutes=1)
    guest = Browser(owner.auth)
    await guest.prepare()
    http = guest.http
    feedback = []
    for email in (OWNER, "missing@example.com"):
        reset = await http.post("auth/password-reset-requests", json={"email": email})
        login = await http.post("auth/login", json={"email": email, "password": guest.password})
        assert login.status_code == 401
        feedback.append((reset.json()["data"], login.json()["error"]))
    assert feedback[0] == feedback[1]
    assert "联系超级管理员" in feedback[0][0]["message"]
    with Session(owner.auth.directory.engine) as db:
        assert not db.scalar(select(AccountToken.digest).where(AccountToken.purpose == "reset"))
    for _ in range(7):
        await guest.login(OWNER.upper(), 401)
    await guest.login(OWNER, 429)
    for _ in range(90):
        if (await http.get("auth/csrf")).status_code == 429:
            break
    assert (await http.get("auth/csrf")).status_code == 429
    remote.now += timedelta(minutes=1)
    guest.password = owner.password
    await guest.login(OWNER)
    await http.aclose()


async def test_expiry(owner: Browser, admin: Browser, remote: Directory) -> None:
    remote.now += timedelta(minutes=20)
    assert (await owner.http.get("me")).status_code == 200
    remote.now += timedelta(minutes=10)
    assert (await admin.http.get("me")).status_code == 401
    assert (await owner.http.get("me")).status_code == 200
    with Session(owner.auth.directory.engine) as db, db.begin():
        cookie = db.get_one(LoginSession, digest(owner.http.cookies[COOKIE]))
        assert cookie.expires_at == (remote.now + timedelta(hours=11, minutes=30)).isoformat(
            timespec="microseconds"
        )
        cookie.idle_until = cookie.expires_at
    remote.now += timedelta(hours=11, minutes=30)
    assert (await owner.http.get("me")).status_code == 401


async def test_rollback(owner: Browser, admin: Browser, directory: DirectorySync) -> None:
    link = await owner.link(2, "reset")
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TRIGGER interrupt BEFORE INSERT ON account_events
            BEGIN SELECT RAISE(ABORT, '模拟记录失败'); END""")
    assert (
        await owner.http.patch("accounts/2", json={"email": "new@example.com"})
    ).status_code == 503
    visitor = Browser(owner.auth)
    await visitor.consume(link, reset=True, status=503)
    assert (await admin.http.get("me")).json()["data"]["email"] == ADMIN
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER interrupt")
    await visitor.consume(link, reset=True)
    assert (await admin.http.get("me")).status_code == 401
    await visitor.http.aclose()


async def test_deployment_recovery(
    owner: Browser, admin: Browser, remote: Directory, directory: DirectorySync
) -> None:
    for mode, uid, email in (("recover", 2, ADMIN), ("reset", 2, ADMIN), ("reset", 1, ADMIN)):
        with pytest.raises(AccountError):
            await deliver(directory, mode, UUID(int=uid), email, ORIGIN)
    remote.failed_page = 2
    with pytest.raises(CodeBuddyError):
        await deliver(directory, "reset", UUID(int=1), OWNER, ORIGIN)
    remote.failed_page = None
    assert (await owner.http.get("me")).status_code == 200
    link = await deliver(directory, "reset", UUID(int=1), OWNER, ORIGIN)
    subject = Browser(owner.auth)
    await subject.consume(link, reset=True)
    assert (await owner.http.get("me")).status_code == 401
    await subject.login(OWNER)
    remote.rows[1]["enabled"] = False
    link = await deliver(directory, "recover", UUID(int=2), ADMIN, ORIGIN)
    assert (await subject.http.get("me")).status_code == 401
    assert (await admin.http.get("me")).status_code == 401
    await admin.consume(link)
    await admin.login(ADMIN)
    assert (await admin.http.get("accounts")).status_code == 200
    del remote.rows[2]
    link = await deliver(directory, "recover", UUID(int=3), "next@example.com", ORIGIN)
    await subject.consume(link)
    await subject.login("next@example.com")
    with Session(directory.engine) as db:
        assert list(
            db.scalars(
                select(AccountEvent.account_id).where(
                    AccountEvent.kind == "recover_super_admin", AccountEvent.actor_id.is_(None)
                )
            )
        ) == [2, 3]
        assert db.get_one(Account, 2).status == "disabled"
        assert db.get_one(Account, 3).role == "super_admin"
    await subject.http.aclose()


async def test_other_enterprise(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        other = DirectorySync(
            directory.engine,
            CodeBuddyClient(http, "another", remote.token),
            clock=lambda: remote.now,
        )
        with pytest.raises(AccountError):
            await deliver(other, "recover", UUID(int=1), OWNER, ORIGIN)
        await bootstrap(other, UUID(int=1), email=OWNER)
        link = await deliver(other, "activation", UUID(int=1), OWNER, ORIGIN)
        await owner.consume(link, status=422)
        guest = Browser(Authentication(other, ORIGIN))
        guest.http.cookies.update(owner.http.cookies)
        assert (await guest.http.get("me")).status_code == 401
        await guest.consume(link)
        await guest.login(OWNER)
        assert (
            await owner.http.post("accounts/2/reset", json={"email": OWNER, "version": 2})
        ).status_code == 404
        assert (await owner.http.patch("accounts/2", json={"action": "disable"})).status_code == 404
        assert (await owner.http.patch("accounts/1", json={"role": "admin"})).status_code == 422
        assert (await guest.http.get("accounts")).json()["meta"]["total"] == 1
        await guest.http.aclose()


async def test_concurrent_self_demotion_preserves_supervisor(
    owner: Browser, admin: Browser
) -> None:
    assert (await owner.http.patch("accounts/2", json={"role": "super_admin"})).status_code == 200
    await admin.login(ADMIN)
    left, right = await asyncio.gather(
        owner.http.patch("accounts/1", json={"role": "admin"}),
        admin.http.patch("accounts/2", json={"role": "admin"}),
    )
    assert sorted([left.status_code, right.status_code]) == [200, 422]
    with Session(owner.auth.directory.engine) as db:
        roles = list(db.scalars(select(Account.role)))
        assert len(roles) == 2 and set(roles) == {"admin", "super_admin"}


async def test_changed_link_binding(owner: Browser) -> None:
    link = await owner.link(1, "reset")
    visitor = Browser(owner.auth)
    key = digest(link.split("=")[1])
    with Session(owner.auth.directory.engine) as db, db.begin():
        db.get_one(AccountToken, key).normalized_email = ADMIN
    await visitor.consume(link, reset=True, status=422)
    with Session(owner.auth.directory.engine) as db, db.begin():
        item = db.get_one(AccountToken, key)
        item.normalized_email = OWNER
        item.session_version += 1
    await visitor.consume(link, reset=True, status=422)
    assert (await owner.http.get("me")).status_code == 200
    await visitor.http.aclose()


async def test_controlled_delivery_and_configuration(
    remote: Directory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import io
    import logging
    import sys
    from contextlib import nullcontext
    from functools import partial

    from app.integrations.codebuddy.enterprise import enterprise_client
    from app.main import app
    from scripts import bootstrap_admin, deliver_admin

    config = remote.path.parent / "test.env"
    config.write_text(
        f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={remote.token.get_secret_value()}\n"
    )
    monkeypatch.setenv("CODEBUDDY_PUBLIC_ORIGIN", "https://CONSOLE.example.com:443/")
    monkeypatch.setenv("CODEBUDDY_ENTERPRISE_FILE", str(config))
    transport = httpx.MockTransport(remote)
    assert await bootstrap_admin.run(config, UUID(int=1), email=OWNER, transport=transport) == 0
    monkeypatch.setattr(
        deliver_admin, "enterprise_client", partial(enterprise_client, transport=transport)
    )
    terminal = io.StringIO()
    monkeypatch.setattr(
        deliver_admin, "open", lambda *args, **kwargs: nullcontext(terminal), raising=False
    )
    monkeypatch.setattr(sys, "argv", ["deliver_admin", "activation", "--env-file", str(config)])
    inputs = iter([str(UUID(int=1)), OWNER])
    monkeypatch.setattr(deliver_admin, "getpass", lambda prompt: next(inputs))
    monkeypatch.setattr(logging, "disable", lambda level: None)
    assert await asyncio.to_thread(deliver_admin.main) == 0
    assert remote.calls == [1, 2, 1, 2]
    out, err = capsys.readouterr()
    assert all(
        field not in out + err for field in ("#activation=", OWNER, remote.token.get_secret_value())
    )
    assert terminal.getvalue().count(ORIGIN + "/login#activation=") == 1
    async with app.router.lifespan_context(app) as state:
        assert state and isinstance(state["auth"], Authentication)
        auth = state["auth"]
        assert auth.enterprise == "demo" and auth.origin == ORIGIN
        assert remote.calls == [1, 2, 1, 2]


@pytest.mark.parametrize("purpose", ["activation", "reset"])
async def test_stale_delivery_refused_before_revoking_existing_link(
    owner: Browser, purpose: str
) -> None:
    aid = await owner.open()
    other = Browser(owner.auth)
    if purpose == "reset":
        await other.consume(await owner.link(aid))
    path = f"accounts/{aid}/{purpose}"
    before = await owner.confirmation(aid)
    if purpose == "activation":
        result = await owner.http.patch(f"accounts/{aid}", json={"email": "changed@example.com"})
    else:
        result = await owner.http.patch(f"accounts/{aid}", json={"role": "super_admin"})
    assert result.status_code == 200
    after = await owner.confirmation(aid)
    assert before["version"] != after["version"]
    link = await owner.link(aid, purpose)
    assert (await owner.http.post(path)).status_code == 422
    for stale in (before, {**after, "email": OWNER}, {**after, "version": before["version"]}):
        denied = await owner.http.post(path, json=stale)
        assert denied.status_code == 409 and denied.json()["error"]["code"] == "ACCOUNT_CHANGED"
    await other.consume(link, reset=purpose == "reset")
    await other.http.aclose()


async def test_logout_needs_no_directory(owner: Browser, remote: Directory) -> None:
    original = owner.http.cookies[COOKIE]
    remote.now += timedelta(minutes=16)
    remote.failed_page = 2
    remote.calls.clear()
    assert (await owner.http.post("auth/logout", headers={"Origin": "null"})).status_code == 403
    assert (await owner.http.post("auth/logout")).status_code == 200
    assert COOKIE not in owner.http.cookies and remote.calls == []
    remote.failed_page = None
    replay = await owner.http.get("me", headers={"Cookie": f"{COOKIE}={original}"})
    assert replay.status_code == 401 and remote.calls == []


@pytest.mark.parametrize("reset", [False, True])
async def test_cross_account_consumption_signs_out_only_current_browser(
    owner: Browser, reset: bool
) -> None:
    aid = await owner.open()
    second = Browser(owner.auth)
    second.password = owner.password
    await second.login(OWNER)
    if reset:
        guest = Browser(owner.auth)
        await guest.consume(await owner.link(aid))
        await guest.http.aclose()
    link = await owner.link(aid, "reset" if reset else "activation")
    original = owner.http.cookies[COOKIE]
    await owner.consume(link, reset=not reset, status=422)
    assert (await owner.http.get("me")).status_code == 200
    await owner.consume(link, reset=reset)
    assert COOKIE not in owner.http.cookies
    assert (
        await owner.http.get("me", headers={"Cookie": f"{COOKIE}={original}"})
    ).status_code == 401
    assert (await second.http.get("me")).status_code == 200
    await second.http.aclose()


async def test_reset_request_needs_no_directory(owner: Browser, remote: Directory) -> None:
    remote.now += timedelta(minutes=16)
    remote.failed_page = 2
    remote.calls.clear()
    guest = Browser(owner.auth)
    await guest.prepare()
    path = "auth/password-reset-requests"
    http = guest.http
    assert (
        await http.post(path, json={"email": OWNER}, headers={"X-CSRF-Token": ""})
    ).status_code == 403
    for email in (OWNER, "unknown@example.com"):
        response = await http.post(path, json={"email": email})
        assert (
            response.status_code == 200 and "联系超级管理员" in response.json()["data"]["message"]
        )
    remote.now += timedelta(minutes=15)
    assert (await http.post(path, json={"email": OWNER})).status_code == 401
    assert not remote.calls
    with Session(owner.auth.directory.engine) as db:
        assert db.scalar(select(AccountToken).where(AccountToken.purpose == "reset")) is None
    await http.aclose()


async def test_member_id_strict_integer(directory: DirectorySync) -> None:
    await bootstrap(directory, UUID(int=2), email=OWNER)
    manager = Browser(Authentication(directory, ORIGIN))
    await manager.consume(await deliver(directory, "activation", UUID(int=2), OWNER, ORIGIN))
    await manager.login(OWNER)
    for bad in (True, False, 1.0, "1", 0, -1, 2**63):
        response = await manager.http.post(
            "accounts", json={"memberId": bad, "email": ADMIN, "role": "admin"}
        )
        assert response.status_code == 422
    assert await manager.open(member=1) == 2
    await manager.http.aclose()


async def test_list_sample_follows_automatic_refresh(owner: Browser, remote: Directory) -> None:
    old = (await owner.http.get("me")).json()["data"]["sampledAt"]
    remote.now += timedelta(minutes=16)
    remote.rows[2]["userName"] = "刷新后的成员"
    remote.calls.clear()
    response = await owner.http.get("members", params={"q": "刷新后"})
    data = response.json()
    assert data["data"][0]["name"] == "刷新后的成员" and data["meta"]["total"] == 1
    sample = remote.now.isoformat(timespec="microseconds")
    assert data["meta"]["sampledAt"] == sample != old
    assert (await owner.http.get("accounts")).json()["meta"]["sampledAt"] == sample
    assert remote.calls == [1, 2]


async def test_recovery_replacement_is_atomic(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    from sqlalchemy.exc import IntegrityError

    # 日常 P4 开通的待激活超管没有参与接任，不能因改选而停用。
    unrelated = await owner.open("colleague@example.com", 5, "super_admin")
    ordinary_link = await owner.link(unrelated)
    del remote.rows[1]
    await deliver(directory, "recover", UUID(int=2), ADMIN, ORIGIN)
    old = await deliver(directory, "activation", UUID(int=2), ADMIN, ORIGIN)
    previous = digest(old.split("=")[1])
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TRIGGER interrupt BEFORE INSERT ON account_events
            WHEN NEW.kind='issue_activation' BEGIN SELECT RAISE(ABORT, '模拟审计失败'); END""")
    replacement = "next@example.com"
    with pytest.raises(IntegrityError):
        await deliver(directory, "recover", UUID(int=3), replacement, ORIGIN)
    with Session(directory.engine) as db:
        assert db.get_one(AccountToken, previous).revoked_at is None
        assert db.get_one(Account, 3).status == "pending_activation"
        assert not db.scalar(select(Account).where(Account.member_id == 3))
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER interrupt")

    new = await deliver(directory, "recover", UUID(int=3), replacement, ORIGIN)
    with pytest.raises(AccountError):
        await deliver(directory, "activation", UUID(int=2), ADMIN, ORIGIN)
    await owner.consume(new)
    await owner.login(replacement)
    guest = Browser(owner.auth)
    await guest.consume(old, status=422)
    await guest.login(ADMIN, 401)
    with Session(directory.engine) as db:
        previous_account = db.get_one(Account, 3)
        assert previous_account.status == "disabled"
        assert previous_account.normalized_email == ADMIN
        assert db.get_one(AccountToken, previous).revoked_at
        assert db.get_one(Account, unrelated).status == "pending_activation"
        assert db.get_one(AccountToken, digest(ordinary_link.split("=")[1])).revoked_at is None
        event = db.scalars(
            select(AccountEvent).where(AccountEvent.kind == "recovery_superseded")
        ).one()
        assert event.account_id == previous_account.id and event.actor_id is None
        assert (
            event.run_id
            == db.scalars(
                select(AccountEvent.run_id).where(
                    AccountEvent.kind == "recover_super_admin", AccountEvent.account_id == 4
                )
            ).one()
        )
    await guest.http.aclose()


async def test_expired_records_retained_for_seven_days(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    start = remote.now
    session = digest(owner.http.cookies[COOKIE])
    activation = await owner.link(await owner.open())
    reset = await owner.link(1, "reset")
    tokens = [digest(link.split("=")[1]) for link in (activation, reset)]
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        other = DirectorySync(
            directory.engine,
            CodeBuddyClient(http, "another", remote.token),
            clock=lambda: remote.now,
        )
        await bootstrap(other, UUID(int=1), email=OWNER)
        link = await deliver(other, "activation", UUID(int=1), OWNER, ORIGIN)
        other_session = digest(await Authentication(other, ORIGIN).prepare(""))
    with Session(directory.engine) as db:
        history = list(db.scalars(select(AccountEvent.id).order_by(AccountEvent.id)))
        emails = list(db.scalars(select(AccountEmailEvent.id).order_by(AccountEmailEvent.id)))
        assert history and emails
    remote.now = start + timedelta(hours=12)
    assert (await owner.http.get("me")).status_code == 401
    await owner.auth.prepare("")
    with Session(directory.engine) as db:
        assert db.get(LoginSession, session)
    remote.now = start + timedelta(days=1)
    await owner.consume(activation, status=422)
    await owner.consume(reset, reset=True, status=422)
    for expiry, model, keys in (
        (start + timedelta(hours=12), LoginSession, [session]),
        (start + timedelta(days=1), AccountToken, tokens),
    ):
        remote.now = expiry + timedelta(days=7, microseconds=-1)
        await owner.auth.prepare("")
        with Session(directory.engine) as db:
            assert all(db.get(model, key) is not None for key in keys)
        remote.now += timedelta(microseconds=1)
        await owner.auth.prepare("")
        with Session(directory.engine) as db:
            assert all(db.get(model, key) is None for key in keys)
    with Session(directory.engine) as db:
        assert db.get(LoginSession, other_session)
        assert db.get(AccountToken, digest(link.split("=")[1]))
        assert list(db.scalars(select(AccountEvent.id).order_by(AccountEvent.id))) == history
        assert (
            list(db.scalars(select(AccountEmailEvent.id).order_by(AccountEmailEvent.id))) == emails
        )
