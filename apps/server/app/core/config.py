from pathlib import Path

from pydantic import AnyHttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CODEBUDDY_")

    data_dir: Path
    enterprise_file: Path | None = None
    public_origin: str | None = None

    @field_validator("data_dir")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("CODEBUDDY_DATA_DIR 必须是绝对路径")
        return value


def load_settings() -> Settings:
    return Settings.model_validate({})


def public_origin(value: str) -> str:
    """只接受来源本身，再按浏览器规则序列化主机和端口。"""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(value)
        if (
            not parts.hostname
            or parts.username is not None
            or parts.path not in ("", "/")
            or parts.netloc.endswith(":")
            or any(c in value for c in "\\?#")
            or any(c.isspace() or ord(c) < 32 for c in value)
        ):
            raise ValueError
        url = AnyHttpUrl(value)
        if url.port == 0 or (url.scheme == "http" and url.host not in ("127.0.0.1", "localhost")):
            raise ValueError
    except ValueError:
        raise ValueError("请配置有效的控制台 HTTPS 来源") from None
    return str(url).removesuffix("/")
