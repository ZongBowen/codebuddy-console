from typing import Annotated

from fastapi import APIRouter, Path, Query, Request

from app.accounts.auth import Context
from app.accounts.routes import Read, Write
from app.accounts.schemas import Failure, Paging
from app.integrations.codebuddy.client import CodeBuddyError
from app.usage import cycles, service
from app.usage.schemas import (
    CustomQuery,
    CycleOptions,
    CycleQuery,
    QueryScope,
    UsageMeta,
    UsageReply,
)

router = APIRouter(
    prefix="/api/v1",
    responses={code: {"model": Failure} for code in (401, 403, 404, 422, 429, 503)},
)


def _reply[T](state: Context, data: T) -> UsageReply[T]:
    return UsageReply(data=data, meta=UsageMeta(sampledAt=state.sampled_at))


@router.get("/quota-cycles", summary="读取当前周期与本企业已记录周期")
async def quota_cycles(ctx: Read) -> UsageReply[CycleOptions]:
    """P2。当前周期不可用时仍返回已记录的有效周期，可继续自定义查询。"""
    await ctx.run("P2", lambda _: None)
    directory = ctx.auth.directory
    client = directory.client
    profile = client.profile.version
    try:
        data, _ = await client.quota_cycle()
    except CodeBuddyError:
        data = None
    observed = directory.clock()
    return await ctx.run(
        "P2", lambda state: _reply(state, cycles.options(state, data, observed, profile))
    )


@router.post("/usage/queries", summary="创建用量查询并保存时间与人员范围")
async def create_query(
    ctx: Write, request: Request, body: CycleQuery | CustomQuery
) -> UsageReply[QueryScope]:
    """P2。选择已观测周期或带时区的整分钟起止。省略成员取可见范围，空数组不选人。仅返回查询范围和首屏名单。"""
    confirmation = getattr(request.state, "usage_confirmation_time", None)
    return await ctx.run(
        "P2", lambda state: _reply(state, service.create(state, body, confirmation))
    )


@router.get("/usage/queries/{id}", summary="重新打开用量查询范围")
async def read_query(
    ctx: Read, id: Annotated[int, Path(gt=0, le=2**63 - 1)], page: Annotated[Paging, Query()]
) -> UsageReply[QueryScope]:
    """P2。整份复核后分页返回原名单与归属。meta.sampledAt 为本次鉴权的目录采样时间。"""
    return await ctx.run("P2", lambda state: _reply(state, service.reopen(state, id, page)))
