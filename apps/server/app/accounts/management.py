from uuid import UUID

from sqlalchemy import func, select

from app.accounts.auth import Context, Denied
from app.accounts.emails import normalize_email
from app.accounts.lifecycle import modify
from app.accounts.models import Account
from app.accounts.schemas import (
    AccountFields,
    AccountInfo,
    AccountQuery,
    ChangeRole,
    ChangeState,
    Email,
    GrantAdmin,
    ListMeta,
    ListReply,
    MemberInfo,
    MemberQuery,
    NewAccount,
    Profile,
)
from app.accounts.service import Actor, create_account
from app.departments.history import current_members
from app.departments.models import Assignment
from app.directory.models import Member
from app.directory.sync import DirectorySync


def account_fields(account: Account, member: Member) -> AccountFields:
    return AccountFields.model_validate(
        dict(
            id=account.id,
            version=account.session_version,
            memberId=member.id,
            userId=member.user_id,
            name=member.user_name,
            email=account.login_email,
            status=account.status,
            eligible=member.enabled and member.present,
        )
    )


def profile(ctx: Context) -> Profile:
    actor = ctx.actor
    member = ctx.db.get_one(Member, actor.member_id)
    enterprise = actor.role == "super_admin"
    department = ctx.department
    capabilities = ["P1"]
    if enterprise or department:
        capabilities.extend(["P2", "P3"])
    if enterprise:
        capabilities.extend(["P4", "P5", "P6", "P7"])
    return Profile(
        **account_fields(actor, member).model_dump(),
        role="super_admin" if enterprise else "admin",
        enterpriseId=actor.enterprise_id,
        capabilities=capabilities,
        scope="enterprise" if enterprise else "department" if department else "none",
        departmentId=department.id if department else None,
        departmentName=department.name if department else None,
        canManageDepartments=enterprise,
        sampledAt=ctx.sampled_at,
    )


def members(ctx: Context, query: MemberQuery) -> ListReply[MemberInfo]:
    scope = ctx.readable_department_id
    stmt = (
        current_members(ctx.actor.enterprise_id)
        .add_columns(Account.id, Account.role)
        .outerjoin_from(Member, Account)
    )
    if scope is not None:
        if query.unassigned or query.departmentId not in (None, scope):
            raise Denied(404, "NOT_FOUND", "研发处不存在")
        stmt = stmt.where(Assignment.department_id == scope, Member.present)
    if query.presentOnly:
        stmt = stmt.where(Member.present)
    if query.unassigned and query.departmentId is not None:
        raise Denied(422, "INVALID_INPUT", "研发处与待分配不能同时筛选")
    if query.unassigned:
        stmt = stmt.where(Assignment.department_id.is_(None))
    if query.departmentId is not None:
        stmt = stmt.where(Assignment.department_id == query.departmentId)
    if term := query.q.strip():
        stmt = stmt.where(
            Member.user_name.contains(term, autoescape=True)
            | Member.user_id.contains(term.lower(), autoescape=True)
        )
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    if query.sort == "name":
        stmt = stmt.order_by(Member.user_name)
    rows = ctx.db.execute(
        stmt.order_by(Member.id).limit(query.pageSize).offset((query.page - 1) * query.pageSize)
    )
    return ListReply(
        data=[
            MemberInfo(
                id=m.id,
                name=m.user_name,
                userId=m.user_id,
                enabled=m.enabled,
                present=m.present,
                hasAccount=aid is not None,
                isDepartmentAdmin=role == "admin" if scope is None else None,
                version=m.version,
                departmentId=assignment.department_id,
                departmentName=department.name if department else None,
            )
            for m, assignment, department, aid, role in rows
        ],
        meta=ListMeta(total=total or 0, sampledAt=ctx.sampled_at),
    )


def accounts(ctx: Context, query: AccountQuery) -> ListReply[AccountInfo]:
    stmt = current_members(ctx.actor.enterprise_id).add_columns(Account).join_from(Member, Account)
    if term := query.email.strip():
        stmt = stmt.where(
            Account.normalized_email.contains(
                normalize_email(term) or term.casefold(), autoescape=True
            )
        )
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    if query.sort == "name":
        stmt = stmt.order_by(Member.user_name)
    rows = ctx.db.execute(
        stmt.order_by(Account.id).limit(query.pageSize).offset((query.page - 1) * query.pageSize)
    )
    return ListReply(
        data=[
            AccountInfo(
                **account_fields(account, member).model_dump(),
                role=account.role,
                memberVersion=member.version,
                departmentId=assignment.department_id,
                departmentName=department.name if department else None,
            )
            for member, assignment, department, account in rows
        ],
        meta=ListMeta(total=total or 0, sampledAt=ctx.sampled_at),
    )


def open_member(ctx: Context, directory: DirectorySync, body: NewAccount) -> int:
    member = ctx.db.scalar(
        select(Member).where(
            Member.enterprise_id == ctx.actor.enterprise_id, Member.id == body.memberId
        )
    )
    if not member:
        raise Denied(404, "NOT_FOUND", "成员不存在")
    return create_account(
        ctx.db,
        directory,
        UUID(member.user_id),
        body.role,
        actor=Actor(ctx.actor.id, ctx.actor.session_version),
        email=body.email,
    )


def target(ctx: Context, account_id: int) -> Account:
    account = ctx.db.scalar(
        select(Account)
        .join(Member)
        .where(
            Account.enterprise_id == ctx.actor.enterprise_id,
            Account.id == account_id,
            Member.present,
            Member.enabled,
        )
    )
    if not account:
        raise Denied(404, "NOT_FOUND", "账户不存在或成员已失去资格")
    return account


def change(
    ctx: Context, account_id: int, body: Email | ChangeRole | ChangeState | GrantAdmin
) -> None:
    account = target(ctx, account_id)
    if isinstance(body, GrantAdmin):
        member = ctx.db.get_one(Member, account.member_id)
        if body.version != account.session_version or body.memberVersion != member.version:
            raise Denied(409, "ACCOUNT_CHANGED", "账户或成员归属已变化，请关闭弹窗并重新核验")
    if isinstance(body, Email):
        action, value = "email", body.email
    elif isinstance(body, ChangeRole):
        action, value = "role", body.role
    else:
        action, value = body.action, ""
    modify(ctx.db, account, ctx.actor, ctx.run.id, ctx.now, action=action, value=value)
