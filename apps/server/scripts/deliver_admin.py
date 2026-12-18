"""部署端仅向首位超级管理员交付首次激活链接。"""

import argparse
import asyncio
import logging
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from app.accounts.deployment import deliver
from app.accounts.service import AccountError
from app.core.config import load_settings
from app.core.database import check_database, open_database
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.enterprise import enterprise_client


async def run(config: Path, uid: UUID, email: str) -> str:
    settings = load_settings()
    with open_database(settings.data_dir) as engine:
        check_database(engine)
        async with enterprise_client(config) as client:
            return await deliver(
                DirectorySync(engine, client), uid, email, settings.public_origin or ""
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True, help="已授权企业的受控配置文件")
    parser.add_argument(
        "mode",
        choices=["activation"],
        help="交付首位超级管理员的首次激活链接",
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        with open("/dev/tty", "w", encoding="utf-8") as terminal, warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            uid = UUID(getpass("请输入已核验的成员 UUID（不回显）").strip())
            email = getpass("请输入本人确认的登录邮箱（不回显）")
            link = asyncio.run(run(args.env_file, uid, email))
            terminal.write("仅向本人交付，链接只展示一次。\n" + link + "\n")
            return 0
    except AccountError as error:
        print(f"操作中止，{error}")
    except (
        CodeBuddyError,
        GetPassWarning,
        ValueError,
        EOFError,
        OSError,
        RuntimeError,
        SQLAlchemyError,
    ):
        print("操作中止，请核对终端、配置、成员同步与数据目录")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
