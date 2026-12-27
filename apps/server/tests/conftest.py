import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr

from app.accounts.auth import Authentication
from app.accounts.deployment import deliver
from app.accounts.routes import COOKIE
from app.accounts.service import bootstrap
from app.core.database import ALEMBIC_INI, open_database
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.enterprise import BASE_URL
from app.main import create_app

pytest_plugins = ("usage_support",)


@pytest.fixture(autouse=True)
def isolate_enterprise_config(monkeypatch: pytest.MonkeyPatch) -> None:
    # 配置测试在此基础上注入临时文件，不能继承运行主机的企业配置。
    monkeypatch.delenv("CODEBUDDY_ENTERPRISE_FILE", raising=False)
    monkeypatch.delenv("CODEBUDDY_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("CODEBUDDY_USAGE_CONFIRMATION_TIME", raising=False)
    monkeypatch.delenv("CODEBUDDY_INTEGRATION_VERSION", raising=False)
    monkeypatch.delenv("CODEBUDDY_QUOTA_WRITE_ENABLED", raising=False)


@pytest.fixture(scope="session")
def head() -> str:
    revision = ScriptDirectory.from_config(Config(ALEMBIC_INI)).get_current_head()
    assert revision
    return revision


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "控制台 数据"
    monkeypatch.setenv("CODEBUDDY_DATA_DIR", str(directory))
    return directory


@pytest.fixture
def migrated_dir(data_dir: Path) -> Path:
    command.upgrade(Config(ALEMBIC_INI), "head")
    return data_dir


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


ORIGIN = "https://console.example.com"
OWNER = "owner@example.com"
ADMIN = "admin@example.com"


class Browser:
    def __init__(self, auth: Authentication) -> None:
        app = create_app()

        @app.middleware("http")
        async def inject(request, call_next):
            request.state.auth = auth
            request.state.usage_confirmation_time = self.confirmation_time
            return await call_next(request)

        self.auth = auth
        self.confirmation_time: str | None = None
        self.http = httpx.AsyncClient(
            base_url=ORIGIN + "/api/v1/",
            transport=httpx.ASGITransport(app=app),
            headers={"Origin": ORIGIN},
        )
        self.password = token_urlsafe(24)

    async def prepare(self) -> None:
        response = await self.http.get("auth/csrf")
        assert response.status_code == 200
        for part in ("Secure", "HttpOnly", "SameSite=lax", "Path=/"):
            assert part in response.headers["set-cookie"]
        self.http.headers["X-CSRF-Token"] = response.json()["data"]["csrfToken"]

    async def login(self, email: str, status: int = 200) -> None:
        await self.prepare()
        old = self.http.cookies[COOKIE]
        token = self.http.headers["X-CSRF-Token"]
        result = await self.http.post(
            "auth/login", json={"email": email, "password": self.password}
        )
        assert result.status_code == status
        if status == 200:
            assert self.http.cookies[COOKIE] != old
            new = result.json()["data"]["csrfToken"]
            assert token != new
            self.http.headers["X-CSRF-Token"] = new

    async def consume(self, link: str, *, reset: bool = False, status: int = 200) -> None:
        await self.prepare()
        result = await self.http.post(
            "auth/reset-password" if reset else "auth/activate",
            json={"token": link.split("=")[1], "password": self.password},
        )
        assert result.status_code == status

    async def confirmation(self, aid: int) -> dict[str, object]:
        rows = (await self.http.get("accounts")).json()["data"]
        row = next(item for item in rows if item["id"] == aid)
        return {"email": row["email"], "version": row["version"]}

    async def link(self, aid: int, purpose: str = "activation") -> str:
        result = await self.http.post(
            f"accounts/{aid}/{purpose}", json=await self.confirmation(aid)
        )
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        value = result.json()["data"]["link"]
        assert value.startswith(ORIGIN + "/login#" + purpose + "=")
        return value

    async def open(self, email: str = ADMIN, member: int = 2, role: str = "admin") -> int:
        result = await self.http.post(
            "accounts", json={"email": email, "memberId": member, "role": role}
        )
        assert result.status_code == 200
        return result.json()["data"]["id"]


@pytest.fixture
async def owner(directory: DirectorySync) -> AsyncIterator[Browser]:
    await bootstrap(directory, UUID(int=1), email=OWNER)
    browser = Browser(Authentication(directory, ORIGIN))
    link = await deliver(directory, UUID(int=1), OWNER, ORIGIN)
    await browser.consume(link)
    await browser.login(OWNER)
    yield browser
    await browser.http.aclose()


@pytest.fixture
async def admin(owner: Browser) -> AsyncIterator[Browser]:
    aid = await owner.open()
    assert aid == 2
    browser = Browser(owner.auth)
    await browser.consume(await owner.link(aid))
    await browser.login(ADMIN)
    yield browser
    await browser.http.aclose()
