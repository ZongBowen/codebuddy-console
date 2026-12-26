from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request

from app.accounts.auth import Context
from app.accounts.routes import Read, Write
from app.accounts.schemas import Failure, Paging
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.usage import MemberLimit
from app.usage import collector, cycles, dashboard, service
from app.usage.reader import UsageReader
from app.usage.schemas import (
    CustomQuery,
    CycleOptions,
    CycleQuery,
    DepartmentUsage,
    MemberDetail,
    QueryScope,
    RankingQuery,
    UsageMeta,
    UsageRanking,
    UsageReply,
)

ResourceId = Annotated[int, Path(gt=0, le=2**63 - 1)]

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
    """P2。冻结时间与名单。需采集时先返回排队中的查询 ID，按 ID 读取进度和结果。"""
    return await _schedule(ctx, request, body)


@router.post("/usage/queries/{id}/refresh", summary="按原条件刷新或重新查询")
async def refresh_query(ctx: Write, request: Request, id: ResourceId) -> UsageReply[QueryScope]:
    """P2。复核原 ID，按原周期或自定义范围和原始筛选新建查询，重新确定实际截点和归属。"""
    return await _schedule(ctx, request, id)


async def _schedule(
    ctx: Write, request: Request, source: CycleQuery | CustomQuery | int
) -> UsageReply[QueryScope]:
    confirmation = getattr(request.state, "usage_confirmation_time", None)
    enabled = ctx.auth.directory.client.profile.e1_details

    def freeze(state: Context) -> UsageReply[QueryScope]:
        scope = (
            service.refresh(state, source, confirmation)
            if isinstance(source, int)
            else service.create(state, source, confirmation)
        )
        return _reply(state, collector.schedule(state, scope, enabled=enabled))

    try:
        return await ctx.run("P2", freeze)
    finally:
        # 即使请求在事务已经提交时被取消，也要让执行器检查队列。
        if enabled:
            ctx.auth.usage_ready.set()


@router.get("/usage/queries/{id}", summary="重新打开用量查询并读取采集状态")
async def read_query(
    ctx: Read, id: ResourceId, page: Annotated[Paging, Query()]
) -> UsageReply[QueryScope]:
    """P2。整份复核后返回原名单、归属及状态，仅完成时提供报表。"""
    return await ctx.run("P2", lambda state: _reply(state, service.reopen(state, id, page)))


@router.get("/usage/queries/{id}/departments", summary="比较研发处用量")
async def department_usage(ctx: Read, id: ResourceId) -> UsageReply[list[DepartmentUsage]]:
    """企业范围 P2。按成功快照的研发处归属分组，待分配单列。"""
    return await ctx.run("P2", lambda state: _reply(state, dashboard.departments(state, id)))


@router.get("/usage/queries/{id}/members", summary="读取用量概览与成员排行")
async def member_ranking(
    ctx: Read, id: ResourceId, filters: Annotated[RankingQuery, Query()]
) -> UsageReply[UsageRanking]:
    """P2。复核整份成功报表后按原归属筛选，汇总所选范围，按用量降序分页。"""
    return await ctx.run("P2", lambda state: _reply(state, dashboard.ranking(state, id, filters)))


@router.get("/usage/queries/{id}/members/{memberId}", summary="读取成员用量与当前限额")
async def member_usage(ctx: Read, id: ResourceId, memberId: ResourceId) -> UsageReply[MemberDetail]:
    """P2。读取当前限额前后均核对权限。仅确认同一当前周期时提供利用率与剩余量。"""
    row, present, cycle_id = await ctx.run(
        "P2", lambda state: dashboard.member(state, id, memberId)
    )
    directory = ctx.auth.directory
    client = directory.client
    limit = MemberLimit("unknown")
    observed = None
    started = None
    current = None
    if present:
        uid = UUID(row.userId)
        reader = UsageReader(client, end_inclusive=True, clock=directory.clock)
        report = await reader.limits([uid])
        if report.pages_complete and uid in report.items:
            limit = report.items[uid].cycle_limit
            started = report.batches[0].started_at
            observed = report.batches[0].finished_at
            if cycle_id is not None and limit.value:
                try:
                    current = await reader.cycle()
                except CodeBuddyError:
                    pass

    def finish(state: Context) -> UsageReply[MemberDetail]:
        active = None
        if current and current.window and started:
            window = current.window
            if window.start <= started <= state.now < window.end_exclusive:
                active = cycles.options(
                    state, current.data, current.observed_at, client.profile.version
                ).currentId
        return _reply(state, dashboard.detail(state, id, memberId, limit, observed, active))

    return await ctx.run("P2", finish)
