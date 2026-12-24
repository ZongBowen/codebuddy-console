"""以创建时刻冻结整分钟半开区间。只有向上游发送明细请求时才减去末秒。"""

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.accounts.auth import Denied
from app.integrations.codebuddy.usage import SHANGHAI, TimeWindow

# 先检查原文。datetime 会截掉微秒之后的非零尾数。
_MINUTE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}(?::00(?:\.0+)?)?"
    r"(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def custom_window(start: str, end: str) -> TimeWindow:
    try:
        if not _MINUTE.fullmatch(start) or not _MINUTE.fullmatch(end):
            raise ValueError
        first = datetime.fromisoformat(start.replace("z", "Z")).astimezone(UTC)
        last = datetime.fromisoformat(end.replace("z", "Z")).astimezone(UTC)
        if first.astimezone(SHANGHAI).second or last.astimezone(SHANGHAI).second:
            raise ValueError
    except ValueError, OverflowError:
        raise Denied(422, "INVALID_MINUTE", "请按整分钟选择带时区的起止时间") from None
    if first >= last:
        raise Denied(422, "INVALID_WINDOW", "起点须早于排他终点")
    return TimeWindow(first, last)


def actual_window(requested: TimeWindow, created_at: datetime, zone: ZoneInfo) -> TimeWindow:
    upper = created_at.astimezone(zone).replace(second=0, microsecond=0)
    cutoff = min(requested.end_exclusive.astimezone(UTC), upper.astimezone(UTC))
    if cutoff <= requested.start.astimezone(UTC):
        raise Denied(422, "NO_COMPLETE_MINUTE", "所选时段尚无完整分钟")
    return TimeWindow(requested.start, cutoff)
