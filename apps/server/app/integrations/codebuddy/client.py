import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, SecretStr, StrictInt

from .details import MAX_DETAIL_DAYS, MAX_PAGE_SIZE, DetailPage, MemberEvent
from .members import PAGE_SIZE, MemberPage
from .usage import SHANGHAI, CycleData, QueryPage, ReadProfile, TimeWindow

type ReadPath = Literal[
    "members",
    "usage/quota-cycle",
    "usage/members/query",
    "usage/members/limit-query",
    "usage/members/detail",
]


class QuotaUpdate(BaseModel):
    affected_count: StrictInt = Field(alias="affectedCount", ge=0, le=2**63 - 1)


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
        # 单次请求只允许短等待。持久化的调额回查还需知道完整等待时长。
        self.retry_delay = retry_after
        self.retry_after = retry_after if retry_after is not None and retry_after <= 30 else None
        self.stop_batches = stop_batches


class InvalidQueryPage(CodeBuddyError):
    """整页字段异常，单独传递本批明确无效的成员位置，异常中不保留 UUID 或响应。"""

    def __init__(self, reason: str, request_id: str | None, data: object, user_ids: object) -> None:
        super().__init__(reason, request_id)
        invalid = data.get("invalidUserIds") if isinstance(data, dict) else None
        self.invalid_positions: list[int] = []
        if not isinstance(invalid, list) or not isinstance(user_ids, list):
            return
        reported: set[str] = set()
        for value in invalid:
            if isinstance(value, str):
                try:
                    reported.add(str(UUID(value)))
                except ValueError:
                    continue
        self.invalid_positions = [i for i, uid in enumerate(user_ids) if uid in reported]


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
    return max(seconds, 0)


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
        path: ReadPath | Literal["usage/members/quota/update"],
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
        except UnicodeEncodeError:
            # HTTPX 构造认证头时可能在发出请求之前失败，异常中含原始头值。
            raise CodeBuddyError("上游请求编码失败") from None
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
            reason = f"{path} 响应字段无效"
            if model is QueryPage and payload is not None:
                raise InvalidQueryPage(
                    reason, request_id, body.get("data"), payload.get("userIds")
                ) from None
            raise CodeBuddyError(reason, request_id) from None

    async def _read[T: BaseModel](
        self,
        path: ReadPath,
        model: type[T],
        *,
        params: dict[str, int] | None = None,
        payload: dict[str, object] | None = None,
        before_request: Callable[[], object] | None = None,
    ) -> tuple[T, str | None]:
        if before_request:
            before_request()
        try:
            return await self._request(path, model, params=params, payload=payload)
        except CodeBuddyError as error:
            # 目录由同步轮次控制重试，避免单独重发其中一页。
            if path == "members" or error.retry_after is None:
                raise
            stop_batches = error.stop_batches
            await asyncio.sleep(error.retry_after)
        try:
            if before_request:
                before_request()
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

    async def update_quota(
        self, user_ids: tuple[UUID, ...], cycle_type: str, limit_type: str, new_limit: int | None
    ) -> tuple[int, str | None]:
        """仅接受具体成员。写调用绝不经过 _read 的退避重试。"""
        if not 1 <= len(user_ids) <= 20 or len(set(user_ids)) != len(user_ids):
            raise ValueError("调额成员批次无效")
        if not cycle_type.strip():
            raise ValueError("调额周期无效")
        payload: dict[str, object] = {
            "userIds": [str(uid) for uid in user_ids],
            "cycleType": cycle_type,
            "limitType": limit_type,
        }
        if limit_type == "limited" and type(new_limit) is int and 1 <= new_limit <= 999_999_999:
            payload["newLimit"] = new_limit
        elif limit_type != "unlimited" or new_limit is not None:
            raise ValueError("目标限额无效")
        data, rid = await self._request("usage/members/quota/update", QuotaUpdate, payload=payload)
        return data.affected_count, rid

    async def query_page(
        self,
        user_ids: tuple[UUID, ...],
        page_num: int,
        page_size: int,
        *,
        window: TimeWindow | None,
        end_inclusive: bool,
        retry_limits: bool = True,
        before_request: Callable[[], object] | None = None,
    ) -> tuple[QueryPage, str | None]:
        if not user_ids or page_num < 1 or not 1 <= page_size <= 500:
            raise ValueError("成员或分页参数无效")
        payload: dict[str, object] = {
            "userIds": [str(user_id) for user_id in user_ids],
            "pageNum": page_num,
            "pageSize": page_size,
        }
        if window is None:
            if not retry_limits:
                # 调额执行器自行持久化等待时限，不能先在客户端休眠或重试。
                if before_request:
                    before_request()
                return await self._request("usage/members/limit-query", QueryPage, payload=payload)
            return await self._read(
                "usage/members/limit-query",
                QueryPage,
                payload=payload,
                before_request=before_request,
            )
        payload.update(
            window.parameters(end_inclusive=end_inclusive, zone=self.profile.daily_zone or UTC)
        )
        return await self._read(
            "usage/members/query",
            QueryPage,
            payload=payload,
            before_request=before_request,
        )

    async def detail_page(
        self,
        user_ids: tuple[UUID, ...],
        window: TimeWindow,
        page_size: int,
        page_token: str,
        *,
        clock: Callable[[], datetime],
    ) -> tuple[DetailPage, str | None]:
        if not user_ids or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("明细成员或页大小无效")
        zone = self.profile.detail_zone
        start = window.start.astimezone(zone)
        end = window.end_exclusive.astimezone(zone)
        if start.second or end.second:
            raise ValueError("明细区间须对齐整分钟")
        if (end - timedelta(seconds=1)).date() - start.date() >= timedelta(days=MAX_DETAIL_DAYS):
            raise ValueError("明细单段最多覆盖 31 个日期")

        def check_range() -> None:
            # 退避期间也可能刚好越过滚动起点。
            now = clock().astimezone(UTC)
            day_start = datetime.combine(
                start.astimezone(SHANGHAI).date(), time.min, SHANGHAI
            ).astimezone(UTC)
            if day_start < now - timedelta(days=90):
                raise CodeBuddyError("明细起点超出滚动 90 天")
            if end > now:
                raise CodeBuddyError("明细区间尚未结束")

        page, rid = await self._read(
            "usage/members/detail",
            DetailPage,
            payload={
                "version": 2,
                "userIds": [str(uid) for uid in user_ids],
                "timeRange": window.parameters(end_inclusive=True, zone=zone),
                "pageSize": page_size,
                "pageToken": page_token,
            },
            before_request=check_range,
        )
        if (
            page.page_size != page_size
            or page.total_count != len(page.items)
            or len(page.items) > page_size
        ):
            raise CodeBuddyError("明细分页计数不符", rid)
        if page.invalid_user_ids:
            raise CodeBuddyError("明细包含无效成员", rid)
        targets = set(user_ids)
        for event in page.items:
            if isinstance(event, MemberEvent):
                if event.user_id not in targets:
                    raise CodeBuddyError("明细包含批次外成员", rid)
                if not start <= event.usage_time.utc < end:
                    raise CodeBuddyError("明细时间超出请求区间", rid)
        if "next_page_token" not in page.model_fields_set:
            if not self.profile.e1_details or len(page.items) == page_size:
                raise CodeBuddyError("明细缺少游标", rid)
        elif page.next_page_token and not page.next_page_token.strip():
            raise CodeBuddyError("明细游标无效", rid)
        return page, rid
