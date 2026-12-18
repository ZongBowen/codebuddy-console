"""目录发布、人工调处与查询共享同一份开放归属。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.lifecycle import revoke_admin, timestamp
from app.accounts.models import Account
from app.departments.models import Assignment, Department, DepartmentEvent
from app.directory.models import Member


def current_members(enterprise: str):
    return (
        select(Member, Assignment, Department)
        .join_from(Member, Assignment)
        .outerjoin_from(Assignment, Department)
        .where(Member.enterprise_id == enterprise, Assignment.valid_to.is_(None))
    )


def transfer_candidates(enterprise: str):
    return current_members(enterprise).add_columns(Account).outerjoin_from(Member, Account)


@dataclass(frozen=True)
class Change:
    previous: Assignment
    old_name: str | None
    account: Account | None

    @property
    def loses_role(self) -> bool:
        return (
            self.previous.department_id is not None
            and self.account is not None
            and self.account.role == "admin"
        )


@dataclass(frozen=True)
class Affiliation:
    member_id: int
    version: int
    department_id: int | None
    department_name: str | None
    department_version: int | None


def snapshot(db: Session, enterprise: str, ids: Sequence[int]) -> tuple[Affiliation, ...]:
    """在创建查询的事务内一次取值。重命名后新查询使用当前名称。"""
    stmt = current_members(enterprise).where(Member.id.in_(ids)).order_by(Member.id)
    return tuple(
        Affiliation(
            m.id, m.version, a.department_id, d.name if d else None, d.version if d else None
        )
        for m, a, d in db.execute(stmt)
    )


def initialize(db: Session, members: list[Member], now: datetime) -> None:
    if not members:
        return
    db.flush()
    db.add_all(
        Assignment(enterprise_id=m.enterprise_id, member_id=m.id, valid_from=timestamp(now))
        for m in members
    )


def transfer(
    db: Session,
    changes: Sequence[Change],
    target: Department | None,
    *,
    now: datetime,
    actor: Account | None,
    run_id: int,
    request_id: str,
    reason: str,
) -> None:
    if not changes:
        return
    # 同一微秒内连续调处时仍要保证每段非空，整批共用一个切换点。
    latest = max(change.previous.valid_from for change in changes)
    instant = max(now, datetime.fromisoformat(latest) + timedelta(microseconds=1))
    effective = timestamp(instant)
    for change in changes:
        change.previous.valid_to = effective
    db.flush()

    for change in changes:
        item = change.previous
        if change.loses_role:
            assert change.account is not None
            revoke_admin(
                db, change.account, actor.id if actor else None, run_id, instant, request_id
            )
        assignment = Assignment(
            enterprise_id=item.enterprise_id,
            member_id=item.member_id,
            department_id=target.id if target else None,
            department_name=target.name if target else None,
            actor_id=actor.id if actor else None,
            valid_from=effective,
        )
        db.add(assignment)
        db.add(
            DepartmentEvent(
                enterprise_id=item.enterprise_id,
                recorded_at=effective,
                request_id=request_id,
                actor_id=assignment.actor_id,
                actor_role=actor.role if actor else None,
                kind="assigned" if actor else "departed",
                member_id=item.member_id,
                previous_id=item.department_id,
                previous_name=change.old_name,
                department_id=assignment.department_id,
                department_name=assignment.department_name,
                reason=reason,
            )
        )


def depart(db: Session, enterprise: str, missing: list[Member], run_id: int, now: datetime) -> None:
    if not missing:
        return
    stmt = transfer_candidates(enterprise).where(
        Member.id.in_([m.id for m in missing]), Assignment.department_id.is_not(None)
    )
    transfer(
        db,
        [Change(a, d.name, account) for _, a, d, account in db.execute(stmt)],
        None,
        now=now,
        actor=None,
        run_id=run_id,
        request_id=f"directory:{run_id}",
        reason="完整同步确认离开",
    )
