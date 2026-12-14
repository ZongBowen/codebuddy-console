---
title: CodeBuddy 上游接入与联调
status: proposed
owner: 接入维护者
last_reviewed: "2026-12-14"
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

## 周期边界

`cycleMode` 区分订阅切分与自然月，`cycleType` 表示限量档位。当前定义中 `cycleEnd` 包含最后一秒，`nextCycleStart` 为下一秒，内部区间使用 `[cycleStart, nextCycleStart)`。字段关系异常时暂停依赖周期的操作并提示核对。汇总接口的 `endTime` 包含关系单独联调，根据结果决定是否转换排他终点。

## 批量策略

两个查询接口的 `pageSize` 上限均为 500。客户端建议初始每批读取 500 个 UUID、写入 20 个 UUID，实际批量按联调结果配置。公开定义中调额的 20 个限制针对 `userNames`。UUID 分批后仍须处理完整分页，`totalCount` 按有效用户数核对，另对无效名单和未返回成员对账。

## 限额字段和异常处理

明确返回的 `cycleLimit: null` 表示不限量。旧版本的 `-1` 需联调确认后兼容。字段缺失或其他异常值标为未知。只读请求遇到限流、超时或服务端错误时有限退避，存在 `Retry-After` 时遵循服务提示。认证失败报告接入异常，参数错误直接定位输入。写入结果不明时走[中断与复核](../product/workflows/quota-adjustment.md#中断与复核)。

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
