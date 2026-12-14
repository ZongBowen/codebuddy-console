---
title: M2 用量和看板技术设计
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "spec.md"
---

# M2 用量和看板技术设计

[规格索引](../README.md) · [规格](spec.md) · 技术设计 · [任务清单](tasks.md)

## 查询快照

M2-01 复用 [M0 的只读接入](../m0/design.md#只读接入)和 [M1 的归属记录](../m1/design.md#研发处与归属)。按[时间和人员范围](../../docs/product/workflows/usage.md#时间和人员范围)固定实际区间、权限范围、成员 UUID 和查询创建时的归属。用固定时钟验证末秒、无订阅和跨处重查。

M2-02 按[查询与完整性](../../docs/product/workflows/usage.md#查询与完整性)分批翻页，对照预期名单记录缺失和无效成员。补查或刷新产生新版本。重新打开查询和读取任务时仍校验 [P2、P6](../../docs/security/authorization.md)，缓存命中也要检查权限。

## 看板与核对

M2-03 让概览、分组、排行和明细共享查询 ID。按[指标和对账](../../docs/product/workflows/usage.md#指标和对账)对十进制用量求和。用四人样例在浏览器核对分组与总计，并模拟额度变化验证 A17 的当前限额重读。M3 接入调额后复测实际流程。
