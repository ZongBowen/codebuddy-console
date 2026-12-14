---
title: M3 额度和首版发布技术设计
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "spec.md"
---

# M3 额度和首版发布技术设计

[规格索引](../README.md) · [规格](spec.md) · 技术设计 · [任务清单](tasks.md)

## 预览和批次执行

M3-01 按[预览和确认](../../docs/product/workflows/quota-adjustment.md#预览和确认)固定发起人、成员 UUID、原值、目标和周期。确认时校验 [P5](../../docs/product/roles-and-permissions.md#权限矩阵) 与预览归属，在同一短事务中消费预览、占用成员、创建任务并记录审计。用并发请求验证幂等和冲突。

M3-02 按[批次执行](../../docs/product/workflows/quota-adjustment.md#批次执行)逐批复核权限、人员、周期和原值。先持久化发送意图，再在事务外调用上游。模拟断连、重启和返回人数不足，按[中断与复核](../../docs/product/workflows/quota-adjustment.md#中断与复核)逐人比对。结果未知时保留占用，禁止自动重发。

## 联调与恢复

M3-03 先用模拟上游覆盖异常，再在明确授权的环境和测试成员范围内验证 [C4–C5](../../docs/contracts/codebuddy-integration.md#企业联调记录)。记录脱敏证据，核对实际限额恢复结果。

M3-04 延续 [M0 的契约和构建检查](../m0/design.md#契约和构建)。按[发布流程](../../docs/operations/deployment.md#发布)配套交付应用和迁移版本。按[恢复步骤](../../docs/operations/backup-restore.md#恢复步骤)隔离旧写任务，复核资格和远端限额后再开放写入。
