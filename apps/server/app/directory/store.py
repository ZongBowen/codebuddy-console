from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.accounts.lifecycle import record, revoke
from app.accounts.models import Account
from app.departments import history
from app.directory.models import DirectorySyncItem, DirectorySyncRun, Member, MemberDeparture
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.members import MemberPage


def _utc(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("时间必须含时区")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _discard_items(session: Session, run: DirectorySyncRun) -> None:
    session.execute(
        delete(DirectorySyncItem).where(
            DirectorySyncItem.enterprise_id == run.enterprise_id,
            DirectorySyncItem.run_id == run.id,
        )
    )


def start(session: Session, enterprise_id: str) -> int:
    # 单实例重启后，上一轮尚未发布的分页不能接着用。
    previous = session.scalar(
        select(DirectorySyncRun).where(
            DirectorySyncRun.enterprise_id == enterprise_id, DirectorySyncRun.status == "running"
        )
    )
    if previous:
        fail(session, previous.id, "同步中断")
    run = DirectorySyncRun(enterprise_id=enterprise_id, status="running", scan=1, page_num=0)
    session.add(run)
    session.flush()
    return run.id


def fail(session: Session, run_id: int, reason: str, request_id: str | None = None) -> None:
    run = session.get(DirectorySyncRun, run_id)
    if run is not None and run.status == "running":
        run.status = "failed"
        run.error = reason
        run.request_id = request_id
        _discard_items(session, run)


def _active(session: Session, run_id: int) -> DirectorySyncRun:
    run = session.get(DirectorySyncRun, run_id)
    if run is None or run.status != "running":
        raise RuntimeError("目录同步轮次已失效")
    return run


def stage(session: Session, run_id: int, page: MemberPage, request_id: str | None) -> None:
    run = _active(session, run_id)
    if run.page_num + 1 != page.page_num:
        raise CodeBuddyError("分页不连续", request_id)
    if run.total_count is not None and page.total_count != run.total_count:
        raise CodeBuddyError("成员总数变化", request_id)
    run.page_num = page.page_num
    run.total_count = page.total_count
    run.request_id = request_id
    session.add_all(
        DirectorySyncItem(
            enterprise_id=run.enterprise_id,
            run_id=run.id,
            scan=run.scan,
            page_num=page.page_num,
            user_id=str(item.user_id),
            user_name=item.user_name,
            joined_at=_utc(item.joined_at) if item.joined_at else None,
            enabled=item.enabled,
        )
        for item in page.items
    )


def _departure(member: Member, upper_bound: str) -> MemberDeparture:
    return MemberDeparture(
        enterprise_id=member.enterprise_id,
        member_id=member.id,
        joined_at=member.joined_at,
        departed_at=upper_bound,
    )


def publish(session: Session, run_id: int, sampled_at: datetime) -> bool:
    """完整校验与发布共用事务。返回 False 表示需从首页复查一次。"""
    run = _active(session, run_id)
    scope = (
        DirectorySyncItem.enterprise_id == run.enterprise_id,
        DirectorySyncItem.run_id == run.id,
    )
    items = {
        item.user_id: item
        for item in session.scalars(
            select(DirectorySyncItem).where(*scope, DirectorySyncItem.scan == run.scan)
        )
    }
    if len(items) != run.total_count:
        raise CodeBuddyError("暂存人数与总数不符", run.request_id)

    if run.scan == 2:
        initial = session.scalars(
            select(DirectorySyncItem.user_id).where(*scope, DirectorySyncItem.scan == 1)
        )
        if set(initial) != items.keys():
            raise CodeBuddyError("复查名单不一致", run.request_id)

    members = {
        member.user_id: member
        for member in session.scalars(
            select(Member).where(Member.enterprise_id == run.enterprise_id)
        )
    }
    missing = [m for uid, m in members.items() if m.present and uid not in items]
    if missing and run.scan == 1:
        run.scan = 2
        run.page_num = 0
        return False

    # 只有完整发布才能撤权。兼顾旧库中上轮已失去资格、这次重新出现的账户。
    revoked = [
        member.id
        for uid, member in members.items()
        if not member.present or not member.enabled or uid not in items or not items[uid].enabled
    ]
    # 先处理离开原处的管理员，随后跳过已随归属撤权的账户，避免递增两次版本。
    history.depart(session, run.enterprise_id, missing, run.id, sampled_at)
    if revoked:
        for account in session.scalars(
            select(Account).where(
                Account.enterprise_id == run.enterprise_id,
                Account.member_id.in_(revoked),
                Account.status != "disabled",
            )
        ).all():
            account.status = "disabled"
            revoke(session, account, sampled_at)
            record(session, account, "directory_disabled", None, run.id, sampled_at)

    previous_sample = session.scalar(
        select(DirectorySyncRun.sampled_at)
        .where(
            DirectorySyncRun.enterprise_id == run.enterprise_id,
            DirectorySyncRun.status == "published",
        )
        .order_by(DirectorySyncRun.id.desc())
        .limit(1)
    )
    for member in missing:
        session.add(_departure(member, _utc(sampled_at)))
        member.present = False
        member.version += 1
    discovered: list[Member] = []
    for uid, item in items.items():
        member = members.get(uid)
        if member is None:
            member = Member(enterprise_id=run.enterprise_id, user_id=uid, version=1)
            session.add(member)
            discovered.append(member)
        elif (
            member.present
            and previous_sample is not None
            and (member.joined_at is None or member.joined_at <= previous_sample)
            and item.joined_at is not None
            and item.joined_at > previous_sample
        ):
            # 两轮都在册，中途离开的确切时间未知。新加入时间是上一次经历的上界。
            session.add(_departure(member, item.joined_at))
        member.user_name = item.user_name
        member.joined_at = item.joined_at
        member.enabled = item.enabled
        member.present = True
        if member.id is not None and session.is_modified(member):
            member.version += 1

    history.initialize(session, discovered, sampled_at)
    run.status = "published"
    run.sampled_at = _utc(sampled_at)
    _discard_items(session, run)
    return True
