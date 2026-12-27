from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from app.accounts.schemas import Model

Identifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
LimitType = Literal["limited", "unlimited"]


class PreviewRequest(Model):
    memberIds: list[Identifier] | None = Field(default=None, min_length=1)
    departmentId: Identifier | None = None
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$"
        ),
    ]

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


class ConfirmQuota(Model):
    previewId: Identifier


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
