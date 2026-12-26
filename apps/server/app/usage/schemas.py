from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictBool

from app.accounts.schemas import Model

Identifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
QueryStatus = Literal["scope_only", "queued", "running", "complete", "failed"]


class UsageMeta(Model):
    sampledAt: str


class UsageReply[T](Model):
    data: T
    meta: UsageMeta
    requestId: UUID = Field(default_factory=uuid4)


class CycleOption(Model):
    id: int
    startAt: str
    endExclusive: str
    mode: str
    cycleType: str
    observedAt: str


class CycleOptions(Model):
    currentId: int | None
    status: Literal["available", "no_subscription", "invalid", "unavailable"]
    cycles: list[CycleOption]


class Selection(Model):
    departmentId: Identifier | None = None
    unassigned: StrictBool = False
    memberIds: list[Identifier] = Field(default_factory=list)


class CycleQuery(Selection):
    cycleId: Identifier


class CustomQuery(Selection):
    startAt: str
    endExclusive: str


class Target(Model):
    memberId: int
    userId: str
    name: str
    departmentId: int | None
    departmentName: str | None
    unknownJoinedAt: bool
    present: bool


class MemberUsage(Model):
    memberId: int
    userId: str
    name: str
    departmentId: int | None
    departmentName: str | None
    totalUsed: str


class UsageReport(Model):
    memberCount: int
    totalUsed: str
    members: list[MemberUsage]


class QueryScope(Model):
    id: int
    cycleId: int | None
    startAt: str
    endExclusive: str
    actualEndExclusive: str
    createdAt: str
    timeZone: str
    confirmationTime: str | None
    total: int
    targets: list[Target]
    status: QueryStatus
    failureReason: str | None = None
    collectedStart: str | None = None
    collectedEnd: str | None = None
    report: UsageReport | None = None


class RankingQuery(Model):
    departmentId: int | None = Field(default=None, gt=0, le=2**63 - 1)
    unassigned: bool = False
    page: int = Field(default=1, ge=1, le=1_000_000)
    pageSize: int = Field(default=20, ge=1, le=100)


class UsageSummary(Model):
    totalUsed: str
    memberCount: int
    activeCount: int
    averageUsed: str | None


class DepartmentUsage(UsageSummary):
    departmentId: int | None
    departmentName: str | None


class RankedMember(MemberUsage):
    present: bool
    unknownJoinedAt: bool


class UsageRanking(Model):
    summary: UsageSummary
    members: list[RankedMember]


class MemberDetail(Model):
    member: MemberUsage
    limitKind: Literal["limited", "unlimited", "unknown", "departed"]
    currentLimit: int | None = None
    observedAt: str | None = None
    utilizationPercent: str | None = None
    remaining: str | None = None
