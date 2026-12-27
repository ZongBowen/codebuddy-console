from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, Path, Query, Request

from app.accounts.auth import Access, Context, Denied
from app.accounts.routes import Read, Write
from app.accounts.schemas import Failure, ListReply, Reply
from app.quotas import operations, previews, results, state
from app.quotas.schemas import (
    AuditEntry,
    BatchInfo,
    ConfirmQuota,
    CurrentQuota,
    NewPreview,
    QuotaDetail,
    QuotaJob,
    QuotaPreviewInfo,
    QuotaReceipt,
    QuotaSearch,
    Resolution,
)

router = APIRouter(
    prefix="/api/v1",
    responses={code: {"model": Failure} for code in (401, 403, 404, 409, 422, 429, 503)},
)


async def require_p5(ctx: Write) -> Access:
    # 在校验请求体、幂等键之前拒绝未登录者和管理员。业务事务仍需重新鉴权。
    await ctx.run("P5", lambda _: None)
    return ctx


QuotaWrite = Annotated[Access, Depends(require_p5)]


@router.post("/quota-previews", summary="生成调额预览")
async def create_quota_preview(ctx: QuotaWrite, body: NewPreview) -> Reply[QuotaPreviewInfo]:
    """P5。按成员或研发处固定逐人原值、绝对目标和当前周期。仅 ready 项参与确认。"""
    return await previews.create(ctx, body)


@router.get("/quota-previews/{id}", summary="读取本人调额预览")
async def read_quota_preview(
    ctx: Read, id: Annotated[int, Path(gt=0, le=2**63 - 1)]
) -> Reply[QuotaPreviewInfo]:
    """P5。仅本人可重开已保存的预览，不重新采样或延长有效期。"""
    return await ctx.run(
        "P5",
        lambda state: Reply(data=previews.describe(state, ctx.auth, *previews.owned(state, id))),
    )


@router.post("/quota-operations", status_code=202, summary="确认调额并入队")
async def confirm_quota(
    ctx: QuotaWrite,
    request: Request,
    body: ConfirmQuota,
    key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")],
) -> Reply[QuotaReceipt]:
    """P5。首次确认本人预览须传 execute=true 授权执行。原键与预览 ID 重放可省略声明，不续期。"""
    if len(request.headers.getlist("Idempotency-Key")) != 1:
        raise Denied(422, "INVALID_INPUT", "请提供唯一的幂等键")
    request.state.request_id = uuid4()
    try:
        return await operations.confirm(ctx, body, key, request.state.request_id)
    finally:
        ctx.auth.quota_ready.set()


ResourceId = Annotated[int, Path(gt=0, le=2**63 - 1)]
Filters = Annotated[QuotaSearch, Query()]


@router.get("/members/{id}", summary="读取可见成员资料和当前限额")
async def member_quota(ctx: Read, id: ResourceId) -> Reply[CurrentQuota]:
    """P2。按当前研发处范围复核，始终排除操作人、上游操作时间和调额历史。"""
    return Reply(data=await results.current(ctx, id))


@router.get("/jobs", summary="检索企业调额任务")
async def jobs(ctx: Read, query: Filters) -> ListReply[QuotaJob]:
    """P6。按任务、目标成员或请求 ID 筛选，默认最新在前。"""
    return await ctx.run("P6", lambda s: results.jobs(s, query))


@router.get("/members/{id}/quota-history", summary="查看成员调额历史")
async def member_history(ctx: Read, id: ResourceId, query: Filters) -> ListReply[QuotaJob]:
    """P6。仅返回该成员曾被占用的调额任务，逐人结果见任务详情。"""
    return await ctx.run("P6", lambda s: results.jobs(s, query.model_copy(update={"memberId": id})))


@router.get("/jobs/{id}", summary="查看企业调额任务详情")
@router.get("/quota-operations/{id}", summary="查看调额逐人结果与审计")
async def quota_operation(ctx: Read, id: ResourceId) -> Reply[QuotaDetail]:
    """P6。按企业读取。批次响应与逐人观测独立，目标已核实不代表写调用已确认。"""
    return await ctx.run("P6", lambda s: Reply(data=results.detail(s, id)))


@router.get("/quota-operations/{id}/batches", summary="查看调额发送批次")
async def quota_batches(ctx: Read, id: ResourceId) -> Reply[list[BatchInfo]]:
    """P6。返回各批成员、发送意图、上游响应及回查进度。"""
    return await ctx.run("P6", lambda s: Reply(data=results.batches(s, id)))


@router.get("/audit-logs", summary="检索调额审计")
async def quota_audit(ctx: Read, query: Filters) -> ListReply[AuditEntry]:
    """P6。仅本企业调额审计。按任务、目标成员或请求 ID 筛选。"""
    return await ctx.run("P6", lambda s: results.audit_logs(s, query))


@router.post("/quota-operations/{id}/reconcile", summary="只读复核待核实的调额目标")
async def reconcile(ctx: QuotaWrite, id: ResourceId) -> Reply[QuotaDetail]:
    """P5。仅待复核任务可再次回查，已核实成员不参与，不重发调额请求。"""
    try:
        return await _review(ctx, id, None)
    finally:
        ctx.auth.quota_ready.set()


@router.post("/quota-operations/{id}/resolve", summary="人工结束待复核任务")
async def resolve(ctx: QuotaWrite, id: ResourceId, body: Resolution) -> Reply[QuotaDetail]:
    """P5。确认执行已结束，记录证据、风险与原因并释放占用。后续调整需新预览。"""
    return await _review(ctx, id, body)


async def _review(ctx: Access, oid: int, resolution: Resolution | None) -> Reply[QuotaDetail]:
    rid = uuid4()

    def apply(s: Context) -> Reply[QuotaDetail]:
        state.review(s, oid, rid, resolution)
        return Reply(data=results.detail(s, oid), requestId=rid)

    return await ctx.run("P5", apply)
