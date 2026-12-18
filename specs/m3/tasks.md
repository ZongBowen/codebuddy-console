---
title: M3 额度和首版发布任务清单
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-17"
source_of_truth: "spec.md"
---

# M3 额度和首版发布任务清单

[规格索引](../README.md) · [规格](spec.md) · [技术设计](design.md) · 任务清单

依赖 [M0 限额读取](../m0/spec.md)、[M1 管理账户](../m1/spec.md)和 [M2 看板](../m2/spec.md)。本地自动化验证使用模拟上游，企业写入单列为 M3-03。

## M3-01 预览与确认

- [ ] 按 [R4](../../docs/product/scope.md#范围和需求)、[P5](../../docs/product/roles-and-permissions.md#权限矩阵) 实现单人及批量预览、幂等确认、目标占用和审计。
- [ ] 验证越权、跨发起人确认、重复提交和目标冲突，记录 [A11–A12](../../docs/quality/acceptance.md#r4) 结果。
- [ ] 首次确认入队时固定[排队截止时间](design.md#首次执行与排队超时)。验证重复确认不续期，原任务失效后只能通过新预览再次发起调额。

## M3-02 执行与复核

- [ ] 实现分批写前复核、发送、只读回查和人工结束，核对 [P5 与 P6](../../docs/product/roles-and-permissions.md#权限矩阵)。按 [ADR-0007](../../docs/architecture/decisions/ADR-0007-department-access.md) 验证管理员能看本处当前限额，不能读取本处逐人调额历史、任何调额批次、企业任务或审计，覆盖直接访问及成员详情。
- [ ] 按[排队时限](spec.md#调额排队时限)验证 10 分钟边界、超时与领取并发、重启恢复和多批执行跨过截止时间。核对失效任务零写入、占用释放和审计，记录 [A12–A13](../../docs/quality/acceptance.md#r4) 结果。
- [ ] 复现原值变化、撤权、跨周期、断连、重启和影响人数不足。验证无重复写入及看板限额更新，记录 [A12–A15](../../docs/quality/acceptance.md#r4) 和 [A17](../../docs/quality/acceptance.md#r5)。

2026-12-17 核对[排队时限示例](../../docs/product/workflows/quota-adjustment.md#执行时限)和 A12–A13，[文档链接检查](../../apps/server/scripts/check_docs.py)通过。仅核对设计，执行器模拟测试与正式验收待实施。

## M3-03 企业联调

- [ ] 复验 [C4](../../docs/contracts/codebuddy-integration.md#企业联调记录) 的读取路径、空值语义和回查延迟。
- [ ] 完成模拟验证并获得明确授权后，仅针对指定测试成员执行 C5，记录原值、写入结果和恢复核实证据。未授权时保留待联调状态。

## M3-04 发布与恢复

- [ ] 验证调额证据和审计长期保留，清理过期会话和链接后仍可核对，记录 [A15](../../docs/quality/acceptance.md#r4) 证据。

- [ ] 核对文档、契约、生成类型和迁移约束，演练迁移失败保持停写，进程正常重启不重放已发送的调额请求。
- [ ] 按[故障手册](../../docs/operations/incident-runbook.md)演练部署端恢复，验证 P7 对接入状态和连接测试的限制，记录 [A18、A20](../../docs/quality/acceptance.md#r6)。
- [ ] 汇总各里程碑验收结果和未验证项，发布后更新[版本记录](../../docs/product/scope.md#版本记录)。

2026-12-17 已核对 [A19](../../docs/quality/acceptance.md#r6) 与[历史用量恢复检查](../../docs/operations/backup-restore.md#校验与记录)的要求，[文档链接检查](../../apps/server/scripts/check_docs.py)通过。后续范围调整将数据库备份、恢复演练与 A19 延至低优先级长期规划。
