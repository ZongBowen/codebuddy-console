---
title: 控制台接口约定
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-16"
source_of_truth: "../product/roles-and-permissions.md"
---

# 控制台接口约定

## 已实现接口

[M0-04](../../specs/m0/tasks.md#m0-04-接口契约和前端构建) 首次导出契约，`info.version` 为 `0.1.0`。已实现的端点见[接口参考](api-reference.md)和 [OpenAPI 定义](openapi.yaml)。该版本用于本地核对，尚未发布。

`GET /api/v1/health` 是公开的本地响应检查，无参数和请求体。成功返回 `200`，禁止缓存。三个字段都必填且不可为空值，`requestId` 每次重新生成。示例使用虚构 ID。

```json
{
  "data": {"status": "ok"},
  "meta": {},
  "requestId": "28b6bfef-9a28-4c92-86cf-707b92387121"
}
```

该接口无业务错误，不访问数据库或上游，也不提供 P7 接入诊断。其他方法如 POST 返回 405。页面只接受原请求直接返回的 `200` 和 `application/json`，允许带字符集参数。遇到重定向、超时、其他状态码或响应格式异常时提示重试，保留上次成功时间和请求 ID。服务启动检查另见[开发指南](../architecture/development.md#m0-01-本地启动)。

## 接口目录

以下业务端点均为设计草案，尚未开放。M0-04 新增的本地检查与目录中的方法和路径无重叠。

浏览器同源访问 `/api/v1`。下表省略前缀，权限编号见[权限矩阵](../product/roles-and-permissions.md)。本地 ID 由后端解析到企业内对象。外部 UUID 仅供识别和上游调用。时间为带时区的 ISO 8601，Credits 消耗以十进制字符串返回。

| 资源 | 方法与路径 | 使用约束 |
| --- | --- | --- |
| 认证 | `GET /auth/csrf`、`POST /auth/login`、`POST /auth/activate`、`POST /auth/password-reset-requests`、`POST /auth/reset-password` | 认证前限流，重置申请统一提示联系超管，激活与设置新密码均需有效令牌 |
| 本人 | `GET /me`、`POST /me/change-password`、`POST /auth/logout` | P1，资料返回能力与数据范围 |
| 成员 | `GET /members`、`GET /members/{id}`、`POST /members/sync` | P3，手动同步返回任务 ID |
| 账户 | `GET /accounts`、`POST /accounts`、`PATCH /accounts/{id}`、`POST /accounts/{id}/activation` | P4，创建必须指定有效成员、管理角色和登录邮箱，重发撤销旧链接 |
| 研发处 | `GET /departments`、`POST /departments`、`PATCH /departments/{id}`、`POST /department-assignments` | P3，调处传成员 ID、各自版本、目标处 ID 或空值和原因 |
| 周期与用量 | `GET /quota-cycles`、`POST /usage/queries`、`GET /usage/queries/{id}`、`GET /usage/queries/{id}/members` | P2，状态与结果共用查询 ID，按当前身份重新限制范围 |
| 研发处统计 | `GET /usage/queries/{id}/departments` | 具有企业范围的 P2 |
| 调额 | `POST /quota-previews`、`GET /quota-previews/{id}`、`POST /quota-operations` | P5，预览限本人，确认需要 `Idempotency-Key` |
| 复核 | `POST /quota-operations/{id}/reconcile`、`POST /quota-operations/{id}/resolve` | P5，前者只读核实，后者记录处置原因 |
| 结果与日志 | `GET /quota-operations/{id}`、`GET /jobs`、`GET /jobs/{id}`、`GET /audit-logs` | P6，返回授权范围内的脱敏结果 |
| 接入 | `GET /integration`、`POST /integration/test` | P7，显示配置版本、能力和最近成功时间 |

认证前后的会话要求见[身份认证](../security/authentication.md)。身份、权限与对象范围的检查顺序见[授权检查](../security/authorization.md)。

| 请求 | 请求内容与返回语义 |
| --- | --- |
| 登录与账户 | 使用本地登录邮箱和密码登录。`GET /accounts` 可按登录邮箱筛选。创建和换绑时必须显式提交 `email`，按[本地规则](../product/workflows/accounts.md#开通与邮箱)校验，仅允许[首版管理角色](../product/roles-and-permissions.md#权限矩阵)。激活与重置按[人工交付](../product/workflows/accounts.md#初始化和人工交付)提交令牌和新密码，不能改写邮箱。响应过滤规则见[敏感数据](../security/authentication.md#敏感数据) |
| 成员与研发处 | 成员列表按姓名或 UUID 筛选，目录不提供邮箱。调处允许空目标表示移出，冲突时返回需刷新的成员，见[调处与初始导入](../product/workflows/departments.md#调处与初始导入) |
| 周期与用量 | 周期选择器返回已观测的有效周期。查询状态、覆盖范围、分组与成员列表使用同一查询 ID。明细中的用量缺失允许为空，保留原因 |
| 额度与任务 | 预览按成员或研发处选人，展示逐人旧值和绝对目标值。确认返回操作 ID，由结果接口读取批次及成员结果。复核与人工结束的业务条件见[中断与复核](../product/workflows/quota-adjustment.md#中断与复核) |
| 接入与审计 | 连接测试返回脱敏诊断。任务和审计按时间、目标或请求 ID 检索。上游与本地请求 ID 分开保存 |

## 分页和错误

列表支持 `page`、`pageSize`、`sort`，默认从第 1 页起每页 20 条，建议上限 100。服务端校验排序字段并以 ID 作为稳定次序。错误返回 `error.code`、`error.message`、`error.retryable` 与本地 `requestId`。例如预览失效返回 `409 PREVIEW_EXPIRED`，客户端重新生成预览。其余约定为 `401` 会话无效、`403` 无权限、`404` 对象不存在、`422` 输入错误、`503` 依赖暂不可用。

成功响应使用 `data`、`meta` 和 `requestId`。拟议的预览过期响应如下。

```json
{
  "error": {
    "code": "PREVIEW_EXPIRED",
    "message": "预览已过期，请重新生成预览。",
    "retryable": false
  },
  "requestId": "req-example-42"
}
```

## 用量查询示例

创建用量查询时选择 `cycleId`，或同时传入 `startAt` 和 `endExclusive`，两种方式互斥。省略成员筛选时使用当前授权范围，显式空数组表示空集合。以下为 `POST /api/v1/usage/queries` 的示例。

```json
{
  "startAt": "2026-12-01T00:00:00+08:00",
  "endExclusive": "2026-12-06T00:00:00+08:00",
  "memberIds": [11, 12, 13, 14]
}
```

新查询返回 `202` 和查询 ID。前端退避轮询 `GET /api/v1/usage/queries/81`，终态或离开页面时停止。命中完整缓存可直接返回 `200`。以下为[四人对账样例](../product/workflows/usage.md#四人对账样例)的部分结果。

```json
{
  "data": {
    "queryId": 81, "status": "partial", "obtainedCredits": "12.75",
    "expectedCount": 4, "returnedCount": 3, "averageCredits": null,
    "missingMemberIds": [13]
  },
  "meta": {"observedAt": "2026-12-06T08:05:00+08:00"},
  "requestId": "req-example-81"
}
```

`averageCredits` 为 `null` 时页面显示“—”。此例缺少成员 13，不能把该成员视为零用量。状态判定见[查询与完整性](../product/workflows/usage.md#查询与完整性)。

## 调额示例

额度预览请求示例为 `{"memberIds":[11,12],"limitType":"limited","newLimit":5000,"reason":"项目周期调整"}`。确认使用 `POST /quota-operations`，请求体为 `{"previewId":42}`，用 `Idempotency-Key` 请求头传递本次操作的唯一幂等键，首次入队返回 `202` 和 `operationId`。服务端用企业、发起人和键定位重放，检查请求摘要。

同一幂等键的请求匹配、重复确认及占用冲突按[预览和确认](../product/workflows/quota-adjustment.md#预览和确认)处理。客户端重试同一确认时保留原请求体和幂等键。

## 生成与切换

[生成脚本](../../apps/server/scripts/contracts.py)从 FastAPI 路由和 Pydantic 模型导出 [OpenAPI](openapi.yaml)，生成[接口参考](api-reference.md)与[前端类型](../../apps/web/src/api/schema.d.ts)。执行方式见[契约和前端构建](../architecture/development.md#m0-04-契约和前端构建)。手写文档保留调用顺序、错误恢复、幂等语义和示例。参见 [FastAPI OpenAPI 生成机制](https://fastapi.tiangolo.com/how-to/extending-openapi/)。

新增端点时逐项比对草案中的方法、路径、字段、错误和权限。比对通过的端点移至已实现接口，链接到生成结果。尚无实现的端点继续标为提案。生成文件带来源说明，由生成脚本更新，禁止手改后再反向维护模型。

各端点在对应里程碑补齐必填项、字段类型、空值、权限和错误响应。标注首个生成版本与验证记录，见[A18](../quality/acceptance.md#r6)。

---

[返回文档首页](../README.md)
