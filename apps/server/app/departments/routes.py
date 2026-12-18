from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Path, Query

from app.accounts.routes import Read, Write
from app.accounts.schemas import Failure, Identity, Reply
from app.departments import service
from app.departments.schemas import (
    Archive,
    Changes,
    DepartmentList,
    DepartmentName,
    DepartmentQuery,
    Transfer,
)

router = APIRouter(
    prefix="/api/v1",
    responses={code: {"model": Failure} for code in (401, 403, 404, 409, 422, 429, 503)},
)


@router.get("/departments", response_model_exclude_none=True, summary="查看研发处和在册人数")
async def departments(ctx: Read, query: Annotated[DepartmentQuery, Query()]) -> DepartmentList:
    """P3 读取。管理员仅见本人所在处和本处人数。仅超管返回 meta.unassignedCount。"""
    return await ctx.run("P3:read", lambda state: service.roster(state, query))


@router.post("/departments", summary="创建研发处")
async def create(ctx: Write, body: DepartmentName) -> Reply[Identity]:
    """仅超管可执行 P3 写入。名称规范化后在本企业内唯一，包括已归档的研发处。"""
    request_id = uuid4()
    did = await ctx.run("P3:write", lambda state: service.save(state, body, request_id))
    return Reply(data=Identity(id=did), requestId=request_id)


@router.patch("/departments/{id}", summary="重命名或归档研发处")
async def modify(
    ctx: Write, id: Annotated[int, Path(gt=0, le=2**63 - 1)], body: DepartmentName | Archive
) -> Reply[Identity]:
    """仅超管可执行 P3 写入。提交 name 或 action=archive。有在册成员时不能归档。"""
    request_id = uuid4()
    await ctx.run("P3:write", lambda state: service.save(state, body, request_id, id))
    return Reply(data=Identity(id=id), requestId=request_id)


@router.post("/department-assignments", summary="批量分配、调处或移出成员")
async def assign(ctx: Write, body: Transfer) -> Reply[Changes]:
    """仅超管。目标为空表示移出。管理员离开原处即降权。版本或降权名单冲突整批回滚。"""
    request_id = uuid4()
    count = await ctx.run("P3:write", lambda state: service.assign(state, body, request_id))
    return Reply(data=Changes(changedCount=count), requestId=request_id)
