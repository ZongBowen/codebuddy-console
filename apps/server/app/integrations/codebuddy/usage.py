import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    TypeAdapter,
    ValidationInfo,
    field_validator,
)
from pydantic.alias_generators import to_camel

_SECOND = timedelta(seconds=1)
_TIMESTAMP = TypeAdapter(AwareDatetime)
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class ReadProfile:
    """仅对联调确认过的企业启用相应差异。"""

    daily_zone: tzinfo | None = None
    batch_per_page: bool = False
    legacy_unlimited: bool = False
    e1_details: bool = False
    name: str | None = None

    @property
    def version(self) -> str:
        if self.name:
            return self.name
        if self == ReadProfile():
            return "default"
        # 直接注入的非默认规则也要与默认配置及其他组合隔离。
        return (
            f"custom:daily_zone={self.daily_zone},batch_per_page={self.batch_per_page},"
            f"legacy_unlimited={self.legacy_unlimited},e1_details={self.e1_details}"
        )

    @property
    def detail_zone(self) -> tzinfo:
        return SHANGHAI if self.e1_details else UTC


@dataclass(frozen=True)
class TimeWindow:
    start: datetime
    end_exclusive: datetime

    def __post_init__(self) -> None:
        for value in (self.start, self.end_exclusive):
            if value.utcoffset() is None or value.microsecond:
                raise ValueError("查询边界须为带时区的整秒")
        if self.start.astimezone(UTC) >= self.end_exclusive.astimezone(UTC):
            raise ValueError("查询起点须早于实际终点")

    def parameters(self, *, end_inclusive: bool, zone: tzinfo = UTC) -> dict[str, str]:
        end = self.end_exclusive.astimezone(UTC)
        if end_inclusive:
            end -= _SECOND
        return {
            "startTime": self.start.astimezone(zone).isoformat(),
            "endTime": end.astimezone(zone).isoformat(),
        }


def parse_timestamp(value: str) -> datetime:
    if not re.fullmatch(
        r"\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:[Zz]|[+-]\d\d:\d\d)", value, re.ASCII
    ):
        raise ValueError("带时区的整秒时间格式异常")
    return _TIMESTAMP.validate_python(value).astimezone(UTC)


class CycleData(BaseModel):
    """保留上游原始字段，避免从档位推算边界。"""

    model_config = ConfigDict(alias_generator=to_camel, frozen=True)

    cycle_type: str = Field(pattern=r"\S")
    cycle_mode: Literal["default", "natural_month"]
    cycle_start: str
    cycle_end: str
    next_cycle_start: str

    def window(self) -> TimeWindow | None:
        if self.cycle_start == self.cycle_end == self.next_cycle_start == "":
            return None
        start = parse_timestamp(self.cycle_start)
        end = parse_timestamp(self.cycle_end)
        next_start = parse_timestamp(self.next_cycle_start)
        if next_start - end != _SECOND:
            raise ValueError("周期末秒与下周期起点不相邻")
        return TimeWindow(start, next_start)


@dataclass(frozen=True)
class MemberLimit:
    kind: Literal["limited", "unlimited", "unknown"]
    value: int | None = None
    # C4 联调区分原始 -1 和显式 null，业务比对仍只看适配后的类型与值。
    legacy_minus_one: bool = field(default=False, compare=False)


def usage_amount(value: object) -> Decimal | None:
    """仅接受从 JSON 数值直接解析出的非负消耗。"""
    if type(value) is int:
        value = Decimal(value)
    if isinstance(value, Decimal) and value.is_finite():
        if value.is_zero():
            return Decimal(0)
        # 上游声明为 double。拒绝超出其十进制指数范围的值，避免合计溢出或下溢。
        if value > 0 and -324 <= value.adjusted() <= 308:
            return value
    return None


class MemberReading(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, frozen=True)

    user_id: UUID
    has_name: bool = Field(default=False, validation_alias="userName", exclude=True)
    total_used: Decimal | None = None
    cycle_limit: MemberLimit = MemberLimit("unknown")
    auth_status: str | None = None
    operator_id: str | None = None
    operator: str | None = None
    operated_at: str | None = None

    @field_validator("has_name", mode="before")
    @classmethod
    def name_present(cls, value: object) -> bool:
        # 仅统计空姓名，限额与汇总读数不保留上游姓名。
        return isinstance(value, str) and bool(value.strip())

    @field_validator("cycle_limit", mode="before")
    @classmethod
    def read_limit(cls, value: object, info: ValidationInfo) -> MemberLimit:
        # 缺字段走 unknown 默认值。旧版整数 -1 仅按已验证的配置兼容。
        if value is None:
            return MemberLimit("unlimited")
        if type(value) is int:
            if 1 <= value <= 999_999_999:
                return MemberLimit("limited", value)
            profile = info.context
            if value == -1:
                legacy = isinstance(profile, ReadProfile) and profile.legacy_unlimited
                return MemberLimit("unlimited" if legacy else "unknown", legacy_minus_one=True)
        return MemberLimit("unknown")

    @field_validator("total_used", mode="before")
    @classmethod
    def read_usage(cls, value: object) -> Decimal | None:
        return usage_amount(value)


class QueryPage(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)

    page_num: StrictInt
    page_size: StrictInt
    total_count: StrictInt = Field(ge=0)
    items: list[MemberReading]
    invalid_user_ids: list[UUID] = Field(default_factory=list)
