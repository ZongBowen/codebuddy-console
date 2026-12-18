"""服务和部署端命令共用的受控企业配置和只读客户端。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv.parser import parse_stream
from pydantic import SecretStr

from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.usage import ReadProfile

BASE_URL = "https://api.copilot.tencent.com/api/v1"


def read_config(path: Path) -> dict[str, str | None]:
    # dotenv_values 会跳过语法错误，可能留下原企业的有效配置。
    values: dict[str, str | None] = {}
    with path.open(encoding="utf-8") as stream:
        for binding in parse_stream(stream):
            if binding.error:
                raise ValueError("配置文件语法错误")
            if binding.key is not None:
                values[binding.key] = binding.value
    return values


@asynccontextmanager
async def enterprise_client(
    config: Path,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    profile: ReadProfile | None = None,
) -> AsyncIterator[CodeBuddyClient]:
    values = read_config(config)
    if (values.get("baseUrl") or "").rstrip("/") != BASE_URL:
        raise ValueError("请核对标准服务基址")
    async with httpx.AsyncClient(
        base_url=BASE_URL, trust_env=False, timeout=15, transport=transport
    ) as http:
        yield CodeBuddyClient(
            http,
            values.get("enterpriseId") or "",
            SecretStr(values.get("apiKey") or ""),
            profile=profile,
        )
