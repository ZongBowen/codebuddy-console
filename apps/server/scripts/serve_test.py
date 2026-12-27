"""为 Chrome 启动临时单实例。仅使用进程内模拟目录，不加载企业配置。"""

import json
import os
import secrets
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr

from app.accounts.auth import Access, Authentication
from app.accounts.deployment import deliver
from app.accounts.service import bootstrap
from app.core.database import ALEMBIC_INI, check_database, open_database
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyClient
from app.integrations.codebuddy.profiles import get_profile
from app.integrations.codebuddy.usage import SHANGHAI, ReadProfile
from app.main import create_app
from app.quotas import executor as quota_executor
from app.usage import executor


class Directory:
    """前两轮初始化与部署交付，首次手动同步中断，下次复查确认离开。"""

    def __init__(self) -> None:
        self.round = 0
        self.observed = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/usage/quota-cycle"):
            today = datetime.now(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
            end = today + timedelta(days=1)
            data = {
                "cycleType": "monthly",
                "cycleMode": "default",
                "cycleStart": "" if self.observed else (end - timedelta(days=30)).isoformat(),
                "cycleEnd": "" if self.observed else (end - timedelta(seconds=1)).isoformat(),
                "nextCycleStart": "" if self.observed else end.isoformat(),
            }
            self.observed = True
            return httpx.Response(200, json={"code": 0, "data": data})
        assert request.url.path.endswith("/members")
        self.round += 1
        if self.round == 3:
            return httpx.Response(403)
        rows = [
            {"userId": str(UUID(int=i)), "userName": name, "enabled": True}
            for i, name in enumerate(
                ["示例主管", "示例成员", "示例成员", "组织管理员", "研发成员"], 1
            )
            if i != 2 or self.round < 4
        ]
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"pageNum": 1, "pageSize": 200, "totalCount": len(rows), "items": rows},
            },
        )


class DashboardDirectory:
    """A16 四人样例。首日提供全部消费，实时段每人一笔零值，模拟限额变更。"""

    def __init__(self) -> None:
        self.today = datetime.now(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
        self.first = self.today - timedelta(days=1)
        self.limits: dict[str, int | None] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        data: dict[str, object]
        if path.endswith("/members"):
            rows = [
                {"userId": str(UUID(int=i)), "userName": name, "enabled": True}
                for i, name in enumerate(["甲处主管", "甲处同事", "乙处同事", "新成员"], 1)
            ]
            data = {"pageNum": 1, "pageSize": 200, "totalCount": len(rows), "items": rows}
        elif path.endswith("/quota-cycle"):
            end = self.today + timedelta(days=2)
            data = {
                "cycleType": "monthly",
                "cycleMode": "default",
                "cycleStart": self.first.isoformat(),
                "cycleEnd": (end - timedelta(seconds=1)).isoformat(),
                "nextCycleStart": end.isoformat(),
            }
        else:
            body = json.loads(request.content)
            users = body["userIds"]
            if path.endswith("/limit-query"):
                rows = [
                    {
                        "userId": uid,
                        "cycleLimit": self.limits.get(uid, 10),
                        "operator": "上游示例操作人",
                    }
                    for uid in users
                ]
            elif path.endswith("/usage/members/quota/update"):
                # 调额专用样例首批只更新乙处同事，保留甲处主管的占用供复核。
                affected = 0
                for uid in users:
                    if len(users) > 1 and UUID(uid).int == 1:
                        continue
                    self.limits[uid] = body.get("newLimit")
                    affected += 1
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {"affectedCount": affected},
                        "requestId": "mock-write",
                    },
                )
            elif path.endswith("/usage/members/query"):
                rows = [{"userId": uid, "totalUsed": 12.5} for uid in users]
            else:
                assert path.endswith("/usage/members/detail")
                start = datetime.fromisoformat(body["timeRange"]["startTime"])
                amounts = [12.5, 0, 7.25, 0.25]
                rows = [
                    {
                        "principalType": "user",
                        "userId": uid,
                        "usageTime": start.strftime("%Y-%m-%d %H:%M:%S"),
                        "creditConsumed": amounts[UUID(uid).int - 1] if start == self.first else 0,
                    }
                    for uid in users
                ]
            data = {
                "pageNum": 1,
                "pageSize": body["pageSize"],
                "totalCount": len(rows),
                "items": rows,
            }
        return httpx.Response(200, json={"code": 0, "data": data})


def serve(data_dir: Path, listener: socket.socket) -> None:
    origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    app = create_app()
    dashboard = "--dashboard" in sys.argv
    upstream = DashboardDirectory() if dashboard else Directory()
    profile = get_profile("e1-20261215") if dashboard else ReadProfile()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, object]]:
        with open_database(data_dir) as engine:
            check_database(engine)
            async with httpx.AsyncClient(
                base_url="https://example.invalid", transport=httpx.MockTransport(upstream)
            ) as http:
                client = CodeBuddyClient(
                    http, "demo", SecretStr(secrets.token_hex()), profile=profile
                )
                directory = DirectorySync(engine, client)
                auth = Authentication(directory, origin, quota_write_enabled=dashboard)
                uid = UUID(int=1)
                email = "owner@example.com"
                await bootstrap(directory, uid, email=email)
                link = await deliver(directory, uid, email, origin)
                guest = Access(auth, await auth.prepare(""))
                await guest.consume("activation", link.split("=")[1], os.environ["E2E_PASSWORD"])
                print(f"测试服务地址 {origin}", file=sys.stderr, flush=True)
                if dashboard:
                    async with executor.running(auth), quota_executor.running(auth):
                        yield {"auth": auth, "usage_confirmation_time": "00:00"}
                else:
                    yield {"auth": auth}

    app.router.lifespan_context = lifespan
    config = uvicorn.Config(app, lifespan="on", use_colors=False, access_log=False)
    uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    with TemporaryDirectory() as data_dir, socket.socket() as listener:
        os.environ["CODEBUDDY_DATA_DIR"] = data_dir
        command.upgrade(Config(ALEMBIC_INI), "head")
        listener.bind(("127.0.0.1", 0))
        try:
            serve(Path(data_dir), listener)
        except KeyboardInterrupt:
            pass
