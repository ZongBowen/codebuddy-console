---
title: M1 账户和研发处规格
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "../../docs/product/scope.md"
---

# M1 账户和研发处规格

[规格索引](../README.md) · 规格 · [技术设计](design.md) · [任务清单](tasks.md)

## 范围

接续 [M0 的全量成员目录](../m0/spec.md)，交付 [R1、R2](../../docs/product/scope.md#范围和需求)。只有超级管理员和管理员使用控制台，其他成员可分配研发处，无需本地账户。首版采用人工交付激活和重置链接，不接入企业发信服务。

## 通过条件

| 任务 | 可观察的结果 | 验收 |
| --- | --- | --- |
| [M1-01](tasks.md#m1-01-初始化与开通) | 可初始化首位超管。此后仅超管可开通账户，重名按 UUID 区分，非成员、禁用成员和重复绑定均被拒绝，登录邮箱来源可追溯 | [A01–A02](../../docs/quality/acceptance.md#r1) |
| [M1-02](tasks.md#m1-02-登录与停用) | 人工交付后能激活并登录。旧链接和撤权前的会话失效。同步中断不批量停用，确认离开后无法继续访问 | [A03–A04](../../docs/quality/acceptance.md#r1) |
| [M1-03](tasks.md#m1-03-研发处与调处) | 两人并发调动同一成员仅一次成功，当前归属唯一。在册人员阻止归档。调处后新查询取新处，已保存的旧查询保留原处 | [A05–A06](../../docs/quality/acceptance.md#r2) |

## 待确认事项

M1 前由产品与部署维护者确认[首位超管、交付渠道与恢复入口](../../docs/product/workflows/accounts.md#初始化和人工交付)，由产品维护者确认[离职后的在册和归档规则](../../docs/product/workflows/departments.md#离职与重新加入)。
