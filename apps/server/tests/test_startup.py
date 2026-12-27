import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager, closing
from functools import partial
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from pydantic import ValidationError
from sqlalchemy import inspect

from app.core.config import load_settings, public_origin
from app.core.database import ALEMBIC_INI, open_database
from app.main import app


def test_data_dir_is_required_and_absolute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEBUDDY_DATA_DIR", raising=False)
    with pytest.raises(ValidationError, match="data_dir"):
        load_settings()
    monkeypatch.setenv("CODEBUDDY_DATA_DIR", "relative")
    with pytest.raises(ValidationError, match="绝对路径"):
        load_settings()


def test_upgrade_from_empty_and_repeat(data_dir: Path, head: str) -> None:
    config = Config(ALEMBIC_INI)
    assert not data_dir.exists()
    for _ in range(2):
        command.upgrade(config, "head")
        with closing(sqlite3.connect(data_dir / "console.sqlite3")) as db:
            assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [(head,)]
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    command.check(config)


def test_symlink_parent_locks_database_directory(migrated_dir: Path, tmp_path: Path) -> None:
    child = migrated_dir / "child"
    child.mkdir()
    link = tmp_path / "link"
    link.symlink_to(child, target_is_directory=True)

    with open_database(link / "..") as engine, engine.connect() as connection:
        with pytest.raises(RuntimeError, match="数据目录已被占用"):
            with open_database(migrated_dir):
                pytest.fail("同一实际目录不能取得第二把锁")
        database = connection.exec_driver_sql("PRAGMA database_list").one()
        assert Path(database.file) == migrated_dir / "console.sqlite3"
    assert not (tmp_path / "console.sqlite3").exists()


@pytest.fixture(params=["current", "check"])
def diagnose(request: pytest.FixtureRequest) -> Callable[[], None]:
    config = Config(ALEMBIC_INI)
    if request.param == "current":
        return partial(command.current, config, check_heads=True)
    return partial(command.check, config)


def test_diagnostics_do_not_create_database(data_dir: Path, diagnose: Callable[[], None]) -> None:
    with pytest.raises(RuntimeError, match="数据库不存在"):
        diagnose()
    assert not data_dir.exists()

    data_dir.mkdir()
    with pytest.raises(RuntimeError, match="数据库不存在"):
        diagnose()
    assert not list(data_dir.iterdir())


def test_diagnostics_preserve_journal_mode(
    migrated_dir: Path, diagnose: Callable[[], None]
) -> None:
    path = migrated_dir / "console.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode = DELETE").fetchone() == ("delete",)
    diagnose()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)


def test_check_does_not_create_version_table(data_dir: Path) -> None:
    data_dir.mkdir()
    path = data_dir / "console.sqlite3"
    path.touch()
    with pytest.raises(CommandError):
        command.check(Config(ALEMBIC_INI))
    assert path.stat().st_size == 0


@pytest.mark.anyio
async def test_restart_and_connection_settings(migrated_dir: Path, head: str) -> None:
    for _ in range(2):
        async with app.router.lifespan_context(app) as state:
            assert state is not None
            assert state["migration_version"] == head
            engine = state["engine"]
            with engine.connect() as first, engine.connect() as second:
                for connection in (first, second):
                    assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
                    assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
                    assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
            with pytest.raises(RuntimeError, match="数据目录已被占用"):
                command.upgrade(Config(ALEMBIC_INI), "head")


