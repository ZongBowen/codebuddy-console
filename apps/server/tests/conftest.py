from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.database import ALEMBIC_INI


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
