"""部署端重新设置超级管理员。换人时同时停用原超管账户。"""

import argparse
import asyncio
import logging
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from uuid import UUID

from argon2.exceptions import HashingError
from sqlalchemy.exc import SQLAlchemyError

from app.accounts.deployment import reset_super_admin
from app.accounts.service import AccountError
from app.core.config import load_settings
from app.core.database import check_database, open_database
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.enterprise import enterprise_client


async def run(config: Path, uid: UUID, email: str, password: str, confirmation: str) -> None:
    with open_database(load_settings().data_dir) as engine:
        check_database(engine)
        async with enterprise_client(config) as client:
            await reset_super_admin(
                DirectorySync(engine, client), uid, email, password, confirmation
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--env-file", type=Path, required=True, help="已授权企业的受控配置文件")
    try:
        args = parser.parse_args()
    except argparse.ArgumentError:
        # 不回显误传到命令行的凭据。
        parser.error("请仅通过 --env-file 指定企业配置文件")

    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            uid = UUID(getpass("请输入已核验的成员 UUID（不回显）").strip())
            email = getpass("请输入本人确认的登录邮箱（不回显）")
            password = getpass("请输入新密码（12 至 256 个字符，不回显）")
            confirmation = getpass("请再次输入新密码（不回显）")
    except ValueError:
        print("操作中止，请核对成员 UUID")
        return 1
    except GetPassWarning, EOFError, OSError, KeyboardInterrupt:
        print("操作中止，请在支持隐藏输入的终端完成重新设置")
        return 1

    try:
        asyncio.run(run(args.env_file, uid, email, password, confirmation))
    except AccountError as error:
        print(f"操作中止，{error}")
        return 1
    except CodeBuddyError, HashingError, OSError, ValueError, RuntimeError, SQLAlchemyError:
        print("操作中止，请核对配置、数据目录、成员同步与账户记录")
        return 1
    print("超级管理员已重新设置，可用新凭据登录")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
