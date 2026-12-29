"""单实例认证。每次进入事务都重新读取会话和资格，密码计算期间不持锁。"""

import asyncio
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.accounts.emails import normalize_email
from app.accounts.lifecycle import Purpose, digest, record, resolve, revoke, timestamp
from app.accounts.models import Account, AccountToken, LoginSession
from app.accounts.service import DirectoryExpired, require_directory
from app.core.transactions import cancellable_write, finish
from app.departments.models import Assignment, Department
from app.directory.models import DirectorySyncRun, Member
from app.directory.sync import DirectorySync

IDLE = timedelta(minutes=30)
ABSOLUTE = timedelta(hours=12)
ANONYMOUS = timedelta(minutes=15)
EXPIRED_RETENTION = timedelta(days=7)
hasher = PasswordHasher()


class Denied(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, member_ids: list[int] | None = None
    ) -> None:
        self.member_ids = member_ids
        super().__init__(message)
        self.status = status
        self.code = code


def unauthorized() -> Denied:
    return Denied(401, "UNAUTHORIZED", "会话已失效，请重新登录")


def bad_login() -> Denied:
    return Denied(401, "INVALID_LOGIN", "邮箱或密码错误")


class RateLimit:
    """每个应用实例在事件循环中维护短期限流计数，不保留明文标识。"""

    def __init__(self) -> None:
        self.counts: dict[str, tuple[datetime, int]] = {}

    def check(self, now: datetime, key: str, limit: int) -> None:
        key = digest(key)
        if len(self.counts) >= 4096:
            self.counts = {k: v for k, v in self.counts.items() if v[0] > now}
        end, count = self.counts.get(key, (now, 0))
        if end <= now:
            end, count = now + timedelta(minutes=1), 0
        if count >= limit or (key not in self.counts and len(self.counts) >= 4096):
            raise Denied(429, "RATE_LIMIT", "请求过于频繁，请稍后重试")
        self.counts[key] = (end, count + 1)


def create_session(
    db: Session, enterprise: str, now: datetime, account: Account | None = None
) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(
        LoginSession(
            digest=digest(raw),
            enterprise_id=enterprise,
            account_id=account.id if account else None,
            session_version=account.session_version if account else None,
            idle_until=timestamp(now + (IDLE if account else ANONYMOUS)),
            expires_at=timestamp(now + (ABSOLUTE if account else ANONYMOUS)),
        )
    )
    return raw


def _session_by_digest(
    db: Session, enterprise: str, session_digest: str, now: datetime
) -> LoginSession | None:
    return db.scalar(
        select(LoginSession).where(
            LoginSession.enterprise_id == enterprise,
            LoginSession.digest == session_digest,
            LoginSession.idle_until > timestamp(now),
            LoginSession.expires_at > timestamp(now),
            LoginSession.revoked_at.is_(None),
        )
    )


def csrf(raw: str) -> str:
    return digest("csrf:" + raw)


@dataclass
class Context:
    db: Session
    now: datetime
    session: LoginSession
    run: DirectorySyncRun
    account: Account | None
    department: Department | None

    @property
    def readable_department_id(self) -> int | None:
        """仅超管的查询可省略处过滤条件。"""
        if self.actor.role == "super_admin":
            return None
        if self.department is None:
            raise Denied(403, "FORBIDDEN", "尚未分配研发处，请联系超级管理员")
        return self.department.id

    @property
    def sampled_at(self) -> str:
        # require_directory 只允许有采样时间的已发布轮次。
        assert self.run.sampled_at is not None
        return self.run.sampled_at

    @property
    def actor(self) -> Account:
        if self.account is None:
            raise unauthorized()
        return self.account


def verify(encoded: str | None, password: str) -> bool:
    if not encoded:
        # 未注册、待激活与停用账户也执行相同成本的密码计算。
        hasher.hash(password)
        return False
    try:
        return hasher.verify(encoded, password)
    except VerificationError, InvalidHashError:
        return False


