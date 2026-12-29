"""M3-04 / A20。只读连接、双角色限制与诊断脱敏。"""

import asyncio
import sqlite3
from contextlib import closing
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from conftest import Browser, Directory
from pydantic import SecretStr

from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.enterprise import BASE_URL

pytestmark = pytest.mark.anyio
STATUS = "integration"
PROBE = "integration/test"


async def test_p7_rejects_before_network(owner: Browser, admin: Browser, remote: Directory) -> None:
    remote.calls.clear()
    anonymous = Browser(owner.auth)
    async with anonymous.http as http:
        assert (await http.get(STATUS)).status_code == 401
        assert (await http.post(PROBE)).status_code == 401
    for headers in [{"Origin": "https://other.example.com"}, {"X-CSRF-Token": ""}]:
        assert (await owner.http.post(PROBE, headers=headers)).status_code == 403
    assert (await owner.http.post(PROBE, json={"url": "https://invalid"})).status_code == 422
    assert (await owner.http.post(PROBE + "?enterprise=other")).status_code == 422
    assert (await owner.http.get(STATUS + "?enterprise=other")).status_code == 422
    assert (await owner.http.get(PROBE)).status_code == 405
    # 目录过期，无权限的请求连资格刷新也不能触发。
    remote.now += timedelta(minutes=16)
    for response in (await admin.http.get(STATUS), await admin.http.post(PROBE)):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"
    assert not remote.calls


async def test_p7_probe_does_not_publish_partial_directory(
    owner: Browser, remote: Directory
) -> None:
    remote.calls.clear()
    owner.auth.integration_version = "release-2"
    response = await owner.http.get(STATUS)
    assert response.headers["cache-control"] == "no-store"
    before = response.json()["data"]
    assert before == {
        "readProfile": "default",
        "integrationVersion": "release-2",
        "quotaWriteEnabled": False,
        "lastSyncAt": remote.now.isoformat(timespec="microseconds"),
    }
    assert not remote.calls
    remote.now += timedelta(minutes=1)
    remote.rows[1]["enabled"] = False
    with closing(sqlite3.connect(remote.path)) as db:
        runs = db.execute("SELECT count(*) FROM directory_sync_runs").fetchone()
        result = await owner.http.post(PROBE)
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["data"] == {
            "checkedAt": remote.now.isoformat(timespec="microseconds"),
            "integrationVersion": "release-2",
        }
        assert (await owner.http.get(STATUS)).json()["data"] == before
        assert db.execute("SELECT count(*) FROM directory_sync_runs").fetchone() == runs
    assert remote.calls == [1]


@pytest.mark.parametrize(
    "case",
    [
        "success",
        "denied",
        "malformed",
        "timeout",
        "logout",
        "logout_failed",
        "revoked",
        "unknown",
        "unwrapped",
        "logout_unwrapped",
    ],
)
async def test_p7_check_after_read_and_redaction(
    owner: Browser,
    remote: Directory,
    directory: DirectorySync,
    case: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    started, resume = asyncio.Event(), asyncio.Event()
    secret = remote.token.get_secret_value()

    async def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path.endswith("/members")
        if case == "revoked" and started.is_set():
            return remote(request)
        started.set()
        await resume.wait()
        if case in ("success", "logout", "revoked"):
            return remote(request)
        if case.endswith("unwrapped"):
            raise RuntimeError(secret)
        if case == "unknown":
            raise CodeBuddyError(secret, str(UUID(int=1)))
        if case == "timeout":
            raise httpx.ReadTimeout(secret)
        return httpx.Response(
            200 if case == "malformed" else 401,
            json={"code": 0, "data": secret, "requestId": str(UUID(int=1)), "message": "同名成员"},
        )

    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(directory, "client", CodeBuddyClient(http, "demo", remote.token))
        async with asyncio.timeout(5):
            pending = asyncio.create_task(owner.http.post(PROBE))
            await started.wait()
            owner.auth.integration_version = "rotated"
            if case.startswith("logout"):
                assert (await owner.http.post("auth/logout")).status_code == 200
            if case == "revoked":
                remote.rows[1]["enabled"] = False
                await directory.sync()
            resume.set()
            try:
                response = await pending
            except RuntimeError:
                raise AssertionError("未包装异常越过探测边界") from None
    if case == "success":
        assert response.status_code == 200
        assert response.json()["data"]["integrationVersion"] == "1"
        assert not caplog.messages
        return
    if case.startswith("logout") or case == "revoked":
        assert response.status_code == 401
        assert "integrationVersion" not in response.json()
    else:
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "CONNECTION_FAILED"
        category = {
            "denied": "authentication",
            "malformed": "invalid_response",
            "timeout": "timeout",
            "unknown": "other",
            "unwrapped": "other",
        }[case]
        rid = response.json()["requestId"]
        assert caplog.messages == [f"企业连接测试失败 request_id={rid} category={category}"]
        assert response.json()["integrationVersion"] == "1"
    assert UUID(response.json()["requestId"]).version == 4
    assert response.headers["cache-control"] == "no-store"
    redacted = all(
        value not in response.text + caplog.text
        for value in (secret, "同名成员", str(UUID(int=1)), "checkedAt")
    )
    assert redacted


async def test_non_ascii_authorization_header_is_redacted(
    owner: Browser,
    remote: Directory,
    directory: DirectorySync,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    remote.calls.clear()
    token = SecretStr(remote.token.get_secret_value() + "\u00a0")
    async with httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(remote)) as http:
        monkeypatch.setattr(directory, "client", CodeBuddyClient(http, "demo", token))
        try:
            response = await owner.http.post(PROBE)
        except UnicodeEncodeError:
            raise AssertionError("认证头编码失败应按脱敏的连接失败处理") from None
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["error"]["code"] == "CONNECTION_FAILED"
        rid = body["requestId"]
        assert UUID(rid).version == 4
        assert caplog.messages == [f"企业连接测试失败 request_id={rid} category=invalid_header"]
        remote.now += timedelta(minutes=16)
        unavailable = await owner.http.post(PROBE)
        assert unavailable.status_code == 503
        assert unavailable.json()["error"]["code"] == "DIRECTORY_UNAVAILABLE"
    assert not remote.calls
    hidden = remote.token.get_secret_value() not in caplog.text + response.text + unavailable.text
    assert hidden
