from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from decimal import Decimal, localcontext
from itertools import batched
from typing import Literal
from uuid import UUID

from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError, InvalidQueryPage
from app.integrations.codebuddy.usage import CycleData, MemberReading, QueryPage, TimeWindow


def _now() -> datetime:
    return datetime.now(UTC)


def exact_sum(values: Collection[Decimal]) -> Decimal:
    """默认 28 位精度可能舍掉小额用量。覆盖所有有效数位并为加法进位留位。"""
    if not values:
        return Decimal(0)
    highest = max(v.adjusted() for v in values)
    lowest = min(v.adjusted() - len(v.as_tuple().digits) + 1 for v in values)
    with localcontext() as context:
        context.prec = max(context.prec, highest - lowest + 1 + len(str(len(values))))
        return sum(values, Decimal(0))


@dataclass(frozen=True)
class CycleObservation:
    data: CycleData
    window: TimeWindow | None
    observed_at: datetime
    request_id: str | None


@dataclass(frozen=True)
class BatchRead:
    user_ids: tuple[UUID, ...]
    started_at: datetime
    finished_at: datetime
    request_ids: tuple[str | None, ...]
    error: str | None = None
    stop_batches: bool = False
    retry_delay: float | None = None

    @property
    def failed_page(self) -> int | None:
        return len(self.request_ids) if self.error else None


@dataclass
class MemberReport:
    targets: tuple[UUID, ...]
    items: dict[UUID, MemberReading] = field(default_factory=dict)
    invalid_ids: set[UUID] = field(default_factory=set)
    batches: list[BatchRead] = field(default_factory=list)
    # 调额不能忽略异常页中的无效声明。invalid_ids 仍只统计通过对账的无效名单。
    reported_invalid_ids: set[UUID] = field(default_factory=set)

    @property
    def missing_ids(self) -> set[UUID]:
        return set(self.targets) - self.items.keys() - self.invalid_ids

    @property
    def pages_complete(self) -> bool:
        return all(batch.error is None for batch in self.batches)


@dataclass(frozen=True)
class UsageResult:
    window: TimeWindow
    report: MemberReport

    @property
    def verified(self) -> dict[UUID, Decimal]:
        return {
            uid: item.total_used
            for uid, item in self.report.items.items()
            if item.total_used is not None
        }

    @property
    def status(self) -> Literal["complete", "partial", "failed"]:
        count = len(self.verified)
        if count == len(self.report.targets) and self.report.pages_complete:
            return "complete"
        return "partial" if count else "failed"

    @property
    def obtained(self) -> Decimal | None:
        values = self.verified.values()
        return None if not values and self.report.targets else exact_sum(values)

    @property
    def average(self) -> Decimal | None:
        count = len(self.report.targets)
        total = self.obtained
        if total is None or not count or self.status != "complete":
            return None
        # 保留合计的全部有效位。有限小数除法新增的小数位不超过除数的二进制位数。
        with localcontext() as context:
            context.prec = max(context.prec, len(total.as_tuple().digits) + count.bit_length())
            return total / count


