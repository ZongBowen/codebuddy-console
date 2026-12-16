import asyncio
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, SecretStr

from .members import PAGE_SIZE, MemberPage
from .usage import CycleData, QueryPage, ReadProfile, TimeWindow

type ReadPath = Literal[
    "members", "usage/quota-cycle", "usage/members/query", "usage/members/limit-query"
]


class CodeBuddyError(Exception):
    """只携带错误分类、请求 ID 和重试提示，不传递上游响应或异常原文。"""

    def __init__(
        self,
        reason: str,
        request_id: str | None = None,
        *,
        retry_after: float | None = None,
        stop_batches: bool = False,
    ) -> None:
        super().__init__(reason)
        self.request_id = request_id
        self.retry_after = retry_after
        self.stop_batches = stop_batches


def _retry_delay(value: str | None) -> float | None:
    if value is None:
        return 1
    try:
        if value.isascii() and value.isdecimal():
            seconds = int(value)
        else:
            seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
    except ValueError, TypeError, OverflowError:
        return None
    # 超过等待预算时结束本轮，不能提前重试。
    return max(seconds, 0) if seconds <= 30 else None


class CodeBuddyClient:
    """由调用方配置服务基址并管理 AsyncClient 的生命周期。"""

    def __init__(
        self,
        http: httpx.AsyncClient,
        enterprise_id: str,
        token: SecretStr,
        *,
        profile: ReadProfile | None = None,
    ) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", enterprise_id):
            raise ValueError("企业标识无效")
        if http.base_url.scheme != "https" or not token.get_secret_value().strip():
            raise ValueError("需要 HTTPS 服务基址和企业凭据")
        self.enterprise_id = enterprise_id
        self.profile = profile or ReadProfile()
        self._http = http
        self._token = token

    async def _request[T: BaseModel](
        self,
        path: ReadPath,
        model: type[T],
        *,
        params: dict[str, int] | None = None,
        payload: dict[str, object] | None = None,
    ) -> tuple[T, str | None]:
        try:
            response = await self._http.request(
                "GET" if payload is None else "POST",
                f"enterprises/{self.enterprise_id}/openapi/{path}",
                params=params,
                json=payload,
                headers={"Authorization": f"Bearer {self._token.get_secret_value()}"},
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise CodeBuddyError("上游超时", retry_after=1) from None
        except httpx.HTTPError:
            raise CodeBuddyError("上游请求失败") from None

        try:
            body = response.json(parse_float=Decimal)
        except ValueError, InvalidOperation:
            body = None
        if not isinstance(body, dict):
            body = {}
        request_id = body.get("requestId")
        if (
            not isinstance(request_id, str)
            or not re.fullmatch(r"[\w.-]{1,128}", request_id, re.ASCII)
            or request_id in (self.enterprise_id, self._token.get_secret_value())
        ):
            request_id = None

        if response.status_code != 200:
            delay = None
            if response.status_code == 429 or response.is_server_error:
                delay = _retry_delay(response.headers.get("Retry-After"))
            raise CodeBuddyError(
                f"HTTP {response.status_code}",
                request_id,
                retry_after=delay,
                stop_batches=response.status_code in {401, 403, 429} or response.is_server_error,
            )
        if type(body.get("code")) is not int or body["code"] != 0:
            raise CodeBuddyError("上游业务码异常", request_id)

        try:
            return model.model_validate(body.get("data"), context=self.profile), request_id
        except ValueError:
            raise CodeBuddyError(f"{path} 响应字段无效", request_id) from None

    async def _read[T: BaseModel](
        self,
        path: ReadPath,
        model: type[T],
        *,
        params: dict[str, int] | None = None,
        payload: dict[str, object] | None = None,
    ) -> tuple[T, str | None]:
        try:
            return await self._request(path, model, params=params, payload=payload)
        except CodeBuddyError as error:
            # 目录由同步轮次控制重试，避免单独重发其中一页。
            if path == "members" or error.retry_after is None:
                raise
            stop_batches = error.stop_batches
            await asyncio.sleep(error.retry_after)
        try:
            return await self._request(path, model, params=params, payload=payload)
        except CodeBuddyError as retry_error:
            # 保留最后一次的错误和请求 ID，任一次要求停止时都不能继续下一批。
            retry_error.stop_batches |= stop_batches
            raise

    async def members(self, page_num: int) -> tuple[MemberPage, str | None]:
        page, request_id = await self._read(
            "members", MemberPage, params={"pageNum": page_num, "pageSize": PAGE_SIZE}
        )
        if page.page_num != page_num or page.page_size != PAGE_SIZE:
            raise CodeBuddyError("响应分页参数不匹配", request_id)
        remaining = page.total_count - (page_num - 1) * PAGE_SIZE
        if remaining < 0 or len(page.items) != min(PAGE_SIZE, remaining):
            raise CodeBuddyError("本页人数与总数不符", request_id)
        return page, request_id

    async def quota_cycle(self) -> tuple[CycleData, str | None]:
        return await self._read("usage/quota-cycle", CycleData)

    async def query_page(
        self,
        user_ids: tuple[UUID, ...],
        page_num: int,
        page_size: int,
        *,
        window: TimeWindow | None,
        end_inclusive: bool,
    ) -> tuple[QueryPage, str | None]:
        if not user_ids or page_num < 1 or not 1 <= page_size <= 500:
            raise ValueError("成员或分页参数无效")
        payload: dict[str, object] = {
            "userIds": [str(user_id) for user_id in user_ids],
            "pageNum": page_num,
            "pageSize": page_size,
        }
        if window is None:
            return await self._read("usage/members/limit-query", QueryPage, payload=payload)
        payload.update(
            window.parameters(end_inclusive=end_inclusive, zone=self.profile.daily_zone or UTC)
        )
        return await self._read("usage/members/query", QueryPage, payload=payload)
