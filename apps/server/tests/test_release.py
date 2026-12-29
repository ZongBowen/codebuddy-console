"""M3-04。只对隔离的临时库演练发布失败、修复和部署端凭据轮换。"""

import sqlite3
from contextlib import closing
from datetime import timedelta
from functools import partial
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.config import Config
from conftest import ORIGIN, OWNER, Browser, Directory
from sqlalchemy.exc import OperationalError

from app import main
from app.accounts.auth import Authentication
from app.accounts.deployment import deliver
from app.accounts.service import bootstrap
from app.core.database import ALEMBIC_INI
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.enterprise import BASE_URL, enterprise_client
from scripts.check_release import check_release


@pytest.mark.anyio
async def test_failed_upgrade_blocks_start_until_repaired(
    data_dir: Path, head: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "0013")
    path = data_dir / "console.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            INSERT INTO directory_sync_runs (enterprise_id, status, scan, page_num)
            VALUES ('demo', 'failed', 1, 0)
        """)
        # 0014 最后一步才会遇到同名索引，验证前面的建表和加列一并回滚。
        db.execute("CREATE INDEX ix_quota_audit_preview ON quota_audit_logs(id)")
    with pytest.raises(OperationalError, match="ix_quota_audit_preview"):
        command.upgrade(config, "head")
    with pytest.raises(RuntimeError, match="迁移版本不匹配"):
        check_release()
    monkeypatch.setenv("CODEBUDDY_QUOTA_WRITE_ENABLED", "true")
    with pytest.raises(RuntimeError, match="迁移版本不匹配"):
        async with main.lifespan(main.app):
            pytest.fail("迁移失败时不得启动应用或执行器")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0013",)]
        assert not db.execute("SELECT 1 FROM sqlite_schema WHERE name='quota_throttles'").fetchone()
        assert "execution_confirmed" not in [
            row[1] for row in db.execute("PRAGMA table_info(quota_operations)")
        ]
        assert db.execute("SELECT status FROM directory_sync_runs").fetchall() == [("failed",)]
        db.execute("DROP INDEX ix_quota_audit_preview")
    monkeypatch.setenv("CODEBUDDY_QUOTA_WRITE_ENABLED", "false")
    command.upgrade(config, "head")
    command.check(config)
    assert check_release() == head
    async with main.lifespan(main.app) as state:
        assert state["migration_version"] == head


@pytest.mark.parametrize("damage", ["index", "predicate", "foreign_key"])
def test_release_rejects_broken_constraints(migrated_dir: Path, damage: str) -> None:
    with closing(sqlite3.connect(migrated_dir / "console.sqlite3")) as db, db:
        if damage == "foreign_key":
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("""
                INSERT INTO quota_batch_targets (enterprise_id,operation_id,member_id,batch_id)
                VALUES ('demo',1,2,3)
            """)
        else:
            db.execute("DROP INDEX uq_quota_member_active")
            if damage == "predicate":
                db.execute("""
                    CREATE UNIQUE INDEX uq_quota_member_active
                    ON quota_operation_items(enterprise_id, member_id)
                    WHERE released_at IS NOT NULL
                """)
    with pytest.raises(RuntimeError, match="外键" if damage == "foreign_key" else "唯一索引"):
        check_release()


@pytest.mark.anyio
async def test_rotate_credentials_then_sync_and_login(
    remote: Directory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    file = tmp_path / "mock.env"
    valid = remote.token.get_secret_value()
    expired = token_urlsafe()

    def configure(key: str, version: str) -> None:
        file.write_text(f"baseUrl={BASE_URL}\nenterpriseId=demo\napiKey={key}\n")
        monkeypatch.setenv("CODEBUDDY_INTEGRATION_VERSION", version)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.headers["Authorization"] != f"Bearer {valid}":
            return httpx.Response(401, json={"message": expired, "requestId": expired})
        return remote(request)

    monkeypatch.setenv("CODEBUDDY_ENTERPRISE_FILE", str(file))
    monkeypatch.setenv("CODEBUDDY_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setattr(main, "DirectorySync", partial(DirectorySync, clock=lambda: remote.now))
    monkeypatch.setattr(
        main,
        "enterprise_client",
        partial(enterprise_client, transport=httpx.MockTransport(respond)),
    )
    configure(valid, "initial")
    async with main.lifespan(main.app) as state:
        auth = state["auth"]
        assert isinstance(auth, Authentication)
        await bootstrap(auth.directory, UUID(int=1), email=OWNER)
        link = await deliver(auth.directory, UUID(int=1), OWNER, ORIGIN)
        owner = Browser(auth)
        async with owner.http:
            await owner.consume(link)
            await owner.login(OWNER)
    configure(expired, "expired")
    remote.now += timedelta(minutes=16)
    async with main.lifespan(main.app) as state:
        auth = state["auth"]
        assert isinstance(auth, Authentication)
        stale = Browser(auth)
        stale.http.cookies.update(owner.http.cookies)
        async with stale.http:
            denied = await stale.http.get("integration")
            assert denied.status_code == 503
            assert denied.json()["error"]["code"] == "DIRECTORY_UNAVAILABLE"
            stale.password = owner.password
            await stale.login(OWNER, 503)

    configure(valid, "rotated")
    remote.calls.clear()
    async with main.lifespan(main.app) as state:
        auth = state["auth"]
        assert isinstance(auth, Authentication)
        assert not auth.quota_write_enabled
        await auth.directory.client.members(1)
        fresh = Browser(auth)
        fresh.password = owner.password
        async with fresh.http:
            # 与部署端恢复流程一致，过期目录由登录发起完整同步。
            await fresh.login(OWNER)
            assert remote.calls == [1, 1, 2]
            status = await fresh.http.get("integration")
            assert status.json()["data"]["integrationVersion"] == "rotated"
            probe = await fresh.http.post("integration/test")
            assert probe.status_code == 200
    hidden = all(
        key not in caplog.text + denied.text + status.text + probe.text
        for key in (valid, expired, owner.password)
    )
    assert hidden
