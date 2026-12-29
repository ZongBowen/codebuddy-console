---
title: CodeBuddy 内部控制台文档
status: accepted
owner: 项目维护者
last_reviewed: "2026-12-29"
source_of_truth: "req-original.md"
---

# CodeBuddy 内部控制台文档

首版供超级管理员和少数管理员使用。超级管理员维护组织、核对全员用量并调整成员限额。管理员只能查看[本人所在研发处的数据](product/roles-and-permissions.md#管理员数据范围)。成员无需开通登录账户即可参与统计。[原始需求](req-original.md)保留原文。

项目采用规格驱动开发（SDD）。`docs/` 维护跨版本的业务规则、技术约束和验证记录，[规格索引](../specs/README.md)按里程碑和变更组织交付内容。各文档的评审状态见文件开头的 `status` 字段。

- [首版范围与 M0–M3 交付计划](product/scope.md)列出 R1–R6、后续版本及待确认事项。
- 首次开发从 [M0 规格](../specs/m0/spec.md)了解通过条件，按[技术设计](../specs/m0/design.md)和[任务清单](../specs/m0/tasks.md)实施。使用 Codex 时遵循[仓库开发指引](../AGENTS.md)。
- [开发指南](architecture/development.md#依赖管理)记录工具链和 TypeScript 兼容方案，[部署说明](operations/deployment.md)记录 Linux、systemd 与 uv 的职责。
- [C1–C4 只读联调](contracts/codebuddy-integration.md#e1-只读联调)记录 E1 的实测差异和缺口。[C4 限额读取复验](contracts/codebuddy-integration.md#e1-m3-03-限额读取)中两路限额逐人一致，未取得显式 `null` 样本。
- [M3-03](../specs/m3/tasks.md#m3-03-企业联调)已完成 [C5 写入、C4 写后回查与原值恢复](contracts/codebuddy-integration.md#e1-m3-03-写入与恢复)。[六人复验](contracts/codebuddy-integration.md#e1-m3-03-六人复验)覆盖每批 1–3 人的有限值写入，6 人均已恢复原值。更大批量、不限量写入、断连和延迟可见仅有模拟证据。
- [M3-04 发布前核对](quality/acceptance.md#m3-04-发布前核对)汇总各阶段证据，区分[本地演练](architecture/development.md#m3-04-发布与恢复)和[目标机发布](operations/deployment.md#发布)。
- [A01–A20 验收清单](quality/acceptance.md)中 A19 已延期，其余待验证。确认已发布行为时同时查阅[版本记录](product/scope.md#版本记录)。

## 按任务查找

| 想解决的问题 | 阅读顺序 |
| --- | --- |
| 如何提出变更、拆分任务并记录进度 | [SDD 工作流程](../specs/README.md#工作流程) → [开发检查表](architecture/development.md#同一次变更需要检查什么) → [验收记录](quality/acceptance.md) |
| 登录邮箱由谁指定，成员离开后如何处理 | [账户与成员同步](product/workflows/accounts.md) → [身份认证](security/authentication.md) → [A01–A04](quality/acceptance.md#r1) |
| 管理员能做什么，服务端和测试在哪里检查 | [P1–P7 权限矩阵](product/roles-and-permissions.md) → [授权与数据范围](security/authorization.md) → [权限回归](quality/test-strategy.md#权限回归) |
| 调处后如何看历史用量和看板 | [研发处与调处](product/workflows/departments.md) → [时间和人员范围](product/workflows/usage.md#时间和人员范围) → [四人对账样例](product/workflows/usage.md#四人对账样例) |
| 超时或重启后能否再次调额 | [额度调整](product/workflows/quota-adjustment.md) → [后台任务](architecture/runtime-flows.md) → [故障处置](operations/incident-runbook.md) |
| 腾讯接口如何翻页，页面需要哪些字段 | [上游接入](contracts/codebuddy-integration.md) → [控制台接口](contracts/api-guidelines.md) → [页面与交互](product/pages.md) |
| 如何升级和处置故障 | [部署与发布](operations/deployment.md) → [故障处置](operations/incident-runbook.md) → [A18、A20](quality/acceptance.md#r6) |

## 分册索引

| 类别 | 维护内容与入口 |
| --- | --- |
| 产品 | [范围和需求](product/scope.md#范围和需求)、[交付计划](product/scope.md#交付计划)、[权限矩阵](product/roles-and-permissions.md)、[页面与交互](product/pages.md)。业务流程分别维护[账户与成员同步](product/workflows/accounts.md)、[研发处与调处](product/workflows/departments.md)、[用量与看板](product/workflows/usage.md)、[额度调整](product/workflows/quota-adjustment.md) |
| 架构 | [系统架构](architecture/system-overview.md)、[后台任务](architecture/runtime-flows.md)、[开发指南](architecture/development.md)、[决策模板](architecture/decisions/template.md)。架构决策涵盖[单机架构](architecture/decisions/ADR-0001-fastapi-sqlite.md)、[归属历史](architecture/decisions/ADR-0002-department-history.md)、[后台执行器](architecture/decisions/ADR-0003-background-jobs.md)、[本地登录邮箱](architecture/decisions/ADR-0004-local-login-email.md)、[用量查询整次提交](architecture/decisions/ADR-0005-usage-query-results.md)、[部署端重新设置超管](architecture/decisions/ADR-0006-super-admin-reset.md)、[管理员按处访问](architecture/decisions/ADR-0007-department-access.md)、[调处撤权](architecture/decisions/ADR-0008-admin-transfer.md)、[用量记录长期保留](architecture/decisions/ADR-0009-usage-retention.md)、[原区间合计方案](architecture/decisions/ADR-0010-usage-by-date.md)、[原事件覆盖方案](architecture/decisions/ADR-0011-usage-events.md)、[按成员自然日采集和复用](architecture/decisions/ADR-0012-usage-day-coverage.md)、[历史用量事件字段与精度](architecture/decisions/ADR-0013-usage-event-fields.md)、[用量查询按完整分钟划分区间](architecture/decisions/ADR-0014-usage-minute-windows.md) |
| 契约 | [控制台接口](contracts/api-guidelines.md)区分已实现端点与草案。[OpenAPI 定义](contracts/openapi.yaml)和[接口参考](contracts/api-reference.md)从实际路由生成。[上游接入](contracts/codebuddy-integration.md)维护外部定义、映射和企业差异 |
| 数据 | [领域模型](data/domain-model.md)说明对象关系，[持久化约束](data/schema.md)说明表、索引和事务，[保留策略](data/retention.md)集中记录清理条件和期限 |
| 安全 | [身份认证](security/authentication.md)维护令牌和会话，[服务端授权](security/authorization.md)引用 P 编号落实对象范围和任务检查 |
| 运维 | [部署与发布](operations/deployment.md)、[配置与来源](operations/configuration.md)、[备份与恢复长期规划](operations/backup-restore.md)、[故障处置手册](operations/incident-runbook.md) |
| 质量 | [测试策略](quality/test-strategy.md)维护分层和夹具，[验收清单](quality/acceptance.md)维护场景、通过条件和验证记录 |

## 维护约定

每条长期规则只在所属专题维护，其他文档引用稳定编号和相对链接。新提案按[规格目录约定](../specs/README.md#目录约定)写入 `specs/`。提案中说明本次变化，采纳后在同一次变更中更新相应专题。

每份维护中的文档在文件开头记录 `title`、`status`、`owner`、`last_reviewed` 和 `source_of_truth`。负责人可先填维护角色，交接时改为实际团队。核对内容和依据后再更新复查日期。

- `proposed` 表示评审稿，列出假设与未决问题。未决问题记录影响、责任角色和需要作出决定的阶段。
- `accepted` 表示方案已接受，可以分阶段实现。已交付的部分由版本号和验收结果说明。
- `implemented` 表示对应版本已经过验证，保留测试或联调记录链接。部分实现时在具体章节单列进度。
- `superseded` 表示已有替代文档，给出新入口及适用版本。原始需求文件保留原文。

`source_of_truth` 指向本文依赖的权威依据，可使用相对路径、生成源或外部规范。正文中按规则分别链接。若新设计与原始要求冲突，先记录冲突并按原始要求处理，任何需求调整须有明确的变更记录。

- 涉及跨模块且切换成本高的决定，按[架构决策模板](architecture/decisions/template.md)新增 ADR。已接受的决定变更时保留原记录，双方注明替代关系。
- 按[开发检查表](architecture/development.md#同一次变更需要检查什么)核对规格、实现、契约和验证记录。参见[调额变更追溯示例](architecture/development.md#变更追溯)。
- 章节改名时更新引用，保留 R、P、C、A 编号。切换手写和生成契约时逐端点比对。对外发布后在[版本记录](product/scope.md#版本记录)登记里程碑和验证结果。
