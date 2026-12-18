"""R2 / P3 / A05–A06。使用真实本地接口和两个独立会话。"""

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import asdict
from datetime import timedelta
from threading import Barrier
from uuid import UUID

import pytest
from conftest import ADMIN, Browser, Directory
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.accounts.lifecycle import digest
from app.accounts.models import Account, AccountEvent, AccountToken, LoginSession
from app.accounts.routes import COOKIE
from app.departments.history import snapshot
from app.departments.models import Assignment, Department, DepartmentEvent
from app.directory.models import Member
from app.directory.sync import DirectorySync

pytestmark = pytest.mark.anyio
MOVE = "department-assignments"
ARCHIVE = {"action": "archive"}


@pytest.fixture
async def supervisor(owner: Browser) -> AsyncIterator[Browser]:
    aid = await owner.open(role="super_admin")
    second = Browser(owner.auth)
    await second.consume(await owner.link(aid))
    await second.login(ADMIN)
    yield second
    await second.http.aclose()


async def create(browser: Browser, name: str) -> int:
    result = await browser.http.post("departments", json={"name": name})
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    return result.json()["data"]["id"]


def transfer(target: int | None, *members: tuple[int, int]) -> dict[str, object]:
    return {
        "departmentId": target,
        "members": [{"memberId": mid, "version": v} for mid, v in members],
        "reason": "  项目分工  ",
    }


async def test_roster_names_and_archive(
    owner: Browser, supervisor: Browser, remote: Directory
) -> None:
    remote.calls.clear()
    http = supervisor.http
    a = await create(supervisor, "  Ａ组  ")
    b = await create(owner, "乙处")
    for name in ("a组", " A组 "):
        assert (await http.post("departments", json={"name": name})).status_code == 409
        assert (await http.patch(f"departments/{b}", json={"name": name})).status_code == 409
    for name in ("", "　 ", "甲\n处", "甲" * 81):
        assert (await http.post("departments", json={"name": name})).status_code == 422
    assert (await http.patch(f"departments/{a}", json={**ARCHIVE, "name": "另"})).status_code == 422
    page = (await http.get("departments?pageSize=1&sort=name")).json()
    assert page["data"] == [{"id": a, "name": "Ａ组", "memberCount": 0, "archived": False}]
    assert page["meta"]["total"] == 2 and page["meta"]["unassignedCount"] == 201
    assert (await http.get("departments?page=2&pageSize=1")).json()["data"][0]["id"] == b

    # 4 号被禁用且没有账户，但仍在册。
    move = transfer(a, (4, 1))
    assert (await http.post(MOVE, json=move)).json()["data"]["changedCount"] == 1
    assert (await http.post(MOVE, json=transfer(a, (4, 2)))).json()["data"]["changedCount"] == 0
    listed = (await http.get(f"members?departmentId={a}")).json()
    assert listed["meta"]["total"] == 1
    row = listed["data"][0]
    assert not row["enabled"] and not row["hasAccount"]
    assert (row["departmentName"], row["departmentId"], row["version"]) == ("Ａ组", a, 2)
    assert (await http.get("members?unassigned=true")).json()["meta"]["total"] == 200
    assert (await http.get(f"members?unassigned=true&departmentId={a}")).status_code == 422
    assert (await http.get("departments")).json()["data"][0]["memberCount"] == 1
    blocked = await owner.http.patch(f"departments/{a}", json=ARCHIVE)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "DEPARTMENT_OCCUPIED"
    assert (await http.post(MOVE, json=transfer(None, (4, 2)))).status_code == 200
    assert (await http.patch(f"departments/{a}", json=ARCHIVE)).status_code == 200
    assert (await http.get("departments")).json()["meta"]["total"] == 1
    assert (await http.get("departments?includeArchived=true")).json()["data"][0]["archived"]
    assert (await http.post(MOVE, json=transfer(a, (4, 3)))).status_code == 409
    assert (await http.post("departments", json={"name": "A组"})).status_code == 409
    assert (await http.patch(f"departments/{a}", json={"name": "丙处"})).status_code == 409
    assert remote.calls == []


