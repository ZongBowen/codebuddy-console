---
title: CodeBuddy 上游接入与联调
status: proposed
owner: 接入维护者
last_reviewed: "2026-12-15"
source_of_truth: "https://www.codebuddy.cn/apiDocs/api.yaml"
---

# CodeBuddy 上游接入与联调

以下公开定义沿用 2026-12-12 的核对记录，来源为[官方入口](https://www.codebuddy.cn/apiDocs/index.html)加载的 [CodeBuddy OpenAPI 定义](https://www.codebuddy.cn/apiDocs/api.yaml)。下表区分公开定义与本项目的处理策略。目标企业尚未联调。

标准服务基址为 `https://api.copilot.tencent.com/api/v1`，下列路径均接在 `/enterprises/{enterpriseId}/openapi` 之后。服务端通过 Bearer 认证，企业 ID 与凭据配套。上游调用同时检查 HTTP 状态、业务 `code = 0` 和必需字段。保存脱敏错误与上游 `requestId`。

| 方法和路径 | 公开定义中的关键点 | 控制台处理 |
| --- | --- | --- |
| `GET /members` | 页码从 1 起，每页上限 200。邮箱可能为空 | 同步不带搜索条件，按 UUID 关联。按 `enabled` 判断启用状态 |
| `GET /usage/quota-cycle` | 返回当前周期，时间字段可能为空 | 保留原字段与观测时间，空周期时关闭依赖周期的调额入口 |
| `POST /usage/members/query` | 带时区的起止时间，返回 `totalUsed`、`cycleLimit`、无效 UUID 和分页 | 按 UUID 对账，识别无效、缺失和零用量。客户端授权状态与成员启用状态分别处理 |
| `POST /usage/members/limit-query` | 仅查询限量，姓名可为空，可返回最近操作人与时间 | 用于预览、写前复读和写后核实。企业版本明确不支持时才切换至已验证的汇总接口 |
| `POST /usage/members/quota/update` | `limitType` 为 `limited` 或 `unlimited`。有限值 `newLimit` 是 1 至 999999999 的整数 | 发绝对值、UUID 和当前 `cycleType`。不限量时省略数值。逐批记录 `affectedCount` |

## C1 成员读取与本地验证

2026-12-14 按[公开定义](https://www.codebuddy.cn/apiDocs/api.yaml)核对成员字段。目录同步通过[共用客户端](../../apps/server/app/integrations/codebuddy/client.py)只发送 `GET /members?pageNum=1&pageSize=200` 并逐页递增。校验 HTTP 200、整数业务码 0、`data.pageNum`、`pageSize`、`totalCount` 和 `items`。[成员模型](../../apps/server/app/integrations/codebuddy/members.py)逐项读取 UUID `userId`、`userName` 和布尔值 `enabled`。缺少邮箱或为空时保存空值。`joinedAt` 缺失或为 `null` 时保存空值，有值时要求带时区的 RFC 3339 字符串，转为 UTC 保存。数字、纯数字字符串、无时区时间等无效字段会中止发布。

M0-02 的初读遇到超时、429 或 5xx 时，丢弃本轮并从首页最多重试一次。超时或缺少 `Retry-After` 时默认等待 1 秒。收到该响应头时按提示等待，值为空、无法解析或超过本地 30 秒预算时直接结束。本轮已进入复查时，任何失败均暂缓发布。只记录错误分类和格式有效的 `requestId`。

[模拟样例与结果](../../specs/m0/tasks.md#m0-02-只读成员同步)覆盖同名、空邮箱、禁用、换人、重新加入及分页失败。目标企业的返回格式、翻页稳定性和复查效果仍待 C1 联调。

## 周期边界

2026-12-15 按[公开定义](https://www.codebuddy.cn/apiDocs/api.yaml)核对 C2–C4 只读字段。`cycleMode` 为 `default` 时按订阅生效日切分，为 `natural_month` 时按自然月切分。`cycleType` 只表示限量档位。`cycleEnd` 包含最后一秒，`nextCycleStart` 为下一秒，内部区间使用 `[cycleStart, nextCycleStart)`。

[周期映射](../../apps/server/app/integrations/codebuddy/usage.py)保留原始字段，另按 UTC 比较时间。三个时间字段均为空串时没有可用周期，仍可自定义查询。部分为空、缺少时区、区间倒置或末秒不相邻时报告异常，暂停依赖周期的操作。

### C2 时间假设

以下仅用于 [M0-03 模拟验证](../../specs/m0/tasks.md#m0-03-周期用量和限额读取)。接入维护者在 M0-05 核对目标企业的精度、时区、累计截点和终点含义后再选用转换规则。

- 模拟按整秒读取，起点包含。查询开始时固定排他终点，最晚到当前整秒的起点，跨批、翻页和重试共用，尚未开始的窗口不发送。请求用带 UTC 偏移量的时间。
- 汇总查询的 `endTime` 语义待联调。调用方显式选择 `end_inclusive`。若包含终点，传排他终点减一秒。若排除终点，直接传排他终点。周期接口的末秒定义不能直接确定汇总接口的规则。

## 批量策略

两个查询接口的 `pageSize` 上限均为 500。客户端建议初始每批读取 500 个 UUID、写入 20 个 UUID，实际批量按联调结果配置。公开定义中调额的 20 个限制针对 `userNames`。UUID 分批后仍须处理完整分页，`totalCount` 按有效用户数核对，另对无效名单和未返回成员对账。

[M0-03 读取服务](../../apps/server/app/usage/reader.py)按 `userIds` 去重分批，空集合不请求。每批从第 1 页起核对页号、页大小、总数和 UUID。`invalidUserIds` 跨页去重，目标中另有未返回者单列。截断页保留已核实的成员并记录失败页。页号或页大小错误、总数漂移、批外 UUID 或重复时停止本批。即使分页参数异常，也先撤回本批前页中已发现冲突的用量和限额。每批记录采样起止、各页最终请求 ID 和脱敏错误。

C3 只认非负 JSON 数值，直接按十进制解析 `totalUsed`。缺字段、空值、超出上游 `double` 指数范围的值均不计入覆盖人数。合计与人均按实际数位扩展精度，显示时再按[精度约定](../data/schema.md#时间与精度)统一舍入。仅依靠已知 UUID 无法验证[历史覆盖](../product/workflows/usage.md#历史覆盖与补查)，上游可查起点及离职成员可用性待企业联调。

## 限额字段和异常处理

明确返回的 `cycleLimit: null` 表示不限量。旧版本的 `-1` 需联调确认后兼容。字段缺失或其他异常值标为未知。只读请求遇到限流、超时或服务端错误时有限退避，存在 `Retry-After` 时遵循服务提示。认证失败报告接入异常，参数错误直接定位输入。写入结果不明时走[中断与复核](../product/workflows/quota-adjustment.md#中断与复核)。

C4 两个查询均按成员 UUID 识别，允许姓名为空。模拟按可设置范围将 1 至 999999999 的整数识别为有限值，忽略显示文本。限额查询保留上游最近操作人和操作时间，失败时不自动切换读取路径。

C2–C4 的单次读取遇到超时、429 或 5xx 最多重试一次，沿用 C1 的等待预算。401、403 或仍未恢复的 429、5xx 会停止本次查询的后续批次。429 或 5xx 后重试若遇到超时、业务码或响应字段异常，仍停止后续批次，记录最后一次错误及可用的请求 ID。[模拟测试](../../apps/server/tests/test_usage.py)只允许周期 GET 和两种成员查询 POST。

## 企业联调记录

每项由接入维护者记录。公开定义的核对日期不代表目标企业验证日期。

| 编号 | 核实方法 | 记录结果 | 阶段 | 状态 |
| --- | --- | --- | --- | --- |
| C1 成员 | 多页、同名、缺邮箱、禁用、离开企业各取样本。用模拟服务补测跨页换人但总数不变 | 企业版本、身份字段、计数、分页与[全量比对](../product/workflows/accounts.md#企业成员目录)结果 | M0 | 待联调 |
| C2 时间 | 用边界事件比较相邻窗口之和与合并查询，覆盖周期末秒和未来终点 | 时区、时间精度、终点规则、实际累计截点、空周期响应 | M0 | 待联调 |
| C3 用量 | 查询历史、无用量、无效 UUID、离职成员与跨页集合 | 覆盖起点、无效与缺失的区别、读批量和分页行为 | M0 | 待联调 |
| C4 限额 | 比较两种读接口，检查不限量、操作人和空字段 | 支持的读取路径、空值含义、回查所需等待时间 | M0 只读、M3 复验 | 待联调 |
| C5 写入 | 先用模拟服务验证异常。企业写入联调仅针对已获授权的测试成员，记录原值并核实成员限额数值恢复 | 批量、返回计数、回查延迟、上下游请求 ID 和成员限额恢复结果 | M3 | 待联调 |

未验证的差异保留为待验证状态，按企业版本选择适配规则。

逐次追加记录，保留各版本差异。

| 记录内容 | 填写要求 |
| --- | --- |
| 定位 | C 编号、日期、验证人、企业环境标识、接口与配置版本 |
| 证据 | 脱敏请求与响应样本、预期和实际差别、请求 ID、回归测试位置和结果 |
| 结论 | 已验证、待复验或不支持，受影响功能与适配规则。C5 另记原值、回查和恢复证据 |

[配置变更](../operations/configuration.md#接入配置变更)后按影响范围重跑。关联[成员同步](../product/workflows/accounts.md)、[用量与看板](../product/workflows/usage.md)、[额度调整](../product/workflows/quota-adjustment.md)和[测试策略](../quality/test-strategy.md)。

---

[返回文档首页](../README.md)
