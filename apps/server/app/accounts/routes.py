import secrets
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Cookie, Depends, Header, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.accounts import management
from app.accounts.auth import Access, Authentication, Context, Denied, csrf, unauthorized
from app.accounts.lifecycle import Purpose, issue
from app.accounts.schemas import (
    AccountInfo,
    AccountQuery,
    ChangePassword,
    ChangeRole,
    ChangeState,
    Delivery,
    DeliveryCheck,
    Email,
    Failure,
    GrantAdmin,
    Identity,
    ListReply,
    Login,
    MemberInfo,
    MemberQuery,
    NewAccount,
    Notice,
    Preview,
    Problem,
    Profile,
    Reply,
    SessionInfo,
    SetPassword,
)
from app.accounts.service import AccountError, DirectoryExpired
from app.integrations.codebuddy.client import CodeBuddyError

COOKIE = "__Host-console"
router = APIRouter(
    prefix="/api/v1",
    responses={code: {"model": Failure} for code in (401, 403, 404, 422, 429, 503)},
)


async def failure(request: Request, error: Exception) -> JSONResponse:
    if isinstance(error, Denied):
        status, code, message = error.status, error.code, str(error)
    elif isinstance(error, RequestValidationError):
        status, code, message = 422, "INVALID_INPUT", "请检查必填项和输入格式"
    elif isinstance(error, AccountError) and not isinstance(error, DirectoryExpired):
        status, code, message = 422, "ACCOUNT_ERROR", str(error)
    elif isinstance(error, (CodeBuddyError, DirectoryExpired)):
        status, code, message = 503, "DIRECTORY_UNAVAILABLE", "成员同步未完成，请稍后重试"
    else:
        status, code, message = 503, "UNAVAILABLE", "服务暂时不可用，请稍后重试"
    problem = Problem(code=code, message=message, retryable=status in (429, 503))
    if isinstance(error, Denied):
        problem.memberIds = error.member_ids
    # 调额确认可能在返回业务冲突前已提交超时审计，沿用该请求的服务端 ID。
    body = Failure(error=problem, requestId=getattr(request.state, "request_id", None) or uuid4())
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status,
        headers={"Cache-Control": "no-store"},
    )


async def access(
    request: Request, response: Response, cookie: Annotated[str | None, Cookie(alias=COOKIE)] = None
) -> Access:
    response.headers["Cache-Control"] = "no-store"
    auth: Authentication | None = getattr(request.state, "auth", None)
    if not auth:
        raise Denied(503, "NOT_CONFIGURED", "控制台尚未配置企业接入")
    if request.method != "GET" or request.url.path.endswith("/csrf"):
        source = request.client.host if request.client else "unknown"
        auth.limits.check(auth.directory.clock(), "source:" + source, 90)
    return Access(auth, cookie or "")


Read = Annotated[Access, Depends(access)]
AccountId = Annotated[int, Path(gt=0, le=2**63 - 1)]