@pytest.mark.anyio
async def test_startup_passes_configured_usage_profile(
    migrated_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from app.integrations.codebuddy.profiles import get_profile

    config_path = tmp_path / "enterprise.env"
    config_path.write_text(
        "baseUrl=https://api.copilot.tencent.com/api/v1\nenterpriseId=demo\napiKey=test\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEBUDDY_ENTERPRISE_FILE", str(config_path))
    monkeypatch.setenv("CODEBUDDY_PUBLIC_ORIGIN", "https://console.example.com")
    monkeypatch.setenv("CODEBUDDY_USAGE_PROFILE", "e1-20261215")
    monkeypatch.setenv("CODEBUDDY_INTEGRATION_VERSION", "demo-2")
    captured: dict[str, object] = {}

    @asynccontextmanager
    async def fake_enterprise_client(config: Path, *, profile: object = None):
        captured["config"] = config
        captured["profile"] = profile
        yield SimpleNamespace(enterprise_id="demo", profile=profile)

    monkeypatch.setattr("app.main.enterprise_client", fake_enterprise_client)
    async with app.router.lifespan_context(app) as state:
        assert state is not None
        assert captured["config"] == config_path
        assert captured["profile"] == get_profile("e1-20261215")
        assert state["auth"].integration_version == "demo-2"
        assert not state["auth"].quota_write_enabled
    monkeypatch.setenv("CODEBUDDY_QUOTA_WRITE_ENABLED", "true")
    async with app.router.lifespan_context(app) as state:
        assert state is not None and state["auth"].quota_write_enabled
    monkeypatch.setenv("CODEBUDDY_QUOTA_WRITE_ENABLED", "unknown")
    with pytest.raises(ValidationError):
        load_settings()


@pytest.mark.anyio
async def test_startup_does_not_initialize_missing_database(data_dir: Path) -> None:
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        async with app.router.lifespan_context(app):
            pytest.fail("未迁移的目录不能启动")
    assert not data_dir.exists()


@pytest.mark.anyio
@pytest.mark.parametrize("version", [None, "unknown"])
async def test_invalid_revision_releases_lock(migrated_dir: Path, version: str | None) -> None:
    with closing(sqlite3.connect(migrated_dir / "console.sqlite3")) as db:
        if version is None:
            db.execute("DROP TABLE alembic_version")
        else:
            db.execute("UPDATE alembic_version SET version_num = ?", (version,))
        db.commit()

    with pytest.raises(RuntimeError, match="迁移版本不匹配"):
        async with app.router.lifespan_context(app):
            pytest.fail("缺少版本或版本不匹配时不能启动")

    # 失败后能重新取得锁，且应用没有擅自建表或改写版本。
    with open_database(migrated_dir) as engine, engine.connect() as connection:
        if version is None:
            assert not inspect(connection).has_table("alembic_version")
        else:
            assert (
                connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                == version
            )


@pytest.mark.anyio
async def test_wal_requires_explicit_migration(migrated_dir: Path) -> None:
    with closing(sqlite3.connect(migrated_dir / "console.sqlite3")) as db:
        assert db.execute("PRAGMA journal_mode = DELETE").fetchone() == ("delete",)
    with pytest.raises(RuntimeError, match="未启用 WAL"):
        async with app.router.lifespan_context(app):
            pytest.fail("未启用 WAL 时不能启动")

    command.upgrade(Config(ALEMBIC_INI), "head")
    async with app.router.lifespan_context(app) as state:
        assert state is not None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://CONSOLE.example.com:443/", "https://console.example.com"),
        ("https://CONSOLE.example.com:08443", "https://console.example.com:8443"),
        ("http://LOCALHOST:80", "http://localhost"),
        ("https://[2001:0db8::1]:443", "https://[2001:db8::1]"),
        ("https://例子.测试", "https://xn--fsqu00a.xn--0zwm56d"),
    ],
)
def test_public_origin_matches_browser(value: str, expected: str) -> None:
    assert public_origin(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com:bad",
        "https://example.com:65536",
        "https://example.com:",
        "https://example.com:0",
        "https://example.com:443/path",
        "https://example.com?x",
        "https://example.com#fragment",
        "https://name@example.com",
        "http://example.com",
        "https://host\\other",
        "https://example.com/path/..",
    ],
)
def test_public_origin_rejects_invalid_deployment(value: str) -> None:
    with pytest.raises(ValueError):
        public_origin(value)
