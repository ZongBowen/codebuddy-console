---
title: M3 额度和首版发布规格
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "../../docs/product/scope.md"
---

# M3 额度和首版发布规格

[规格索引](../README.md) · 规格 · [技术设计](design.md) · [任务清单](tasks.md)

## 范围

交付 [R4、R6](../../docs/product/scope.md#范围和需求)。超级管理员可预览和调整具体成员的额度。选择研发处只用于生成成员清单，控制台不管理企业默认额度。发布范围为 Linux、systemd 和 uv 单实例。

## 通过条件

| 任务 | 可观察的结果 | 验收 |
| --- | --- | --- |
| [M3-01](tasks.md#m3-01-预览与确认) | 未登录返回 401，普通管理员返回 403，均不创建写任务。同键同请求仅产生一个任务，重复占用被拒绝 | [A11–A12](../../docs/quality/acceptance.md#r4) |
| [M3-02](tasks.md#m3-02-执行与复核) | 原值改变时跳过冲突项，撤权或周期切换后不再发送后续批次。断连或重启后对未知结果只读核实，逐人展示差异并保留审计 | [A12–A15](../../docs/quality/acceptance.md#r4)、[A17 联测](../../docs/quality/acceptance.md#r5) |
| [M3-03](tasks.md#m3-03-企业联调) | 核实读取路径和写后可见性。获授权测试成员的原值、写入、逐人回查和限额数值恢复均有记录 | [C4–C5](../../docs/contracts/codebuddy-integration.md#企业联调记录) |
| [M3-04](tasks.md#m3-04-发布与恢复) | 能发现契约漂移、断链和迁移约束问题。升级失败后可恢复配套版本，恢复旧库不重放写任务。部署端可处理认证和调度中断 | [A18–A20](../../docs/quality/acceptance.md#r6) |

## 待确认事项

产品和后端维护者在 M3 前确定[确认后的排队时限](../../docs/product/workflows/quota-adjustment.md#执行时限)。企业运维在 M3 核实[保留期限](../../docs/data/retention.md#保留期限)、可接受的数据缺口和[恢复时间](../../docs/operations/backup-restore.md#校验与记录)。
