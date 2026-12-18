from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from app.accounts.schemas import Identity, ListMeta, Model, Paging

PositiveId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class DepartmentName(Model):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Archive(Model):
    action: Literal["archive"]


class DepartmentInfo(Identity):
    name: str
    memberCount: int
    archived: bool


class DepartmentQuery(Paging):
    includeArchived: bool = False


class DepartmentMeta(ListMeta):
    unassignedCount: int | None = None


class DepartmentList(Model):
    data: list[DepartmentInfo]
    meta: DepartmentMeta
    requestId: UUID = Field(default_factory=uuid4)


class MemberVersion(Model):
    memberId: PositiveId
    version: PositiveId


class Transfer(Model):
    members: list[MemberVersion] = Field(min_length=1)
    departmentId: PositiveId | None
    expectedDemotions: list[PositiveId] | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]

    @model_validator(mode="after")
    def distinct_members(self) -> Self:
        ids = {item.memberId for item in self.members}
        if len(ids) != len(self.members):
            raise ValueError("成员重复")
        if self.expectedDemotions is not None and not ids.issuperset(self.expectedDemotions):
            raise ValueError("降权名单超出选择范围")
        return self


class Changes(Model):
    changedCount: int
