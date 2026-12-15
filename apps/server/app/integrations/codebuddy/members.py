import re
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
)
from pydantic.alias_generators import to_camel

PAGE_SIZE = 200


class MemberData(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)

    user_id: UUID
    user_name: str
    email: str | None = None
    joined_at: AwareDatetime | None = None
    enabled: StrictBool

    @field_validator("joined_at", mode="before")
    @classmethod
    def validate_joined_at(cls, value: object) -> str | None:
        if value is None:
            return None
        # 先限定 RFC 3339 文本，再由 AwareDatetime 校验日期和偏移量，避免推断时间戳。
        if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
            value,
            re.ASCII,
        ):
            raise ValueError("joinedAt 必须是带时区的日期时间")
        return value


class MemberPage(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)

    page_num: StrictInt
    page_size: StrictInt
    total_count: StrictInt = Field(ge=0, le=2**63 - 1)
    items: list[MemberData]