type Permission = Literal["public", "P1", "P2", "P3:read", "P3:write", "P4", "P5", "P6", "P7"]


class Authentication:
    def __init__(
        self,
        directory: DirectorySync,
        origin: str,
        *,
        integration_version: str = "1",
        quota_write_enabled: bool = False,
    ) -> None:
        self.directory = directory
        self.integration_version = integration_version
        self.quota_write_enabled = quota_write_enabled
        self.origin = origin
        self.enterprise = directory.enterprise_id
        self.limits = RateLimit()
        self.slots = asyncio.Semaphore(2)
        self.usage_ready = asyncio.Event()
        self.quota_ready = asyncio.Event()

    async def compute[T, **P](self, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        async with self.slots:
            return await finish(asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs)))

    async def prepare(self, raw: str) -> str:
        def ensure(db: Session) -> str:
            now = self.directory.clock()
            if _session_by_digest(db, self.enterprise, digest(raw), now):
                return raw
            cutoff = timestamp(now - EXPIRED_RETENTION)
            for model in (LoginSession, AccountToken):
                db.execute(
                    delete(model).where(
                        model.enterprise_id == self.enterprise, model.expires_at <= cutoff
                    )
                )
            return create_session(db, self.enterprise, now)

        return await cancellable_write(self.directory.engine, ensure)

    async def run_with_session[T](
        self,
        session_digest: str,
        permission: Permission,
        step: Callable[[Context], T],
        *,
        manual: bool = False,
        touch: bool = False,
    ) -> T:
        directory = self.directory
        enterprise = self.enterprise

        def execute(db: Session, *, sync_first: bool = False) -> T:
            now = directory.clock()
            session = _session_by_digest(db, enterprise, session_digest, now)
            if session is None:
                raise unauthorized()
            account = None
            department = None
            if permission != "public":
                account = db.scalar(
                    select(Account)
                    .join(Member)
                    .where(
                        Account.enterprise_id == enterprise,
                        Account.id == session.account_id,
                        Account.status == "active",
                        Account.session_version == session.session_version,
                        Member.present,
                        Member.enabled,
                    )
                )
                if account is None or account.role not in ("super_admin", "admin"):
                    raise unauthorized()
                if (permission == "P3:write" or manual) and account.role != "super_admin":
                    raise Denied(403, "FORBIDDEN", "仅超级管理员可以手动同步或维护组织")
                if permission == "P4" and account.role != "super_admin":
                    raise Denied(403, "FORBIDDEN", "仅超级管理员可以管理账户")
                if permission == "P5" and account.role != "super_admin":
                    raise Denied(403, "FORBIDDEN", "仅超级管理员可以调整额度")
                if permission == "P6" and account.role != "super_admin":
                    raise Denied(403, "FORBIDDEN", "仅超级管理员可以查看调额任务与审计")
                if permission == "P7" and account.role != "super_admin":
                    raise Denied(403, "FORBIDDEN", "仅超级管理员可以查看或测试企业接入")
                if account.role == "admin":
                    department = db.scalar(
                        select(Department)
                        .join(Assignment)
                        .where(
                            Department.enterprise_id == enterprise,
                            Department.archived_at.is_(None),
                            Assignment.member_id == account.member_id,
                            Assignment.valid_to.is_(None),
                        )
                    )
                    if permission in ("P2", "P3:read") and department is None:
                        raise Denied(403, "FORBIDDEN", "尚未分配研发处，请联系超级管理员")
                if touch:
                    session.idle_until = min(session.expires_at, timestamp(now + IDLE))
            if sync_first:
                # 手动同步也要先核验 P3，退出写事务后才访问上游。
                raise DirectoryExpired("手动刷新")
            run = require_directory(db, directory)
            return step(Context(db, now, session, run, account, department))

        try:
            return await cancellable_write(directory.engine, execute, sync_first=manual)
        except DirectoryExpired:
            pass
        await directory.sync()
        return await cancellable_write(directory.engine, execute)


