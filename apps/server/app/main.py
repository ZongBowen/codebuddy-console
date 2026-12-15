import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import load_settings
from app.core.database import check_database, open_database

logger = logging.getLogger("uvicorn.app")
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, object]]:
    with open_database(load_settings().data_dir) as engine:
        revision = check_database(engine)
        logger.info("数据库检查通过 database=ok migration=%s", revision)
        yield {"engine": engine, "migration_version": revision}


class HealthData(BaseModel):
    status: Literal["ok"]


class HealthMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(BaseModel):
    data: HealthData
    meta: HealthMeta
    request_id: UUID = Field(alias="requestId")


async def health(response: Response) -> HealthResponse:
    """公开只读，仅确认本地接口可以响应。不查询数据库或企业服务。"""
    response.headers["Cache-Control"] = "no-store"
    return HealthResponse(data=HealthData(status="ok"), meta=HealthMeta(), requestId=uuid4())


def create_app(web_dist: Path = WEB_DIST) -> FastAPI:
    app = FastAPI(title="CodeBuddy 内部控制台", lifespan=lifespan, openapi_url=None)
    app.add_api_route(
        "/api/v1/health",
        health,
        methods=["GET"],
        operation_id="getHealth",
        summary="检查本地服务响应",
    )

    index = web_dist / "index.html"
    assets = web_dist / "assets"
    if index.is_file() and assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/", include_in_schema=False)
        async def home() -> FileResponse:
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
