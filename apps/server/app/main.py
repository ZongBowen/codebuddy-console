import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import load_settings
from app.core.database import check_database, open_database

logger = logging.getLogger("uvicorn.app")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, object]]:
    with open_database(load_settings().data_dir) as engine:
        revision = check_database(engine)
        logger.info("数据库检查通过 database=ok migration=%s", revision)
        yield {"engine": engine, "migration_version": revision}


app = FastAPI(title="CodeBuddy 内部控制台", lifespan=lifespan, openapi_url=None)