async def test_a05_two_connections(
    owner: Browser, supervisor: Browser, directory: DirectorySync
) -> None:
    a = await create(supervisor, "甲处")
    b = await create(owner, "乙处")
    gate = Barrier(2, timeout=5)

    # 两个请求都拿到连接后才允许争抢写锁，避免串行执行造成假阳性。
    def meet(*_: object) -> None:
        gate.wait()

    event.listen(directory.engine, "checkout", meet)
    try:
        results = await asyncio.gather(
            owner.http.post(MOVE, json=transfer(a, (3, 1))),
            supervisor.http.post(MOVE, json=transfer(b, (3, 1))),
        )
    finally:
        event.remove(directory.engine, "checkout", meet)
    success, failure = sorted(results, key=lambda result: result.status_code)
    assert success.status_code == 200 and failure.status_code == 409
    assert failure.json()["error"]["memberIds"] == [3]
    with Session(directory.engine) as db:
        rows = list(
            db.scalars(select(Assignment).where(Assignment.member_id == 3).order_by(Assignment.id))
        )
        assert len(rows) == 2
        before, after = rows
        assert before.valid_from < after.valid_from == before.valid_to
        assert before.department_id is None and after.valid_to is None
        assert db.get_one(Member, 3).version == 2
        audit = db.scalars(select(DepartmentEvent).where(DepartmentEvent.member_id == 3)).one()
        assert (audit.actor_id, audit.actor_role, after.department_id) == (
            (1, "super_admin", a) if success is results[0] else (2, "super_admin", b)
        )
        assert audit.reason == "项目分工" and audit.request_id == success.json()["requestId"]
        assert audit.recorded_at == after.valid_from


