"""在 P3 已复核身份和完整目录的短写事务内执行。"""

import unicodedata
from uuid import UUID

from sqlalchemy import func, select

from app.accounts.auth import Context, Denied
from app.accounts.lifecycle import timestamp
from app.departments import history
from app.departments.models import Assignment, Department, DepartmentEvent
from app.departments.schemas import (
    Archive,
    DepartmentInfo,
    DepartmentList,
    DepartmentMeta,
    DepartmentName,
    DepartmentQuery,
    Transfer,
)
from app.directory.models import Member


def roster(ctx: Context, query: DepartmentQuery) -> DepartmentList:
    enterprise = ctx.actor.enterprise_id
    scope = ctx.readable_department_id
    count_stmt = (
        select(Assignment.department_id, func.count())
        .join(Member)
        .where(
            Assignment.enterprise_id == enterprise, Assignment.valid_to.is_(None), Member.present
        )
    )
    stmt = select(Department).where(Department.enterprise_id == enterprise)
    if scope is not None:
        count_stmt = count_stmt.where(Assignment.department_id == scope)
        stmt = stmt.where(Department.id == scope)
    counts = {
        did: count for did, count in ctx.db.execute(count_stmt.group_by(Assignment.department_id))
    }
    if not query.includeArchived:
        stmt = stmt.where(Department.archived_at.is_(None))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    if query.sort == "name":
        stmt = stmt.order_by(Department.normalized_name)
    departments = ctx.db.scalars(
        stmt.order_by(Department.id).limit(query.pageSize).offset((query.page - 1) * query.pageSize)
    )
    return DepartmentList(
        data=[
            DepartmentInfo(
                id=d.id,
                name=d.name,
                memberCount=counts.get(d.id, 0),
                archived=d.archived_at is not None,
            )
            for d in departments
        ],
        meta=DepartmentMeta(
            total=total or 0,
            sampledAt=ctx.sampled_at,
            unassignedCount=counts.get(None, 0) if scope is None else None,
        ),
    )


def active(ctx: Context, department_id: int) -> Department:
    target = ctx.db.scalar(
        select(Department).where(
            Department.enterprise_id == ctx.actor.enterprise_id, Department.id == department_id
        )
    )
    if not target:
        raise Denied(404, "NOT_FOUND", "研发处不存在")
    if target.archived_at:
        raise Denied(409, "DEPARTMENT_ARCHIVED", "研发处已归档，请刷新后重新选择")
    return target


def save(
    ctx: Context, body: DepartmentName | Archive, request_id: UUID, department_id: int | None = None
) -> int:
    enterprise = ctx.actor.enterprise_id
    target = active(ctx, department_id) if department_id is not None else None
    previous_name = target.name if target else None
    if isinstance(body, Archive):
        assert target is not None
        occupied = ctx.db.scalar(
            select(Assignment.id)
            .join(Member)
            .where(
                Assignment.enterprise_id == enterprise,
                Assignment.department_id == target.id,
                Assignment.valid_to.is_(None),
                Member.present,
            )
            .limit(1)
        )
        if occupied:
            raise Denied(409, "DEPARTMENT_OCCUPIED", "仍有在册成员，请先调处或移出")
        target.archived_at = timestamp(ctx.now)
        target.version += 1
        kind = "archived"
    else:
        key = unicodedata.normalize("NFKC", body.name).strip().casefold()
        if not key or not body.name.isprintable():
            raise Denied(422, "INVALID_NAME", "请输入有效的研发处名称")
        existing = ctx.db.scalar(
            select(Department.id).where(
                Department.enterprise_id == enterprise, Department.normalized_name == key
            )
        )
        if existing is not None and existing != department_id:
            raise Denied(409, "DUPLICATE_DEPARTMENT", "研发处名称已被使用")
        if target:
            if target.name == body.name:
                return target.id
            target.name = body.name
            target.normalized_name = key
            target.version += 1
            kind = "renamed"
        else:
            target = Department(
                enterprise_id=enterprise, name=body.name, normalized_name=key, version=1
            )
            ctx.db.add(target)
            ctx.db.flush()
            kind = "created"
    ctx.db.add(
        DepartmentEvent(
            enterprise_id=enterprise,
            actor_id=ctx.actor.id,
            actor_role=ctx.actor.role,
            kind=kind,
            previous_id=department_id,
            previous_name=previous_name,
            department_id=target.id,
            department_name=target.name,
            recorded_at=timestamp(ctx.now),
            request_id=str(request_id),
        )
    )
    return target.id


def assign(ctx: Context, body: Transfer, request_id: UUID) -> int:
    target = active(ctx, body.departmentId) if body.departmentId is not None else None
    versions = {item.memberId: item.version for item in body.members}
    rows = ctx.db.execute(
        history.transfer_candidates(ctx.actor.enterprise_id).where(Member.id.in_(versions.keys()))
    ).all()
    if len(rows) != len(versions):
        raise Denied(404, "NOT_FOUND", "成员不存在，请刷新后核对名单")
    conflicts = [m.id for m, _, _, _ in rows if not m.present or m.version != versions[m.id]]
    if conflicts:
        raise Denied(
            409,
            "MEMBER_CHANGED",
            "成员信息或归属已变化，整批未保存，请刷新后核对",
            member_ids=sorted(conflicts),
        )
    changes: list[history.Change] = []
    for member, current, department, account in rows:
        if current.department_id == body.departmentId:
            continue
        changes.append(history.Change(current, department.name if department else None, account))
        member.version += 1
    if body.expectedDemotions is not None:
        actual = {change.previous.member_id for change in changes if change.loses_role}
        changed = actual.symmetric_difference(body.expectedDemotions)
        if changed:
            raise Denied(
                409,
                "MEMBER_CHANGED",
                "管理员身份已变化，整批未保存，请刷新后核对降权名单",
                member_ids=sorted(changed),
            )
    history.transfer(
        ctx.db,
        changes,
        target,
        now=ctx.now,
        actor=ctx.actor,
        run_id=ctx.run.id,
        request_id=str(request_id),
        reason=body.reason,
    )
    return len(changes)
