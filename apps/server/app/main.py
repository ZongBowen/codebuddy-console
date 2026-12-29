import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from app.accounts.auth import Authentication, Denied
from app.accounts.routes import failure, router
from app.accounts.service import AccountError
from app.core.config import load_settings, public_origin
from app.core.database import check_database, open_database
from app.departments.routes import router as department_router
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.enterprise import enterprise_client
from app.integrations.codebuddy.profiles import get_profile
from app.integrations.routes import router as integration_router
from app.quotas import executor as quota_executor
from app.quotas.routes import router as quota_router
from app.usage import executor
from app.usage.routes import router as usage_router

logger = logging.getLogger("uvicorn.app")
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def omit_search_terms(record: logging.LogRecord) -> bool:
    # Uvicorn 访问日志参数依次为客户端、方法、带查询串的路径、版本、状态码。
    args = record.args
    if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
        record.args = (*args[:2], args[2].partition("?")[0], *args[3:])
    return True


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, object]]:
    logging.getLogger("uvicorn.access").addFilter(omit_search_terms)
    settings = load_settings()
    with open_database(settings.data_dir) as engine:
        revision = check_database(engine)
        logger.info("数据库检查通过 database=ok migration=%s", revision)
        executor.recover_running(engine)
        state: dict[str, object] = {"engine": engine, "migration_version": revision}
        if settings.enterprise_file is None:
            yield state
            return
        origin = public_origin(settings.public_origin or "")
        async with enterprise_client(
            settings.enterprise_file, profile=get_profile(settings.usage_profile)
        ) as client:
            auth = Authentication(
                DirectorySync(engine, client),
                origin,
                integration_version=settings.integration_version,
                quota_write_enabled=settings.quota_write_enabled,
            )
            state["auth"] = auth
            state["usage_confirmation_time"] = settings.usage_confirmation_time
            async with executor.running(auth), quota_executor.running(auth):
                yield state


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

    app.include_router(router)
    app.include_router(department_router)
    app.include_router(usage_router)
    app.include_router(quota_router)
    app.include_router(integration_router)
    for error in (Denied, RequestValidationError, AccountError, CodeBuddyError, SQLAlchemyError):
        app.add_exception_handler(error, failure)

    index = web_dist / "index.html"
    assets = web_dist / "assets"
    if index.is_file() and assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/login", include_in_schema=False)
        @app.get("/", include_in_schema=False)
        async def home() -> FileResponse:
            return FileResponse(
                index,
                headers={
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer",
                    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                },
            )

    return app


app = create_app()