class UsageReader:
    def __init__(
        self,
        client: CodeBuddyClient,
        *,
        end_inclusive: bool,
        batch_size: int = 500,
        page_size: int = 500,
        retry_limits: bool = True,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        if batch_size < 1 or not 1 <= page_size <= 500:
            raise ValueError("无效的批量或分页大小")
        if client.profile.daily_zone is not None and not end_inclusive:
            raise ValueError("按自然日汇总的接口须发送包含末秒的终点")
        self._client = client
        self._clock = clock
        # 部分企业先按页截取输入 UUID，再统计本页有效数，无法按 totalCount 取回余项。
        self._batch_size = (
            min(batch_size, page_size) if client.profile.batch_per_page else batch_size
        )
        self._page_size = page_size
        self._retry_limits = retry_limits
        self._end_inclusive = end_inclusive

    async def cycle(self) -> CycleObservation:
        data, request_id = await self._client.quota_cycle()
        try:
            window = data.window()
        except ValueError, OverflowError:
            raise CodeBuddyError("周期边界异常", request_id) from None
        return CycleObservation(data, window, self._clock(), request_id)

    async def usage(
        self,
        user_ids: Iterable[UUID],
        window: TimeWindow,
        *,
        before_request: Callable[[], object] | None = None,
    ) -> UsageResult:
        # 翻页、退避和跨批等待都不能移动查询截点。
        cutoff = self._clock().replace(microsecond=0)
        actual = TimeWindow(window.start, min(window.end_exclusive, cutoff))
        zone = self._client.profile.daily_zone
        if zone is not None:
            starts_day = actual.start.astimezone(zone).time() == time.min
            ends_day = actual.end_exclusive.astimezone(zone).time() == time.min
            if not starts_day or (not ends_day and actual.end_exclusive != cutoff):
                raise ValueError("上游仅支持整日或从零点累计到当前，无法查询历史日内区间")
        return UsageResult(
            actual, await self._read(user_ids, actual, before_request=before_request)
        )

    async def limits(self, user_ids: Iterable[UUID]) -> MemberReport:
        return await self._read(user_ids, None)

    async def _read(
        self,
        user_ids: Iterable[UUID],
        window: TimeWindow | None,
        *,
        before_request: Callable[[], object] | None = None,
    ) -> MemberReport:
        report = MemberReport(tuple(dict.fromkeys(user_ids)))
        for batch in batched(report.targets, self._batch_size, strict=False):
            result = await self._read_batch(report, batch, window, before_request=before_request)
            report.batches.append(result)
            if result.stop_batches:
                break
        return report

    async def _read_batch(
        self,
        report: MemberReport,
        batch: tuple[UUID, ...],
        window: TimeWindow | None,
        *,
        before_request: Callable[[], object] | None = None,
    ) -> BatchRead:
        started = self._clock()
        targets = set(batch)
        requests: list[str | None] = []
        total = None
        while True:
            number = len(requests) + 1
            try:
                page, request_id = await self._client.query_page(
                    batch,
                    number,
                    self._page_size,
                    window=window,
                    end_inclusive=self._end_inclusive,
                    retry_limits=self._retry_limits,
                    before_request=before_request,
                )
                self._merge(report, targets, page, number, total, request_id)
            except CodeBuddyError as exc:
                if isinstance(exc, InvalidQueryPage):
                    for position in exc.invalid_positions:
                        uid = batch[position]
                        report.reported_invalid_ids.add(uid)
                        report.items.pop(uid, None)
                requests.append(exc.request_id)
                return BatchRead(
                    batch,
                    started,
                    self._clock(),
                    tuple(requests),
                    str(exc),
                    exc.stop_batches,
                    exc.retry_delay,
                )
            requests.append(request_id)
            total = page.total_count
            if number * self._page_size >= total:
                return BatchRead(batch, started, self._clock(), tuple(requests))

    def _merge(
        self,
        report: MemberReport,
        targets: set[UUID],
        page: QueryPage,
        number: int,
        total: int | None,
        request_id: str | None,
    ) -> None:
        rows = {item.user_id: item for item in page.items}
        invalid = set(page.invalid_user_ids)
        report.reported_invalid_ids.update(targets & invalid)

        # 先撤回本批次前页的冲突值，分页参数或总数异常时也不能保留它们。
        prior = targets & report.items.keys()
        invalid.update(targets & report.invalid_ids)
        conflicts = (prior & rows.keys()) | ((prior | rows.keys()) & invalid)
        for uid in conflicts & targets:
            report.items.pop(uid, None)
            report.invalid_ids.discard(uid)
        if page.page_num != number or page.page_size != self._page_size:
            raise CodeBuddyError("响应分页参数不匹配", request_id)
        if conflicts or len(rows) != len(page.items):
            raise CodeBuddyError("成员 UUID 重复或有效性冲突", request_id)
        if total is not None and total != page.total_count:
            raise CodeBuddyError("分页总数变化", request_id)
        if not targets.issuperset(rows) or not targets.issuperset(invalid):
            raise CodeBuddyError("响应包含批次外 UUID", request_id)
        # 无效名单可能每页重复，不能用它抵扣有效用户的分页总数。
        if page.total_count + len(invalid) > len(targets):
            raise CodeBuddyError("有效人数与无效名单不符", request_id)
        expected = min(self._page_size, page.total_count - (number - 1) * self._page_size)
        if len(rows) > expected:
            raise CodeBuddyError("本页人数超过预期", request_id)
        report.items.update(rows)
        report.invalid_ids.update(invalid)
        if len(rows) < expected:
            raise CodeBuddyError("本页人数不足", request_id)