@dataclass(frozen=True)
class Access:
    auth: Authentication
    raw: str

    def _session(self, db: Session, now: datetime) -> LoginSession:
        session = _session_by_digest(db, self.auth.enterprise, digest(self.raw), now)
        if session is None:
            raise unauthorized()
        return session

    async def check_local_session(self, *, logout: bool = False) -> None:
        """仅校验本地会话。退出只撤销当前登录，不读取成员目录。"""

        def check(db: Session) -> None:
            now = self.auth.directory.clock()
            session = self._session(db, now)
            if logout:
                if session.account_id is None:
                    raise unauthorized()
                session.revoked_at = timestamp(now)

        await cancellable_write(self.auth.directory.engine, check)

    async def run[T](
        self,
        permission: Permission,
        step: Callable[[Context], T],
        *,
        manual: bool = False,
    ) -> T:
        return await self.auth.run_with_session(
            digest(self.raw), permission, step, manual=manual, touch=True
        )

    async def login(self, email: str, password: str) -> str:
        normalized = normalize_email(email)
        self.auth.limits.check(self.auth.directory.clock(), "login:" + str(normalized), 8)

        def lookup(ctx: Context) -> Account | None:
            return ctx.db.scalar(
                select(Account)
                .join(Member)
                .where(
                    Account.enterprise_id == self.auth.enterprise,
                    Account.normalized_email == normalized,
                    Account.role.in_(("admin", "super_admin")),
                    Account.status == "active",
                    Member.enabled,
                    Member.present,
                )
            )

        def snapshot(ctx: Context) -> tuple[int, int, str | None] | None:
            account = lookup(ctx)
            if not account:
                return None
            return account.id, account.session_version, account.password_hash

        saved = await self.run("public", snapshot)
        if not await self.auth.compute(verify, saved[2] if saved else None, password):
            raise bad_login()

        def rotate(ctx: Context) -> str:
            account = lookup(ctx)
            if not account or (account.id, account.session_version, account.password_hash) != saved:
                raise bad_login()
            ctx.session.revoked_at = timestamp(ctx.now)
            return create_session(ctx.db, self.auth.enterprise, ctx.now, account)

        return await self.run("public", rotate)

    async def change(self, old: str, new: str) -> None:
        def snapshot(ctx: Context) -> tuple[int, str | None]:
            return ctx.actor.session_version, ctx.actor.password_hash

        version, encoded = await self.run("P1", snapshot)
        if not await self.auth.compute(verify, encoded, old):
            raise Denied(422, "WRONG_PASSWORD", "当前密码不正确")
        replacement = await self.auth.compute(hasher.hash, new)

        def update(ctx: Context) -> None:
            if snapshot(ctx) != (version, encoded):
                raise unauthorized()
            ctx.actor.password_hash = replacement
            revoke(ctx.db, ctx.actor, ctx.now)
            record(ctx.db, ctx.actor, "change_password", ctx.actor.id, ctx.run.id, ctx.now)

        await self.run("P1", update)

    async def preview(self, purpose: Purpose, token: str) -> str:
        def check(ctx: Context) -> str:
            return resolve(ctx.db, self.auth.enterprise, purpose, token, ctx.now)[1].login_email

        return await self.run("public", check)

    async def consume(self, purpose: Purpose, token: str, password: str) -> bool:
        """成功后返回当前浏览器是否需要清除原登录 Cookie。"""
        await self.preview(purpose, token)
        encoded = await self.auth.compute(hasher.hash, password)

        def update(ctx: Context) -> bool:
            link, account = resolve(ctx.db, self.auth.enterprise, purpose, token, ctx.now)
            link.consumed_at = timestamp(ctx.now)
            account.password_hash = encoded
            account.status = "active"
            revoke(ctx.db, account, ctx.now)
            record(ctx.db, account, purpose, account.id, ctx.run.id, ctx.now)
            if ctx.session.account_id is None:
                return False
            # 可能由另一账户的浏览器完成操作。与令牌消费一起提交或一起回滚。
            ctx.session.revoked_at = timestamp(ctx.now)
            return True

        return await self.run("public", update)
