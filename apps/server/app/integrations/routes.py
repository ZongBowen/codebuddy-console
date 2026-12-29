"""P7 接入诊断。只使用部署端已有的客户端，不接受连接参数。"""

import logging
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.accounts.auth import Context, Denied
from app.accounts.lifecycle import timestamp
from app.accounts.routes import Read, Write
from app.accounts.schemas import Failure, Model, Problem, Reply
from app.integrations.codebuddy.client import CodeBuddyError

logger = logging.getLogger("uvicorn.app")

# 仅映射客户端的固定错误，未知错误也不能把异常文本写入日志。
PROBE_FAILURES = {
    "HTTP 401": "authentication",
    "HTTP 403": "forbidden",
    "HTTP 429": "rate_limit",
    "上游超时": "timeout",
    "上游请求编码失败": "invalid_header",
    "上游请求失败": "network",
    "上游业务码异常": "invalid_response",
    "members 响应字段无效": "invalid_response",
    "响应分页参数不匹配": "invalid_response",
    "本页人数与总数不符": "invalid_response",
}

router = APIRouter(
    prefix="/api/v1/integration",
    responses={code: {"model": Failure} for code in (401, 403, 422, 429, 503)},
)


class IntegrationStatus(Model):
    integrationVersion: str
    readProfile: str
    quotaWriteEnabled: bool
    lastSyncAt: str


class ConnectionCheck(Model):
    integrationVersion: str
    checkedAt: str


class ConnectionFailure(Failure):
    integrationVersion: str


async def no_parameters(request: Request) -> None:
    if request.query_params:
        raise Denied(422, "INVALID_INPUT", "接入诊断不接受查询参数")
    async for chunk in request.stream():
        if chunk:
            raise Denied(422, "INVALID_INPUT", "接入诊断不接受请求体")


@router.get("", summary="查看企业接入状态")
async def integration_status(ctx: Read, request: Request) -> Reply[IntegrationStatus]:
    """P7。仅返回接入版本、读取配置、调额写入开关及最近成功的全量同步时间。"""
    await no_parameters(request)

    def status(state: Context) -> IntegrationStatus:
        return IntegrationStatus(
            integrationVersion=ctx.auth.integration_version,
            readProfile=ctx.auth.directory.client.profile.version,
            quotaWriteEnabled=ctx.auth.quota_write_enabled,
            lastSyncAt=state.sampled_at,
        )

    return Reply(data=await ctx.run("P7", status))


@router.post(
    "/test",
    summary="测试企业只读连接",
    response_model=Reply[ConnectionCheck],
    responses={503: {"model": ConnectionFailure | Failure}},
)
async def test_connection(ctx: Write, request: Request) -> Reply[ConnectionCheck] | JSONResponse:
    """P7。仅读取成员首页。成功及探测失败均标明实际接入版本，不验证调额写入能力。"""
    await no_parameters(request)
    await ctx.run("P7", lambda _: None)
    request_id = request.state.request_id = uuid4()
    version = ctx.auth.integration_version
    category = None
    try:
        await ctx.auth.directory.client.members(1)
    except CodeBuddyError as exc:
        category = PROBE_FAILURES.get(str(exc), "other")
    except Exception:
        # 仅兜底客户端探测。异常可能含认证头，绝不记录原文或堆栈。取消仍向外传播。
        category = "other"
    if category:
        logger.warning("企业连接测试失败 request_id=%s category=%s", request_id, category)
    # 网络请求后先重新鉴权。退出或撤权时不能将接入版本带回浏览器。
    checked_at = await ctx.run("P7", lambda state: timestamp(state.now))
    if category:
        body = ConnectionFailure(
            integrationVersion=version,
            requestId=request_id,
            error=Problem(
                code="CONNECTION_FAILED",
                message="成员接口读取失败，请联系部署人员检查企业接入",
                retryable=True,
            ),
        )
        return JSONResponse(
            body.model_dump(mode="json", exclude_none=True),
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    return Reply(
        data=ConnectionCheck(integrationVersion=version, checkedAt=checked_at),
        requestId=request_id,
    )
