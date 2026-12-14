from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CODEBUDDY_")

    data_dir: Path

    @field_validator("data_dir")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("CODEBUDDY_DATA_DIR 必须是绝对路径")
        return value


def load_settings() -> Settings:
    return Settings.model_validate({})