async def write(
    ctx: Read,
    origin: Annotated[str | None, Header()] = None,
    token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Access:
    if not ctx.raw:
        raise unauthorized()
    if (
        origin != ctx.auth.origin
        or not token
        or not token.isascii()
        or not secrets.compare_digest(csrf(ctx.raw), token)
    ):
        raise Denied(403, "CSRF", "请求来源或会话校验失败，请刷新页面")
    return ctx


Write = Annotated[Access, Depends(write)]


def session_info(response: Response, raw: str) -> Reply[SessionInfo]:
    response.set_cookie(COOKIE, raw, secure=True, httponly=True, samesite="lax")
    return Reply(data=SessionInfo(csrfToken=csrf(raw)))


@router.get("/auth/csrf", summary="建立匿名会话或获取当前 CSRF 令牌")
async def prepare(ctx: Read, response: Response) -> Reply[SessionInfo]:
    return session_info(response, await ctx.auth.prepare(ctx.raw))


@router.post("/auth/login", summary="登录并轮换会话")
async def login(ctx: Write, response: Response, body: Login) -> Reply[SessionInfo]:
    return session_info(response, await ctx.login(body.email, body.password))


@router.post("/auth/password-reset-requests", summary="查看人工重置方式")
async def request_reset(ctx: Write, body: Email) -> Reply[Notice]:
    """统一反馈，不查找邮箱，不签发链接。"""
    await ctx.check_local_session()
    return Reply(data=Notice(message="请联系超级管理员核验身份，获取重置链接。"))


@router.post("/auth/link", summary="验证用途并查看绑定邮箱")
async def preview(ctx: Write, body: Preview) -> Reply[Email]:
    return Reply(data=Email(email=await ctx.preview(body.purpose, body.token)))


@router.post("/auth/activate", summary="消费激活链接并设置密码")
async def activate(ctx: Write, response: Response, body: SetPassword) -> Reply[Notice]:
    if await ctx.consume("activation", body.token, body.password):
        response.delete_cookie(COOKIE, secure=True, httponly=True)
    return Reply(data=Notice(message="激活成功，请登录。"))


@router.post("/auth/reset-password", summary="消费重置链接并设置密码")
async def reset(ctx: Write, response: Response, body: SetPassword) -> Reply[Notice]:
    if await ctx.consume("reset", body.token, body.password):
        response.delete_cookie(COOKIE, secure=True, httponly=True)
    return Reply(data=Notice(message="密码已重置，请重新登录。"))


@router.get("/me", summary="查看本人资料与能力")
async def me(ctx: Read) -> Reply[Profile]:
    """P1。返回企业、本处或无业务范围及组织写权限。未分配的管理员仅有 P1。"""
    return Reply(data=await ctx.run("P1", management.profile))


@router.post("/me/change-password", summary="修改本人密码并撤销全部会话")
async def change_password(ctx: Write, response: Response, body: ChangePassword) -> Reply[Notice]:
    await ctx.change(body.currentPassword, body.password)
    response.delete_cookie(COOKIE, secure=True, httponly=True)
    return Reply(data=Notice(message="密码已修改，请重新登录。"))


@router.post("/auth/logout", summary="退出当前会话")
async def logout(ctx: Write, response: Response) -> Reply[Notice]:
    await ctx.check_local_session(logout=True)
    response.delete_cookie(COOKIE, secure=True, httponly=True)
    return Reply(data=Notice(message="已退出登录。"))


@router.get("/members", summary="按姓名或 UUID 查找企业成员")
async def members(ctx: Read, query: Annotated[MemberQuery, Query()]) -> ListReply[MemberInfo]:
    """P3 读取。管理员仅可查本处，越界返回 404。仅超管返回调处预览所需的管理员标记。"""
    return await ctx.run("P3:read", lambda state: management.members(state, query))


@router.post("/members/sync", summary="手动同步成员目录")
async def sync(ctx: Write) -> Reply[Identity]:
    """P3 写入。仅超管可手动同步，等待完整发布后返回同步轮次 ID。"""
    run_id = await ctx.run("P3:write", lambda state: state.run.id, manual=True)
    return Reply(data=Identity(id=run_id))


@router.get("/accounts", summary="按登录邮箱查询管理账户")
async def accounts(ctx: Read, query: Annotated[AccountQuery, Query()]) -> ListReply[AccountInfo]:
    """P4。按邮箱检索。返回账户版本、成员版本和当前归属，供重新授权时核对。"""
    return await ctx.run("P4", lambda state: management.accounts(state, query))


@router.post("/accounts", summary="为有效企业成员开通管理账户")
async def create(ctx: Write, body: NewAccount) -> Reply[Identity]:
    """P4。需要手填登录邮箱，成功后另行交付激活链接。"""
    aid = await ctx.run("P4", lambda state: management.open_member(state, ctx.auth.directory, body))
    return Reply(data=Identity(id=aid))


@router.patch(
    "/accounts/{id}",
    responses={409: {"model": Failure}},
    summary="换绑邮箱、变更角色、停用、恢复或重新授权",
)
async def modify(
    ctx: Write, id: AccountId, body: Email | ChangeRole | ChangeState | GrantAdmin
) -> Reply[Notice]:
    """P4。调处撤权后提交 grant_admin、version 和 memberVersion 重新授权，须重新激活。"""
    await ctx.run("P4", lambda state: management.change(state, id, body))
    if isinstance(body, GrantAdmin):
        return Reply(data=Notice(message="已重新授予管理员角色，请核对邮箱并交付激活链接。"))
    return Reply(data=Notice(message="账户已更新。"))


async def deliver(ctx: Access, aid: int, purpose: Purpose, body: DeliveryCheck) -> Reply[Delivery]:
    def create(state: Context) -> str:
        account = management.target(state, aid)
        if account.login_email != body.email or account.session_version != body.version:
            raise Denied(409, "ACCOUNT_CHANGED", "账户信息已变化，请关闭弹窗并重新核验邮箱")
        return issue(
            state.db,
            account,
            purpose,
            state.actor.id,
            state.run.id,
            state.now,
            ctx.auth.origin,
        )

    return Reply(data=Delivery(link=await ctx.run("P4", create)))


@router.post(
    "/accounts/{id}/activation", responses={409: {"model": Failure}}, summary="交付一次性激活链接"
)
async def activation(ctx: Write, id: AccountId, body: DeliveryCheck) -> Reply[Delivery]:
    """P4。仅待激活账户可用，重发会撤销之前的链接。"""
    return await deliver(ctx, id, "activation", body)


@router.post(
    "/accounts/{id}/reset", responses={409: {"model": Failure}}, summary="交付一次性重置链接"
)
async def reset_link(ctx: Write, id: AccountId, body: DeliveryCheck) -> Reply[Delivery]:
    """P4。仅已激活账户可用，重发会撤销之前的链接。"""
    return await deliver(ctx, id, "reset", body)
