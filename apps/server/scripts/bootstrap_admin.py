"""部署端初始化首位超级管理员。全量同步目录后创建待激活账户。"""

import argparse
import asyncio
import logging
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.accounts.service import AccountError, bootstrap
from app.core.config import load_settings
from app.core.database import check_database, open_database
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.enterprise import enterprise_client


async def run(
    config: Path, user_id: UUID, *, email: str, transport: httpx.AsyncBaseTransport | None = None
) -> int:
    try:
        with open_database(load_settings().data_dir) as engine:
            check_database(engine)
            async with enterprise_client(config, transport=transport) as client:
                await bootstrap(DirectorySync(engine, client), user_id, email=email)
    except AccountError as error:
        print(f"初始化中止，{error}")
        return 1
    except CodeBuddyError as error:
        print(f"成员同步失败，{error}")
        return 1
    except OSError, ValueError, RuntimeError, SQLAlchemyError:
        print("请核对受控配置、数据目录、实例占用和迁移版本")
        return 1
    print("首位超级管理员已开通，等待激活")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True, help="已授权企业的受控配置文件")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        # getpass 无法关闭回显时默认会回退到普通输入，此处必须停止。
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            user_id = UUID(getpass("请输入已核验的成员 UUID（不回显）").strip())
            email = getpass("请输入本人确认的登录邮箱（不回显）")
    except ValueError:
        print("请核对成员 UUID")
        return 1
    except GetPassWarning, EOFError, OSError:
        print("请在支持隐藏输入的终端完成初始化")
        return 1
    return asyncio.run(run(args.env_file, user_id, email=email))


if __name__ == "__main__":
    raise SystemExit(main())
