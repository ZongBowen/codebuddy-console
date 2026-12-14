---
title: M3 额度和首版发布任务清单
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "spec.md"
---

# M3 额度和首版发布任务清单

[规格索引](../README.md) · [规格](spec.md) · [技术设计](design.md) · 任务清单

依赖 [M0 限额读取](../m0/spec.md)、[M1 管理账户](../m1/spec.md)和 [M2 看板](../m2/spec.md)。本地自动化验证使用模拟上游，企业写入单列为 M3-03。

## M3-01 预览与确认

- [ ] 按 [R4](../../docs/product/scope.md#范围和需求)、[P5](../../docs/product/roles-and-permissions.md#权限矩阵) 实现单人及批量预览、幂等确认、目标占用和审计。
- [ ] 验证越权、跨发起人确认、重复提交和目标冲突，记录 [A11–A12](../../docs/quality/acceptance.md#r4) 结果。

## M3-02 执行与复核

- [ ] 实现分批写前复核、发送、只读回查和人工结束，核对 P5 与 P6 的操作边界。
- [ ] 复现原值变化、撤权、跨周期、断连、重启和影响人数不足。验证无重复写入及看板限额更新，记录 [A12–A15](../../docs/quality/acceptance.md#r4) 和 [A17](../../docs/quality/acceptance.md#r5)。

## M3-03 企业联调

- [ ] 复验 [C4](../../docs/contracts/codebuddy-integration.md#企业联调记录) 的读取路径、空值语义和回查延迟。
- [ ] 完成模拟验证并获得明确授权后，仅针对指定测试成员执行 C5，记录原值、写入结果和恢复核实证据。未授权时保留待联调状态。

## M3-04 发布与恢复

- [ ] 核对文档、契约、生成类型和迁移约束，验证从配套备份回退时旧任务写入次数为零。
- [ ] 按[故障手册](../../docs/operations/incident-runbook.md)演练部署端恢复，验证 P7 对接入状态和连接测试的限制，记录 [A18–A20](../../docs/quality/acceptance.md#r6)。
- [ ] 汇总各里程碑验收结果和未验证项，发布后更新[版本记录](../../docs/product/scope.md#版本记录)。