async def test_batch_conflicts_and_audit_failure(
    owner: Browser, directory: DirectorySync, remote: Directory
) -> None:
    http = owner.http
    a = await create(owner, "甲处")
    assert (await http.post(MOVE, json=transfer(a, (3, 1)))).status_code == 200
    remote.rows[201]["userName"] = "更名"
    await directory.sync()
    batch = transfer(a, (4, 1), (3, 1), (201, 1))
    conflict = await http.post(MOVE, json=batch)
    assert conflict.status_code == 409 and conflict.json()["error"]["memberIds"] == [3, 201]
    with directory.engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TRIGGER fail_audit BEFORE INSERT ON department_events
            WHEN NEW.member_id=201 BEGIN SELECT RAISE(ABORT, '模拟写入失败'); END""")
    result = await http.post(MOVE, json=transfer(a, (4, 1), (201, 2)))
    assert result.status_code == 503
    with Session(directory.engine) as db:
        assert [row.version for row in snapshot(db, "demo", [4, 201])] == [1, 2]
        assert len(db.scalars(select(DepartmentEvent)).all()) == 2
        rows = db.scalars(select(Assignment).where(Assignment.member_id.in_([4, 201]))).all()
        assert len(rows) == 2 and all(r.valid_to is None and r.department_id is None for r in rows)


async def test_a06_saved_query_samples(
    owner: Browser, supervisor: Browser, directory: DirectorySync, remote: Directory
) -> None:
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    http = supervisor.http
    assert (await http.post(MOVE, json=transfer(a, (3, 1), (201, 1)))).status_code == 200

    def sample() -> dict:
        with Session(directory.engine) as db:
            return {
                "window": ("2026-12-01", "2026-12-06"),
                "createdAt": remote.now,
                "items": [asdict(x) for x in snapshot(db, "demo", [3, 4, 201])],
            }

    original = sample()
    assert (await http.patch(f"departments/{a}", json={"name": "甲处研发"})).status_code == 200
    renamed = sample()
    remote.now += timedelta(minutes=1)
    moved = await http.post(MOVE, json=transfer(b, (3, 2), (201, 2)))
    assert moved.json()["data"]["changedCount"] == 2
    assert (await http.patch(f"departments/{a}", json=ARCHIVE)).status_code == 200
    latest = sample()
    assert original["window"] == latest["window"] and original["createdAt"] < latest["createdAt"]
    for saved, name, did, version in (
        (original, "甲处", a, 1),
        (renamed, "甲处研发", a, 2),
        (latest, "乙处", b, 1),
    ):
        assert [
            (i["department_id"], i["department_name"], i["department_version"])
            for i in saved["items"]
        ] == [(did, name, version), (None, None, None), (did, name, version)]
    with Session(directory.engine) as db:
        changes = db.scalars(
            select(DepartmentEvent).where(DepartmentEvent.request_id == moved.json()["requestId"])
        ).all()
        assert len(changes) == 2 and changes[0].recorded_at == changes[1].recorded_at
        for change in changes:
            assert (change.previous_name, change.department_name) == ("甲处研发", "乙处")
            old, new = db.scalars(
                select(Assignment)
                .where(
                    Assignment.member_id == change.member_id, Assignment.department_id.is_not(None)
                )
                .order_by(Assignment.id)
            ).all()
            assert old.department_name == "甲处"
            assert old.valid_to == new.valid_from == change.recorded_at


async def test_p3_isolation_and_validation(
    owner: Browser, supervisor: Browser, directory: DirectorySync, remote: Directory
) -> None:
    http = supervisor.http
    did = await create(supervisor, "甲处")
    with Session(directory.engine) as db, db.begin():
        db.add(
            Department(
                id=100, enterprise_id="other", name="甲处", normalized_name="甲处", version=1
            )
        )
        db.add(
            Member(
                id=300,
                enterprise_id="other",
                user_id=str(UUID(int=300)),
                user_name="同名",
                enabled=True,
                present=True,
                version=1,
            )
        )
        db.flush()
        db.add(Assignment(enterprise_id="other", member_id=300, valid_from=remote.now.isoformat()))
    remote.calls.clear()
    assert (await http.get("departments")).json()["meta"]["total"] == 1
    assert (await http.patch("departments/100", json=ARCHIVE)).status_code == 404
    for body in (transfer(100, (3, 1)), transfer(did, (3, 1), (300, 1))):
        assert (await http.post(MOVE, json=body)).status_code == 404
    valid = transfer(did, (3, 1))
    for bad in (
        transfer(did),
        transfer(did, (3, 1), (3, 1)),
        {"members": valid["members"], "reason": "原因"},
        {**valid, "enterpriseId": "other"},
        {**valid, "reason": "  "},
        {**valid, "departmentId": False},
        {**valid, "members": [{"memberId": "3", "version": 1}]},
        {**valid, "members": [{"memberId": 3, "version": True}]},
    ):
        assert (await http.post(MOVE, json=bad)).status_code == 422

    paths = [
        ("POST", "departments", {"name": "丙处"}),
        ("PATCH", f"departments/{did}", ARCHIVE),
        ("POST", MOVE, valid),
    ]
    for method, path, data in paths:
        assert (
            await http.request(method, path, json=data, headers={"X-CSRF-Token": ""})
        ).status_code == 403
    assert (await owner.http.patch("accounts/2", json={"action": "disable"})).status_code == 200
    for method, path, data in paths:
        assert (await http.request(method, path, json=data)).status_code == 401
    assert (await http.get("departments")).status_code == 401
    assert remote.calls == []
    with Session(directory.engine) as db:
        assert len(db.scalars(select(DepartmentEvent)).all()) == 1
        assert snapshot(db, "demo", [3, 300])[0].version == 1


async def test_confirmed_departure_and_rejoin(
    owner: Browser, remote: Directory, directory: DirectorySync
) -> None:
    http = owner.http
    did = await create(owner, "甲处")
    assert (await http.post(MOVE, json=transfer(did, (3, 1)))).status_code == 200
    row = remote.rows.pop(3)
    remote.failed_page = 1
    remote.now += timedelta(minutes=16)
    response = await http.patch(f"departments/{did}", json=ARCHIVE)
    assert response.status_code == 503 and response.json()["error"]["retryable"]
    with Session(directory.engine) as db:
        assert snapshot(db, "demo", [3])[0].department_id == did
    remote.failed_page = None
    remote.calls.clear()
    assert (await http.patch(f"departments/{did}", json=ARCHIVE)).status_code == 200
    assert remote.calls == [1, 1]
    assert (await http.get("members?presentOnly=true")).json()["meta"]["total"] == 200
    assert (await http.post(MOVE, json=transfer(None, (3, 3)))).status_code == 409
    remote.rows[3] = row
    await directory.sync()
    with Session(directory.engine) as db:
        person = snapshot(db, "demo", [3])[0]
        assert person.department_id is None and person.version == 4
        assert db.get_one(Member, 3).present
        assert len(db.scalars(select(Assignment).where(Assignment.valid_to.is_(None))).all()) == 201
        departed = db.scalars(
            select(DepartmentEvent).where(DepartmentEvent.kind == "departed")
        ).one()
        assert departed.actor_id is None and departed.previous_id == did


async def test_admin_scope_before_search_paging_and_counts(
    owner: Browser, admin: Browser, remote: Directory
) -> None:
    http = admin.http
    enterprise = (await owner.http.get("me")).json()["data"]
    assert enterprise["scope"] == "enterprise" and enterprise["canManageDepartments"]
    assert set(enterprise["capabilities"]) == {f"P{i}" for i in range(1, 8)}
    empty = (await http.get("me")).json()["data"]
    assert empty["capabilities"] == ["P1"] and empty["scope"] == "none"
    assert not empty["canManageDepartments"] and empty["departmentId"] is None
    for path in ("members", "departments", "members?unassigned=true"):
        assert (await http.get(path)).status_code == 403

    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    assert (await owner.http.post(MOVE, json=transfer(b, (1, 1), (3, 1)))).status_code == 200
    assert (
        await owner.http.post(MOVE, json=transfer(a, (2, 1), (4, 1), (201, 1)))
    ).status_code == 200
    remote.calls.clear()
    # 首次分配无需重新登录。资格过期后的自动检查仍读取全部两页。
    remote.now += timedelta(minutes=16)
    scoped = (await http.get("me")).json()["data"]
    assert remote.calls == [1, 2]
    assert scoped["scope"] == "department" and scoped["departmentId"] == a
    assert scoped["departmentName"] == "甲处" and not scoped["canManageDepartments"]
    assert scoped["capabilities"] == ["P1", "P2", "P3"]
    listing = await http.get("departments?includeArchived=true")
    assert "乙处" not in listing.text and "unassignedCount" not in listing.text
    assert listing.json()["meta"]["total"] == 1
    assert listing.json()["data"] == [
        {"id": a, "name": "甲处", "memberCount": 3, "archived": False}
    ]
    assert (await http.get("departments?page=2&pageSize=1")).json()["data"] == []
    for path in ("members", f"members?departmentId={a}", "members?presentOnly=false"):
        data = (await http.get(path)).json()
        assert [m["id"] for m in data["data"]] == [2, 4, 201]
        assert all(m["isDepartmentAdmin"] is None for m in data["data"])
        assert data["meta"]["total"] == 3
    page = (
        await http.get("members", params={"q": "同名", "sort": "name", "pageSize": 1, "page": 3})
    ).json()
    assert page["data"][0]["id"] == 201 and page["meta"]["total"] == 3
    for number in (1, 3, 5):
        hidden = (await http.get("members", params={"q": str(UUID(int=number))})).json()
        assert hidden["data"] == [] and hidden["meta"]["total"] == 0
    for path in (
        f"members?departmentId={b}",
        "members?departmentId=999",
        "members?unassigned=true",
    ):
        denied = await http.get(path)
        assert denied.status_code == 404
        assert denied.json()["error"] == {
            "code": "NOT_FOUND",
            "message": "研发处不存在",
            "retryable": False,
        }
    assert (await http.get("accounts")).status_code == 403
    assert (await owner.http.get("members")).json()["meta"]["total"] == 201


@pytest.mark.parametrize("assigned", [False, True])
async def test_admin_writes_denied_before_sync(
    owner: Browser, admin: Browser, remote: Directory, assigned: bool
) -> None:
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    if assigned:
        assert (await owner.http.post(MOVE, json=transfer(a, (2, 1), (3, 1)))).status_code == 200
    remote.calls.clear()
    remote.now += timedelta(minutes=16)
    remote.failed_page = 1
    with closing(sqlite3.connect(remote.path)) as db:
        before = list(db.iterdump())
        for method, path, data in [
            ("POST", "members/sync", None),
            ("POST", "departments", {"name": "丙处"}),
            ("PATCH", f"departments/{a}", {"name": "新名称"}),
            ("PATCH", f"departments/{b}", ARCHIVE),
            ("PATCH", "departments/999", ARCHIVE),
            ("POST", MOVE, transfer(a, (5, 1))),
            ("POST", MOVE, transfer(b, (2, 2))),
            ("POST", MOVE, transfer(None, (3, 2))),
            ("POST", MOVE, transfer(b, (3, 2), (201, 1), (999, 1))),
        ]:
            response = await admin.http.request(method, path, json=data)
            assert response.status_code == 403 and response.json()["error"]["code"] == "FORBIDDEN"
            assert "memberIds" not in response.text and "乙处" not in response.text
        assert list(db.iterdump()) == before
    assert remote.calls == []


@pytest.mark.parametrize("remove", [False, True])
async def test_demote_regrant_and_reactivate(
    owner: Browser, admin: Browser, directory: DirectorySync, remove: bool
) -> None:
    http = owner.http
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    assert (await http.post(MOVE, json=transfer(a, (2, 1), (3, 1)))).status_code == 200
    assert (await http.post(MOVE, json=transfer(b, (201, 1)))).status_code == 200
    second = Browser(owner.auth)
    second.password = admin.password
    await second.login(ADMIN)
    old_cookie = admin.http.cookies[COOKIE]
    old_link = await owner.link(2, "reset")
    before = (await owner.confirmation(2))["version"]
    target = None if remove else b
    change = await http.post(MOVE, json={**transfer(target, (2, 2)), "expectedDemotions": [2]})
    assert change.status_code == 200
    for path in (
        "me",
        "members",
        f"members?departmentId={a}",
        f"members?departmentId={b}",
        "departments",
    ):
        assert (await admin.http.get(path)).status_code == 401
    assert (await second.http.get("me")).status_code == 401
    assert (await admin.http.post("members/sync")).status_code == 401
    await second.http.aclose()
    await admin.consume(old_link, reset=True, status=422)
    await admin.login(ADMIN, 401)
    with Session(directory.engine) as db:
        acc = db.get_one(Account, 2)
        assert acc.member_id == 2 and acc.login_email == ADMIN and acc.normalized_email == ADMIN
        assert acc.role is None and acc.status == "disabled" and acc.password_hash is None
        assert acc.session_version - 1 == before
        assert db.get_one(LoginSession, digest(old_cookie)).revoked_at
        assert db.get_one(AccountToken, digest(old_link.split("=")[1])).revoked_at
        audit = db.scalars(
            select(AccountEvent).where(AccountEvent.request_id == change.json()["requestId"])
        ).one()
        move = db.scalars(
            select(DepartmentEvent).where(DepartmentEvent.request_id == audit.request_id)
        ).one()
        assert (audit.kind, audit.actor_id, audit.account_id) == ("admin_revoked_transfer", 1, 2)
        assert (move.member_id, move.previous_id, move.department_id) == (2, a, target)
        assert move.recorded_at == audit.recorded_at
    for body in ({"action": "restore"}, {"role": "admin"}, {"email": "changed@example.com"}):
        assert (await http.patch("accounts/2", json=body)).status_code == 422
    assert (
        await http.post("accounts/2/activation", json=await owner.confirmation(2))
    ).status_code == 422
    assert (
        await http.post("accounts", json={"memberId": 5, "role": "admin", "email": ADMIN})
    ).status_code == 422
    assert (await http.post(MOVE, json=transfer(a, (2, 3)))).status_code == 200
    await directory.sync()
    await admin.login(ADMIN, 401)
    row = (await http.get("accounts", params={"email": ADMIN})).json()["data"][0]
    assert row["departmentId"] == a and row["departmentName"] == "甲处"
    assert row["memberVersion"] == 4
    request = {"action": "grant_admin", "version": row["version"]}
    assert (await http.patch("accounts/2", json=request)).status_code == 422
    request["memberVersion"] = row["memberVersion"]
    assert (await http.post(MOVE, json=transfer(b, (2, 4)))).status_code == 200
    stale = await http.patch("accounts/2", json=request)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "ACCOUNT_CHANGED"
    row = (await http.get("accounts", params={"email": ADMIN})).json()["data"][0]
    assert row["role"] is None and row["version"] == request["version"]
    assert row["departmentId"] == b and row["departmentName"] == "乙处"
    request["memberVersion"] = row["memberVersion"]
    assert (await http.patch("accounts/2", json={**request, "version": before})).status_code == 409
    grant = await http.patch("accounts/2", json=request)
    assert grant.status_code == 200
    await admin.login(ADMIN, 401)
    await admin.consume(await owner.link(2))
    await admin.login(ADMIN)
    assert [row["id"] for row in (await admin.http.get("members")).json()["data"]] == [2, 201]
    assert (await admin.http.get(f"members?departmentId={a}")).status_code == 404
    assert (await http.get("me", headers={"Cookie": f"{COOKIE}={old_cookie}"})).status_code == 401
    with Session(directory.engine) as db:
        assert db.get_one(Account, 2).role == "admin"
        assert (
            db.scalars(select(AccountEvent).where(AccountEvent.kind == "admin_regranted"))
            .one()
            .actor_id
            == 1
        )


async def test_preview_role_change_and_batch_demotion(
    owner: Browser, admin: Browser, directory: DirectorySync
) -> None:
    http = owner.http
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    assert (await http.post(MOVE, json=transfer(a, (2, 1), (3, 1), (5, 1)))).status_code == 200
    initial = (await http.get(f"members?departmentId={a}")).json()["data"]
    assert [m["id"] for m in initial if m["isDepartmentAdmin"]] == [2]
    pending = await owner.open("pending@example.com", 3)
    link = await owner.link(pending)
    inactive = await owner.open("inactive@example.com", 5)
    assert (await http.patch(f"accounts/{inactive}", json={"action": "disable"})).status_code == 200
    batch = transfer(b, (2, 2), (3, 2), (5, 2), (201, 1))
    stale = await http.post(MOVE, json={**batch, "expectedDemotions": [2]})
    assert stale.status_code == 409 and stale.json()["error"]["memberIds"] == [3, 5]
    assert (await admin.http.get("me")).status_code == 200
    assert (
        await http.post(MOVE, json={**batch, "expectedDemotions": [2, 3, 5]})
    ).status_code == 200
    assert (await admin.http.get("me")).status_code == 401
    await admin.consume(link, status=422)
    with Session(directory.engine) as db:
        assert db.get_one(AccountToken, digest(link.split("=")[1])).revoked_at
        for aid in (2, pending, inactive):
            account = db.get_one(Account, aid)
            assert account.role is None and account.status == "disabled"
        assert [m.department_id for m in snapshot(db, "demo", [2, 3, 5, 201])] == [b] * 4
        assert (
            len(
                db.scalars(
                    select(AccountEvent).where(AccountEvent.kind == "admin_revoked_transfer")
                ).all()
            )
            == 3
        )


async def test_unrelated_changes_same_department_and_supervisor(
    owner: Browser, admin: Browser, directory: DirectorySync
) -> None:
    http = owner.http
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    before = await owner.confirmation(2)
    reset = await owner.link(2, "reset")
    for target, rows in (
        (a, [(1, 1), (2, 1), (3, 1)]),
        (a, [(2, 2)]),
        (b, [(1, 2), (3, 2)]),
        (None, [(1, 3)]),
    ):
        response = await http.post(MOVE, json={**transfer(target, *rows), "expectedDemotions": []})
        assert response.status_code == 200
    assert (await http.patch(f"departments/{a}", json={"name": "平台处"})).status_code == 200
    assert (await admin.http.get("me")).json()["data"]["departmentName"] == "平台处"
    assert (await admin.http.get("members")).json()["meta"]["total"] == 1
    assert (await http.get("members")).json()["meta"]["total"] == 201
    assert await owner.confirmation(2) == before
    with Session(directory.engine) as db:
        assert db.get_one(Member, 2).version == 2
        assert db.get_one(Account, 1).role == "super_admin"
        assert db.get_one(AccountToken, digest(reset.split("=")[1])).revoked_at is None
        assert not db.scalar(
            select(AccountEvent).where(AccountEvent.kind == "admin_revoked_transfer")
        )


@pytest.mark.parametrize("failure", ["conflict", "session", "account_events", "department_events"])
async def test_batch_rolls_back_accounts_sessions_and_both_audits(
    owner: Browser, admin: Browser, directory: DirectorySync, remote: Directory, failure: str
) -> None:
    http = owner.http
    a = await create(owner, "甲处")
    b = await create(owner, "乙处")
    assert (await http.post(MOVE, json=transfer(a, (2, 1), (3, 1)))).status_code == 200
    reset = await owner.link(2, "reset")
    activate = await owner.link(await owner.open("pending@example.com", 3))
    if failure != "conflict":
        action = {
            "session": "UPDATE ON sessions WHEN OLD.account_id=2",
            "account_events": "INSERT ON account_events WHEN NEW.account_id=3",
            "department_events": "INSERT ON department_events WHEN NEW.member_id=3",
        }[failure]
        with directory.engine.begin() as conn:
            conn.exec_driver_sql(f"""CREATE TRIGGER interrupt BEFORE {action}
                BEGIN SELECT RAISE(ABORT, '模拟调处中断'); END""")
    with closing(sqlite3.connect(remote.path)) as db:
        before = list(db.iterdump())
        version = 1 if failure == "conflict" else 2
        result = await http.post(MOVE, json=transfer(b, (2, 2), (3, version), (201, 1)))
        assert result.status_code == (409 if failure == "conflict" else 503)
        assert list(db.iterdump()) == before
    assert (await admin.http.get("me")).json()["data"]["departmentId"] == a
    for purpose, link in (("activation", activate), ("reset", reset)):
        assert (
            await http.post("auth/link", json={"purpose": purpose, "token": link.split("=")[1]})
        ).status_code == 200


async def test_confirmed_departure_revokes_department_admin(
    owner: Browser, admin: Browser, remote: Directory, directory: DirectorySync
) -> None:
    a = await create(owner, "甲处")
    assert (await owner.http.post(MOVE, json=transfer(a, (2, 1)))).status_code == 200
    version = (await admin.http.get("me")).json()["data"]["version"]
    row = remote.rows.pop(2)
    remote.failed_page = 1
    assert (await owner.http.post("members/sync")).status_code == 503
    assert (await admin.http.get("members")).status_code == 200
    remote.failed_page = None
    run = await directory.sync()
    assert (await admin.http.get("members")).status_code == 401
    remote.rows[2] = row
    await directory.sync()
    assert (await owner.http.patch("accounts/2", json={"action": "restore"})).status_code == 422
    with Session(directory.engine) as db:
        account = db.get_one(Account, 2)
        assert account.role is None and account.session_version == version + 1
        assert snapshot(db, "demo", [2])[0].department_id is None
        audit = db.scalars(
            select(AccountEvent).where(AccountEvent.request_id == f"directory:{run}")
        ).one()
        assert audit.actor_id is None and audit.kind == "admin_revoked_transfer"
