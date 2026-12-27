from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from app.accounts.schemas import Model

Identifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
LimitType = Literal["limited", "unlimited"]


Explanation = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$"),
]


class PreviewRequest(Model):
    memberIds: list[Identifier] | None = Field(default=None, min_length=1)
    departmentId: Identifier | None = None
    reason: Explanation

    @model_validator(mode="after")
    def selection(self) -> Self:
        if (self.memberIds is None) == (self.departmentId is None):
            raise ValueError("须按成员或研发处选人")
        if self.memberIds and len(self.memberIds) != len(set(self.memberIds)):
            raise ValueError("成员重复")
        return self


class LimitedPreview(PreviewRequest):
    limitType: Literal["limited"]
    newLimit: int = Field(strict=True, ge=1, le=999_999_999)


class UnlimitedPreview(PreviewRequest):
    limitType: Literal["unlimited"]


type NewPreview = LimitedPreview | UnlimitedPreview


class PreviewItem(Model):
    memberId: int
    userId: str
    name: str
    oldLimitType: Literal["limited", "unlimited", "unknown"]
    oldLimit: int | None
    limitType: LimitType
    newLimit: int | None
    difference: int | None
    totalUsed: str | None
    observedAt: str | None
    status: Literal["ready", "unchanged", "invalid", "unknown"]


class QuotaPreviewInfo(Model):
    id: int
    departmentId: int | None
    reason: str
    cycleId: int
    cycleType: str
    startAt: str
    endExclusive: str
    createdAt: str
    expiresAt: str
    limitType: LimitType
    newLimit: int | None
    items: list[PreviewItem]
    readyCount: int
    operationId: int | None
    canConfirm: bool
    writeEnabled: bool


class ConfirmQuota(Model):
    previewId: Identifier
    execute: bool = Field(
        default=False,
        strict=True,
        description="首次入队须明确传 true 同意向上游执行调额。原键重放可省略。",
    )


class QuotaReceipt(Model):
    operationId: int
    status: Literal[
        "queued",
        "expired",
        "running",
        "verifying",
        "needs_review",
        "succeeded",
        "partial",
        "failed",
    ]
    confirmedAt: str
    queueDeadline: str


class QuotaSearch(Model):
    page: int = Field(default=1, ge=1, le=1_000_000)
    pageSize: int = Field(default=20, ge=1, le=100)
    sort: Literal["newest", "oldest"] = "newest"
    operationId: int | None = Field(default=None, gt=0, le=2**63 - 1)
    memberId: int | None = Field(default=None, gt=0, le=2**63 - 1)
    requestId: str | None = Field(default=None, min_length=1, max_length=128)


class Resolution(Model):
    executionStopped: bool = Field(strict=True)
    evidence: Explanation
    risk: Explanation
    reason: Explanation

    @model_validator(mode="after")
    def stopped(self) -> Self:
        if not self.executionStopped:
            raise ValueError("须确认本地执行已结束")
        return self


class Observation(Model):
    memberId: int
    limitType: Literal["limited", "unlimited", "unknown"]
    limit: int | None
    observedAt: str
    operator: str | None
    operatorId: str | None
    operatedAt: str | None
    difference: Literal["target", "original", "other", "invalid", "missing", "unknown", "error"]


class Evidence(Model):
    batchId: int | None = None
    message: str | None = None
    upstreamIds: list[str] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)
    resolution: Resolution | None = None


class AuditEntry(Model):
    id: int
    actorId: int | None
    actorRole: str
    action: str
    previewId: int
    operationId: int | None
    requestId: str
    recordedAt: str
    cycleRequestId: str | None
    cycleObservedAt: str | None
    evidence: Evidence | None


class BatchInfo(Model):
    id: int
    memberIds: list[int]
    intentAt: str
    finishedAt: str | None
    upstreamId: str | None
    affectedCount: int | None
    error: str | None
    nextCheckAt: str | None
    attempts: int


class QuotaJob(QuotaReceipt):
    actorId: int
    actorName: str
    previewId: int
    reason: str
    startedAt: str | None
    limitType: LimitType
    newLimit: int | None


class QuotaResult(Model):
    memberId: int
    name: str
    userId: str
    oldLimitType: Literal["limited", "unlimited", "unknown"]
    oldLimit: int | None
    status: Literal[
        "unchanged",
        "invalid",
        "unknown",
        "queued",
        "not_sent",
        "conflict",
        "verifying",
        "verified",
        "needs_review",
        "resolved",
    ]
    note: str | None
    releasedAt: str | None


class QuotaDetail(QuotaJob):
    cycleType: str
    startAt: str
    endExclusive: str
    items: list[QuotaResult]
    batches: list[BatchInfo]
    audit: list[AuditEntry]


class CurrentQuota(Model):
    memberId: int
    name: str
    userId: str
    departmentName: str | None
    limitKind: Literal["limited", "unlimited", "unknown", "departed"]
    currentLimit: int | None
    observedAt: str | None
