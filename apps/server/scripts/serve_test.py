"""为浏览器测试启动独立的单实例服务，退出时清除临时库。"""

import os
from tempfile import TemporaryDirectory

import uvicorn
from alembic import command
from alembic.config import Config

from app.core.database import ALEMBIC_INI
from app.main import app

if __name__ == "__main__":
    with TemporaryDirectory() as data_dir:
        os.environ["CODEBUDDY_DATA_DIR"] = data_dir
        command.upgrade(Config(ALEMBIC_INI), "head")
        uvicorn.run(app, host="127.0.0.1", port=0, lifespan="on", use_colors=False)
