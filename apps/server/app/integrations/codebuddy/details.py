"""C3 V2 明细。页内计数包含应用行，成员事件逐行保留。"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationInfo, field_validator
from pydantic.alias_generators import to_camel

from .usage import SHANGHAI, ReadProfile, parse_timestamp, usage_amount

MAX_PAGE_SIZE = 1000
MAX_DETAIL_DAYS = 31


@dataclass(frozen=True)
class EventTime:
    raw: str
    utc: datetime


class AppEvent(BaseModel):
    principal_type: Literal["app"] = Field(alias="principalType")


class MemberEvent(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, frozen=True)

    principal_type: Literal["user"]
    user_id: UUID
    usage_time: EventTime
    credit_consumed: Decimal

    # 仅接收已核对的来源字段。model_fields_set 区分缺失和显式 null。
    user_name: str | None = None
    record_id: str | None = None
    request_id: str | None = None
    event_id: str | None = None
    event_type: str | None = None
    message_id: str | None = None
    trigger_id: str | None = None
    consumption_type: str | None = None
    package_id: str | None = None
    model_name: str | None = None
    client: str | None = None
    client_id: str | None = None
    app_name: str | None = None
    app_type: str | None = None
    instance_id: str | None = None
    oneid_user_id: str | None = None
    oneid_union_id: str | None = None
    oneid_alias_id: str | None = None
    oneid_username: str | None = None
    department_id: str | None = None
    department_info: dict[str, str | None] | None = None

    @field_validator("credit_consumed", mode="before")
    @classmethod
    def read_credit(cls, value: object) -> Decimal:
        amount = usage_amount(value)
        if amount is None:
            raise ValueError("明细用量无效")
        return amount

    @field_validator("usage_time", mode="before")
    @classmethod
    def read_time(cls, value: object, info: ValidationInfo) -> EventTime:
        profile = info.context
        if not isinstance(value, str):
            raise ValueError("明细时间无效")
        try:
            if (
                isinstance(profile, ReadProfile)
                and profile.e1_details
                and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", value, re.ASCII)
            ):
                instant = datetime.fromisoformat(value).replace(tzinfo=SHANGHAI)
                return EventTime(value, instant.astimezone(UTC))
            return EventTime(value, parse_timestamp(value))
        except OverflowError:
            raise ValueError("明细时间越界") from None


class DetailPage(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)

    page_size: StrictInt
    total_count: StrictInt = Field(ge=0)
    items: list[Annotated[MemberEvent | AppEvent, Field(discriminator="principal_type")]]
    invalid_user_ids: list[UUID] = Field(default_factory=list)
    next_page_token: str = Field(default="", repr=False)
