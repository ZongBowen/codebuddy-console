"""只读明细采集。仅在所有分段、批次和游标页成功后交付事件。"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from itertools import batched
from uuid import UUID

from app.integrations.codebuddy.client import CodeBuddyClient, CodeBuddyError
from app.integrations.codebuddy.details import MAX_DETAIL_DAYS, MAX_PAGE_SIZE, MemberEvent
from app.integrations.codebuddy.usage import TimeWindow
from app.usage.reader import exact_sum

DEFAULT_BATCH_SIZE = 200
MAX_PAGES_PER_BATCH = 300


@dataclass
class DetailResult:
    targets: tuple[UUID, ...] = field(repr=False)
    window: TimeWindow
    events: list[MemberEvent] = field(default_factory=list, repr=False)
    page_counts: list[int] = field(default_factory=list)

    def totals(self) -> dict[UUID, Decimal]:
        # 仅返回有成员事件的读数。无事件的零值需要同人同日的独立证据。
        amounts: dict[UUID, list[Decimal]] = defaultdict(list)
        for event in self.events:
            amounts[event.user_id].append(event.credit_consumed)
        return {uid: exact_sum(values) for uid, values in amounts.items()}


async def read_details(
    client: CodeBuddyClient,
    user_ids: Iterable[UUID],
    window: TimeWindow,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    page_size: int = MAX_PAGE_SIZE,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DetailResult:
    if batch_size < 1 or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError("明细批量或页大小无效")
    result = DetailResult(tuple(dict.fromkeys(user_ids)), window)
    if not result.targets:
        return result
    zone = client.profile.detail_zone
    start = window.start.astimezone(zone)
    end = window.end_exclusive.astimezone(zone)
    if start.second or end.second:
        raise ValueError("明细区间须对齐整分钟")
    if end > clock():
        raise CodeBuddyError("明细区间尚未结束")

    while start < end:
        # 首日即使只有一分钟也算一个日期。第 32 日零点归下一段。
        boundary = datetime.combine(start.date() + timedelta(days=MAX_DETAIL_DAYS), time.min, zone)
        segment = TimeWindow(start, min(boundary, end))
        for batch in batched(result.targets, batch_size, strict=False):
            seen: set[str] = set()
            token = ""
            while True:
                page, rid = await client.detail_page(batch, segment, page_size, token, clock=clock)
                result.page_counts.append(len(page.items))
                result.events.extend(row for row in page.items if isinstance(row, MemberEvent))
                token = page.next_page_token
                if not token:
                    break
                if token in seen:
                    raise CodeBuddyError("明细游标循环", rid)
                seen.add(token)
                # 每个未结束的页对应一个不同的游标，空页也计入上限。
                if len(seen) >= MAX_PAGES_PER_BATCH:
                    raise CodeBuddyError(
                        f"明细达到每批 {MAX_PAGES_PER_BATCH} 页上限仍有下一页", rid
                    )
        start = segment.end_exclusive
    return result
