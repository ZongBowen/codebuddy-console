from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.accounts.lifecycle import Purpose

Role = Literal["admin", "super_admin"]
Password = Annotated[str, Field(min_length=12, max_length=256)]
Token = Annotated[str, Field(min_length=1, max_length=128)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reply[T](Model):
    data: T
    meta: dict[str, int] = Field(default_factory=dict)
    requestId: UUID = Field(default_factory=uuid4)


class ListMeta(Model):
    total: int
    sampledAt: str


class ListReply[T](Model):
    data: list[T]
    meta: ListMeta
    requestId: UUID = Field(default_factory=uuid4)


class Problem(Model):
    code: str
    message: str
    retryable: bool
    memberIds: list[int] | None = None


class Failure(Model):
    error: Problem
    requestId: UUID = Field(default_factory=uuid4)


class Email(Model):
    email: str = Field(max_length=320)


class Login(Email):
    password: str = Field(max_length=256)


class Preview(Model):
    purpose: Purpose
    token: Token


class SetPassword(Model):
    token: Token
    password: Password


class ChangePassword(Model):
    currentPassword: str = Field(max_length=256)
    password: Password


class SessionInfo(Model):
    csrfToken: str


class Notice(Model):
    message: str


class Delivery(Model):
    link: str


class Identity(Model):
    id: int


class DeliveryCheck(Email):
    version: int = Field(strict=True, gt=0, le=2**63 - 1)


class NewAccount(Email):
    memberId: int = Field(strict=True, gt=0, le=2**63 - 1)
    role: Role


class ChangeRole(Model):
    role: Role


class ChangeState(Model):
    action: Literal["disable", "restore"]


class GrantAdmin(Model):
    action: Literal["grant_admin"]
    version: int = Field(strict=True, gt=0, le=2**63 - 1)
    memberVersion: int = Field(strict=True, gt=0, le=2**63 - 1)


class MemberInfo(Identity):
    name: str
    userId: str
    enabled: bool
    present: bool
    hasAccount: bool
    isDepartmentAdmin: bool | None
    version: int
    departmentId: int | None
    departmentName: str | None


class AccountFields(Identity):
    version: int
    memberId: int
    name: str
    userId: str
    email: str
    status: Literal["active", "pending_activation", "disabled"]
    eligible: bool


class AccountInfo(AccountFields):
    role: Role | None
    memberVersion: int
    departmentId: int | None
    departmentName: str | None


class Profile(AccountFields):
    role: Role
    enterpriseId: str
    capabilities: list[str]
    scope: Literal["enterprise", "department", "none"]
    departmentId: int | None
    departmentName: str | None
    canManageDepartments: bool
    sampledAt: str


class Paging(Model):
    page: int = Field(default=1, ge=1, le=1_000_000)
    pageSize: int = Field(default=20, ge=1, le=100)
    sort: Literal["id", "name"] = "id"


class MemberQuery(Paging):
    presentOnly: bool = False
    departmentId: int | None = Field(default=None, gt=0, le=2**63 - 1)
    unassigned: bool = False
    q: str = Field(default="", max_length=128)


class AccountQuery(Paging):
    email: str = Field(default="", max_length=320)
