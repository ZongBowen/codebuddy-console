from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, Path, Request

from app.accounts.auth import Access, Denied
from app.accounts.routes import Read, Write
from app.accounts.schemas import Failure, Reply
from app.quotas import operations, previews
from app.quotas.schemas import ConfirmQuota, NewPreview, QuotaPreviewInfo, QuotaReceipt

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
    """P5。只接受本人预览 ID 和唯一幂等键。同键同请求返回原任务，不延长排队时限。"""
    if len(request.headers.getlist("Idempotency-Key")) != 1:
        raise Denied(422, "INVALID_INPUT", "请提供唯一的幂等键")
    request.state.request_id = uuid4()
    return await operations.confirm(ctx, body, key, request.state.request_id)
