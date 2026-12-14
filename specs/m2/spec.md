---
title: M2 用量和看板规格
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "../../docs/product/scope.md"
---

# M2 用量和看板规格

[规格索引](../README.md) · 规格 · [技术设计](design.md) · [任务清单](tasks.md)

## 范围

交付 [R3、R5](../../docs/product/scope.md#范围和需求)。两种管理角色可按周期或自定义时间查询，从企业看板下钻到研发处和成员，核对缺失。首版不含个人自助看板、日趋势和历史回补。

## 通过条件

| 任务 | 可观察的结果 | 验收 |
| --- | --- | --- |
| [M2-01](tasks.md#m2-01-时间与人员范围) | 相邻周期不重复计数，无订阅仍可自定义查询。无账户成员可纳入统计。历史区间按查询创建时的研发处汇总，旧查询保留原归属 | [A07、A09](../../docs/quality/acceptance.md#r3)、[A06 联测](../../docs/quality/acceptance.md#r2) |
| [M2-02](tasks.md#m2-02-完整性与访问控制) | 可区分零值、遗漏、无效和跨页失败。补查保留旧结果，停用前的会话无法读取缓存、任务或明细 | [A08、A10](../../docs/quality/acceptance.md#r3) |
| [M2-03](tasks.md#m2-03-看板与下钻) | [四人样例](../../docs/product/workflows/usage.md#四人对账样例)完整时合计 20.00、人均 5.00，缺失乙处成员时显示 3/4、12.75 和无可用人均值。刷新失败保留旧结果的时间标识 | [A16–A17](../../docs/quality/acceptance.md#r5) |

## 待确认事项

接入与产品维护者在 M2 前结合 [C2、C3](../../docs/contracts/codebuddy-integration.md#企业联调记录) 确认[历史覆盖提示与补查截点](../../docs/product/workflows/usage.md#历史覆盖与补查)，避免将已知成员合计误读为企业全部历史用量。
