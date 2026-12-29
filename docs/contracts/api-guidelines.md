---
title: 控制台接口约定
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-29"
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

### 账户接口

[M1-02](../../specs/m1/tasks.md#m1-02-登录与停用) 在本地契约 `0.1.0` 中加入下列接口。此处及草案省略 `/api/v1` 前缀。请求和响应以[生成定义](openapi.yaml)为准。未启用[企业配置](../operations/configuration.md#部署输入)时返回 503。写请求携带同源 Origin、会话 Cookie 和 `X-CSRF-Token`，触发限流返回 429。所有响应禁止缓存。

| 资源 | 方法与路径 | 使用约束 |
| --- | --- | --- |
| 认证 | `GET /auth/csrf`、`POST /auth/login`、`POST /auth/password-reset-requests` | 登录轮换会话和 CSRF。重置申请只校验本地会话和请求防护，统一提示联系超管 |
| 链接 | `POST /auth/link`、`POST /auth/activate`、`POST /auth/reset-password` | 先提交 `purpose` 与 `token` 查看绑定邮箱，激活或重置只提交 `token` 和 `password`，成功后同时退出当前浏览器原登录会话 |
| 本人 | `GET /me`、`POST /me/change-password`、`POST /auth/logout` | P1，改密提交 `currentPassword` 与 `password`。退出直接撤销本地会话，目录过期时也不触发同步 |
| 成员 | `GET /members`、`POST /members/sync` | P3，`q` 匹配姓名或 UUID。仅超管可手动同步，等待完整发布后返回轮次 ID |
| 账户 | `GET /accounts`、`POST /accounts`、`PATCH /accounts/{id}` | P4，按 `email` 检索。开通提交 `memberId`、`role`、`email`，成员 ID 只接受正整数，拒绝布尔值、浮点数及字符串。修改只提交其中一项操作，换绑用 `email`，改角色用 `role`，一般停用或恢复用 `action` 指定 `disable` 或 `restore`，调处撤权后须显式重新授权 |
| 人工交付 | `POST /accounts/{id}/activation`、`POST /accounts/{id}/reset` | P4，提交核验时的 `email` 和 `version`。与账户当前值不符时返回 `409 ACCOUNT_CHANGED`，刷新列表后重新核验。成功后只返回一次链接，重发撤销旧链接 |

列表的 `sort` 可选 `id` 或 `name`，`meta.total` 表示匹配总数，`meta.sampledAt` 表示本页所用完整目录的采样时间。账户行的 `version` 随换绑、角色和资格等变更递增。部署端初始化与恢复独立执行。

### 研发处接口

2026-12-18 按 [M1-03 变更](../../specs/m1/tasks.md#m1-03-变更管理员按研发处只读) 拆分 P3 读取与写入，见[接口参考](api-reference.md)。

- `GET /me` 返回 `capabilities`、`scope` 和 `canManageDepartments`。超管为 `enterprise`，可维护组织。管理员为 `department`，返回本人所在处的 `departmentId` 与 `departmentName`，仅有 P1、P2、P3 读取。待分配管理员为 `none`，仅有 P1，调用业务接口返回 403。企业或无业务范围时处 ID 和名称为空。
- `GET /members`、`GET /departments` 先按[当前可见研发处](../security/authorization.md#研发处范围检查)限定结果。管理员的 `meta.total` 与 `memberCount` 只统计本处，省略企业级 `meta.unassignedCount`。姓名或 UUID 未匹配本处时返回空列表。管理员指定其他处、不存在的处或待分配均返回相同的 404。包含归档筛选也只能查看本处。
- 管理员调用 `POST /members/sync`、`POST /departments`、`PATCH /departments/{id}` 和 `POST /department-assignments` 均返回 403。拒绝请求不触发同步或变更组织。
- 管理员离开原处后旧会话返回 401，旧链接失效。P4 账户列表中该行 `role` 为空、`status` 为 `disabled`。普通恢复不可用。超管核对 `GET /accounts` 返回的当前归属 `departmentId`、`departmentName`，向 `PATCH /accounts/{id}` 提交 `{"action":"grant_admin","version":3,"memberVersion":5}` 重新授权。账户版本和成员版本均必填，任一变化返回 `409 ACCOUNT_CHANGED`，须刷新后重新核验。成功后保留原邮箱和成员绑定，须重新交付激活链接。

[M1-03](../../specs/m1/tasks.md#m1-03-研发处与调处) 在本地契约 `0.1.0` 接入以下 P3 接口。沿用[账户接口](#账户接口)的会话、来源、CSRF 和分页规则。请求体中的 ID 和版本只接受正整数，调出时目标传空值。

| 方法与路径 | 请求及结果 |
| --- | --- |
| `GET /departments` | 默认显示未归档研发处，`includeArchived=true` 包含已归档项。每处返回 `memberCount`，仅超管响应中的 `meta.unassignedCount` 给出待分配人数。人数均按在册统计 |
| `POST /departments` | 提交 `name`，去掉首尾空白后 1–80 个字符。成功返回 ID，规范名冲突返回 `409 DUPLICATE_DEPARTMENT` |
| `PATCH /departments/{id}` | 提交 `name` 重命名，或单独提交 `{"action":"archive"}` 归档。仍有在册人员返回 `409 DEPARTMENT_OCCUPIED`。已归档的处不能修改或接收成员 |
| `GET /members` | 新增 `version`、`departmentId` 和 `departmentName`。待分配时后两者为空。调处选人使用 `presentOnly=true`，超管可选 `departmentId` 或 `unassigned=true` 其一筛选。`isDepartmentAdmin` 仅供超管预览降权，管理员读取时为空 |
| `POST /department-assignments` | 提交不重复的成员及预览版本、目标处和 1–500 字的原因。成功返回 `changedCount`，同处成员也校验版本，归属不变时不递增版本 |

超管预览时，选中的管理员有原处且目标处与原处不同时会失去权限。页面随提交发送 `expectedDemotions`，无人降权时传空数组。服务端始终按事务内身份和原处判断，传入名单与实际不一致时拒绝整批。未传此可选字段时仍执行降权。例如一起调到 3 号研发处时仅成员 11 会失去角色，移出时显式传 `"departmentId": null`。

```json
{
  "departmentId": 3,
  "expectedDemotions": [11],
  "members": [{"memberId": 11, "version": 1}, {"memberId": 12, "version": 4}],
  "reason": "项目分工"
}
```

版本冲突、降权名单变化或成员已离开时返回 `409 MEMBER_CHANGED`，`error.memberIds` 列出本批需要复核的成员。保留原选择和原因，刷新后由操作者重新核对。目标已归档返回 `409 DEPARTMENT_ARCHIVED`，跨企业或不存在的对象返回 404。整批均未写入。

### 用量查询范围

[M2-01](../../specs/m2/tasks.md#m2-01-时间与人员范围) 已接入下列 P2 接口，沿用账户接口的会话与写请求防护。成功返回 `200`，响应禁止缓存。这些接口的 `meta.sampledAt` 是本次鉴权所用完整目录的采样时间，供工作区更新最近同步时间。重开或翻页时该值可更新，`data` 仍取原查询的时间和名单。[M2-02](../../specs/m2/tasks.md#m2-02-完整性与访问控制) 在同一查询 ID 下返回[采集状态和结果](#用量查询示例)。

| 方法与路径 | 请求及结果 |
| --- | --- |
| `GET /quota-cycles` | 读取上游当前周期，返回 `currentId` 和本企业已观测的有效 `cycles`。状态 `available` 表示本次取得有效周期，`no_subscription`、`invalid`、`unavailable` 分别表示无订阅、边界异常和读取失败，此时当前 ID 为空 |
| `POST /usage/queries` | 传 `cycleId` 或同时传 `startAt` 与 `endExclusive`。可用 `departmentId` 或 `unassigned=true` 缩小范围。`memberIds` 省略时取范围内全部人员，空数组不选人。校验后单独保存原始成员筛选，结果仅返回实际纳入者。返回新 ID、请求区间、实际排他终点 `actualEndExclusive`、原始创建时刻 `createdAt`、时区、确认时间、总人数及首屏目标 |
| `GET /usage/queries/{id}` | 返回同一份范围，`targets` 支持 `page`、`pageSize` 和 `sort`。显示名、UUID、在册状态、加入时间未知标记和归属均取创建时的值。每次访问先复核原始显式选择和全部目标的当前权限，即使成员已被时间筛选排除 |

无业务范围的管理员返回 403。越界对象、混合越界名单或不可访问的查询与不存在的对象一样返回 404。自定义端点格式或分钟对齐错误返回 `422 INVALID_MINUTE`，倒置或相同端点返回 `422 INVALID_WINDOW`。截断后无完整分钟返回 `422 NO_COMPLETE_MINUTE`，不保存查询。

### 看板与成员下钻

[M2-03](../../specs/m2/tasks.md#m2-03-看板与下钻) 的入口均受 P2 保护，沿用上面的会话、写请求防护和 `meta.sampledAt`。每次访问先复核原始选择与全部目标。查询不存在、越界或指定的成员不在快照中统一返回 `404 NOT_FOUND`。未完成或失败的查询不能读取统计和明细。

| 方法与路径 | 请求及结果 |
| --- | --- |
| `POST /usage/queries/{id}/refresh` | 无需请求体。刷新或失败重查都用原始筛选和请求区间创建新 ID，重新判断权限、归属与完整分钟截点。选择已记录的周期时沿用其 ID。超管刷新管理员的查询仍限定原研发处 |
| `GET /usage/queries/{id}/departments` | 仅企业范围的 P2，其他管理员返回 403。按原归属返回各组人数、正消耗人数、总量与人均，待分配组的 ID、名称均为 `null` |
| `GET /usage/queries/{id}/members` | 可传 `departmentId` 或 `unassigned=true` 下钻。返回所选范围的整份 `summary` 和当前页 `members`。按用量降序、同额按成员 ID 升序，支持 `page`、`pageSize`，默认每页 20 人，最多 100 人 |
| `GET /usage/queries/{id}/members/{memberId}` | `member` 取成功快照。另读当前限额，返回 `limitKind`、`currentLimit` 与限额观测时间 `observedAt`。不返回调额记录、操作人或原因 |

`summary` 中 `memberCount` 为纳入人数，`activeCount` 仅统计原值大于零的人。`totalUsed` 为 8 位小数字符串，`averageUsed` 为两位小数字符串，空名单时为 `null`。分组与排行均在显示舍入前计算。例如四人样例下钻甲处后，合计为 `"12.50000000"`，纳入 2 人，1 人有消耗，人均 `"6.25"`。

`limitKind` 区分 `limited`、`unlimited`、`unknown` 和 `departed`。只有确认查询与观测属于同一当前周期且限额为正数时，才返回百分数 `utilizationPercent` 和可为负的 `remaining`。无法核实时不替换原用量，也不将限额补为零。

### 调额预览与确认

[M3-01](../../specs/m3/tasks.md#m3-01-预览与确认) 在本地契约 `0.1.0` 接入三个 P5 端点。沿用[账户接口](#账户接口)的会话、写请求防护和禁止缓存规则。未登录返回 401，管理员返回 403，其他超管的预览与不存在的预览均返回 404。

| 方法与路径 | 请求及结果 |
| --- | --- |
| `POST /quota-previews` | 传非空且不重复的 `memberIds` 或一个 `departmentId`，ID 均为正整数。去除首尾空白后 `reason` 为 1–500 字，含 NUL 返回 422。有限额度传 `limitType: "limited"` 和整数 `newLimit`（1–999999999），不限量传 `limitType: "unlimited"` 并省略数值。成功返回 200 和预览 `id` |
| `GET /quota-previews/{id}` | 200 返回本人原预览、`expiresAt`、`readyCount`、`canConfirm` 和逐人 `items`。已确认时 `operationId` 指向原任务。重开不重新读取限额，不延长有效期 |
| `POST /quota-operations` | 首次提交 `previewId`、布尔值 `execute: true` 和单个 `Idempotency-Key` 请求头（1–128 个可见 ASCII 字符，不含空格）。首次入队与同键重放均返回 202，包含 `operationId`、`status`、`confirmedAt` 和 `queueDeadline`。入队不代表已发送或已调整 |

`writeEnabled` 表示部署端和预览生成时均已开放写入。为 `false` 时 `canConfirm` 也为 `false`。首次确认时，停写返回 `409 QUOTA_WRITE_DISABLED`，旧版或只读预览返回 `409 READ_ONLY_PREVIEW`。在预览取数开始后，若待调整成员被人工结束，拒绝生成或确认旧预览并返回 `409 TARGET_RESOLVED`。均需在开放写入后重新预览。已确认的同键请求仍返回原任务。

首次确认必须显式声明向上游执行调额。缺少 `execute` 或传 `false` 返回 `409 EXECUTION_REQUIRED`，提示刷新页面后重新预览并确认。字符串、数字及空值返回 422。执行声明不替代 P5、预览归属或部署开关。重放先按企业、发起人、幂等键与预览 ID 检查，沿用原来只包含 `previewId` 的请求摘要。旧页面省略声明时只能取回已有回执，不能创建任务。

逐人 `oldLimitType` 区分有限、不限量和未知。仅原值和目标均有限时计算 `difference`，其余为空。上游当前周期累计 `totalUsed` 为十进制字符串，未知为空，供预览参考。仅 `ready` 项进入任务，`unchanged`、`invalid`、`unknown` 分别表示同值、无效成员和未知原限额。

预览时无当前周期或读取期间跨期返回 409，周期或限额分页读取失败返回 503。首次确认会重读周期，读取失败返回 `503 CYCLE_UNAVAILABLE`，可用原键重试。订阅取消或周期变化返回 `409 CYCLE_CHANGED`，重开原预览时 `canConfirm` 为 `false`，恢复原周期或换键也不能再次确认。初选已归档处返回 404，预览后归档、名单或目标版本变化返回 `409 MEMBER_CHANGED`。周期、配置或名单发生变化后须重新预览。

其余确认冲突均返回 409。空执行清单为 `NO_TARGETS`，同键异请求为 `IDEMPOTENCY_CONFLICT`，同预览换键为 `PREVIEW_CONSUMED`。`TARGET_OCCUPIED` 的 `error.memberIds` 给出冲突成员，整批未入队。若本次请求还处理了旧任务超时，可按错误响应的 `requestId` 查找已提交的超时审计。重试规则见[调额示例](#调额示例)。

### 调额执行与复核

[M3-02](../../specs/m3/tasks.md#m3-02-执行与复核) 在本地契约 `0.1.0` 增加以下入口。确认返回后按 `operationId` 轮询。离开页面不取消任务。

| 方法与路径 | 请求及结果 |
| --- | --- |
| `GET /members/{id}` | P2。返回可见成员的姓名、UUID、当前归属、`limitKind`、`currentLimit` 和本次 `observedAt`。离开、未知和不限量时数值为空。无上游操作信息 |
| `GET /jobs`、`GET /members/{id}/quota-history` | P6。本企业调额任务和指定执行成员的任务历史。预览跳过的人员只见于任务详情 |
| `GET /quota-operations/{id}`、`GET /jobs/{id}` | P6。同一份调额详情，含发起人、原因、周期、逐人结果、发送批次与审计。没有本企业任务时返回 404 |
| `GET /quota-operations/{id}/batches`、`GET /audit-logs` | P6。前者返回该任务各批次的发送意图、响应和回查进度。后者分页返回调额审计 |
| `POST /quota-operations/{id}/reconcile` | P5。无需请求体，为仍占用的成员安排一次只读回查。返回 200 和更新后的详情，继续按原任务 ID 轮询 |
| `POST /quota-operations/{id}/resolve` | P5。提交 `executionStopped: true`，以及各 1–500 字的 `evidence`、`risk` 和 `reason`。返回 200 和已结束的详情。缺少确认或材料返回 422 |

任务和审计列表支持 `operationId`、`memberId`、`requestId`、`page`、`pageSize` 及 `sort=newest|oldest`，默认按 ID 倒序。成员历史以路径中的成员为准。预览审计没有任务 ID，按预览引用关联任务和执行成员，组合指定正确的请求 ID、任务与成员也能命中。可按本地请求 ID、确认周期请求 ID 或执行时的上游请求 ID 检索。

`queued`、`running` 和 `verifying` 表示仍在处理。仅 `needs_review` 允许复核和人工结束，其余状态返回 `409 NOT_IN_REVIEW`。逐人 `verified` 表示实际观测达到目标，`resolved` 表示人工结束且未核实。批次 `affectedCount` 为空表示未取得有效成功响应。原值冲突和未发送原因随逐人结果返回。每次写前、回查的观测见 `audit[].evidence.observations`。

### 企业接入诊断

[M3-04](../../specs/m3/tasks.md#m3-04-发布与恢复) 在本地契约 `0.1.0` 增加两个 P7 入口，均只允许超管。使用当前服务配置，不接受查询参数或请求体，响应禁止缓存。示例中的时间和配置为虚构值。

| 方法与路径 | 成功时的 `data` 示例 | 含义 |
| --- | --- | --- |
| [GET /integration](api-reference.md#查看企业接入状态) | `{"integrationVersion":"demo-2","readProfile":"default","quotaWriteEnabled":false,"lastSyncAt":"2026-12-28T01:30:00.000000+00:00"}` | 最近完整目录的采样时间独立于连接测试。写入开关表示部署配置，不保证上游写入可用 |
| [POST /integration/test](api-reference.md#测试企业只读连接) | `{"integrationVersion":"demo-2","checkedAt":"2026-12-28T01:31:00.000000+00:00"}` | 按写请求校验 Origin 和 CSRF，仅读取并校验 C1 首页，不发布目录。返回探测发起时的服务端接入版本和本地完成时间 |

无有效会话返回 401，管理员或来源校验失败返回 403，多余参数返回 422。目录过期时先按[资格检查](../security/authentication.md#登录与会话)完整同步，失败返回 503 `DIRECTORY_UNAVAILABLE`。探测失败且权限复核通过时返回 503 `CONNECTION_FAILED`，响应顶层的 `integrationVersion` 为实际探测版本，`requestId` 与[脱敏日志](../operations/incident-runbook.md#接入和调度恢复)一致。其余失败仍用通用错误结构，不返回配置。没有配置企业文件时返回 503 `NOT_CONFIGURED`。公开的 [health](#已实现接口) 仅检查本地服务。

## 接口目录

手动同步的异步任务模式仍是草案。浏览器同源访问，权限见[权限矩阵](../product/roles-and-permissions.md)。本地 ID 由后端解析到企业内对象，外部 UUID 供识别和上游调用。时间为带时区的 ISO 8601，Credits 消耗以十进制字符串返回。

认证前后的会话要求见[身份认证](../security/authentication.md)。身份、权限与对象范围的检查顺序见[授权检查](../security/authorization.md)。

| 请求 | 请求内容与返回语义 |
| --- | --- |
| 成员与研发处 | 成员列表按姓名或 UUID 筛选，目录不提供邮箱。调处允许空目标表示移出，冲突时返回需刷新的成员，见[调处与初始导入](../product/workflows/departments.md#调处与初始导入) |
| 周期与用量 | 周期选择器返回已观测的有效周期。查询状态、汇总、分组与成员列表使用同一查询 ID。只有 `complete` 可返回统计或明细，每条明细的用量必填。失败后只可发起新的完整查询 |
| 额度与任务 | 预览按成员或研发处选人，展示逐人旧值和绝对目标值。确认返回操作 ID，由结果接口读取批次及成员结果。复核与人工结束的业务条件见[中断与复核](../product/workflows/quota-adjustment.md#中断与复核) |
| 接入与审计 | 连接测试返回脱敏诊断。任务和审计按时间、目标或请求 ID 检索。上游与本地请求 ID 分开保存 |

## 分页和错误

列表支持 `page`、`pageSize`、`sort`，默认从第 1 页起每页 20 条，建议上限 100。服务端校验排序字段并以 ID 作为稳定次序。错误返回 `error.code`、`error.message`、`error.retryable` 与本地 `requestId`。例如预览失效返回 `409 PREVIEW_EXPIRED`，客户端重新生成预览。其余约定为 `401` 会话无效、`403` 无权限、`404` 对象不存在、`422` 输入错误、`503` 依赖暂不可用。

成功响应使用 `data`、`meta` 和 `requestId`。预览过期响应示例如下。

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

创建用量查询时选择 `cycleId`，或同时传入 `startAt` 和 `endExclusive`，两种方式互斥。自定义起止须带时区且对齐整分钟，拒绝非零秒或非零小数秒。按[完整分钟规则](../product/workflows/usage.md#时间和人员范围)截断后若没有可统计的分钟，直接提示，不创建任务。省略成员筛选时使用当前授权范围，显式空数组表示空集合。以下为 `POST /api/v1/usage/queries` 的示例。

```json
{
  "startAt": "2026-12-01T00:00:00+08:00",
  "endExclusive": "2026-12-06T00:00:00+08:00",
  "memberIds": [11, 12, 13, 14]
}
```

周期和自定义查询都按[成员与自然日](../product/workflows/usage.md#本地读取与刷新)确定数据来源。创建和重开均沿用 HTTP `200`。调用方读取 `data.id` 和 `data.status` 判断本次进度，每次访问均复核 P2。

| 状态 | 返回内容与操作 |
| --- | --- |
| `scope_only` | 未启用明细采集时的非空名单及迁移前的范围快照。只显示名单，不轮询 |
| `queued`、`running` | E1 需要远程读数时先返回 ID 和冻结名单。前端按当前页退避轮询 `GET /api/v1/usage/queries/81`，终态、请求失败或离开页面时停止。可按原 ID 重开 |
| `complete` | `report` 包含本次汇总及逐人用量。空名单直接完成，采集时间为空。启用 E1 且全量命中本地覆盖时也直接完成。混合取数的 `collectedStart`、`collectedEnd` 覆盖复用数据和远程读数的采样时间 |
| `failed` | 显示脱敏的 `failureReason`，本次无报表和采集时间。按当前筛选重新提交创建新 ID，复用已提交的整日数据 |

成功时 `report` 按 `UsageReport` 返回 `totalUsed`、`memberCount` 和整份 `members`。每条 `MemberUsage` 只含 `memberId`、`userId`、`name`、`departmentId`、`departmentName`、`totalUsed`。用量为固定 8 位小数的字符串，姓名和研发处取自查询创建时的本地名单。分页只作用于 `targets`。即使越界成员不在当前页，也会拒绝整份响应。

以下截取一次精度异常时的 `data` 字段。其余范围和名单字段见[生成定义](openapi.yaml)。

```json
{
  "id": 81,
  "status": "failed",
  "failureReason": "用量精度异常",
  "collectedStart": null,
  "collectedEnd": null,
  "report": null
}
```

重查时重新核对权限和归属，缺失与未确认部分重新读取，不提供按失败成员补查的接口。刷新和下钻使用[同一组查询子资源](#看板与成员下钻)。状态判定见[查询与完整性](../product/workflows/usage.md#查询与完整性)。

## 调额示例

额度预览请求示例为 `{"memberIds":[11,12],"limitType":"limited","newLimit":5000,"reason":"项目周期调整"}`。确认使用 `POST /quota-operations`，首次确认请求体为 `{"previewId":42,"execute":true}`，用 `Idempotency-Key` 请求头传递本次操作的唯一幂等键，首次入队返回 `202` 和 `operationId`。服务端用企业、发起人和键定位重放，检查请求摘要。

同一幂等键的请求匹配、重复确认及占用冲突按[预览和确认](../product/workflows/quota-adjustment.md#预览和确认)处理。客户端重试同一确认时保留原请求体和幂等键。

任务[排队超时](../product/workflows/quota-adjustment.md#执行时限)后，同键同请求仍返回原任务及 `status: "expired"`，所有目标均未发送。继续调额需用新预览和新幂等键确认。旧版仅确认本地入队的任务也返回 `expired`，其审计事件为 `reconfirm_required`。按[结果接口](#调额执行与复核)读取原任务。

## 生成与切换

[生成脚本](../../apps/server/scripts/contracts.py)从 FastAPI 路由和 Pydantic 模型导出 [OpenAPI](openapi.yaml)，生成[接口参考](api-reference.md)与[前端类型](../../apps/web/src/api/schema.d.ts)。执行方式见[契约和前端构建](../architecture/development.md#m0-04-契约和前端构建)。手写文档保留调用顺序、错误恢复、幂等语义和示例。参见 [FastAPI OpenAPI 生成机制](https://fastapi.tiangolo.com/how-to/extending-openapi/)。

新增端点时逐项比对草案中的方法、路径、字段、错误和权限。比对通过的端点移至已实现接口，链接到生成结果。尚无实现的端点继续标为提案。生成文件带来源说明，由生成脚本更新，禁止手改后再反向维护模型。

各端点在对应里程碑补齐必填项、字段类型、空值、权限和错误响应。标注首个生成版本与验证记录，见[A18](../quality/acceptance.md#r6)。

---

[返回文档首页](../README.md)
