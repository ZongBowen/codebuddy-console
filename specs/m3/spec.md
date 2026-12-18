---
title: M3 额度和首版发布规格
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-17"
source_of_truth: "../../docs/product/scope.md"
---

# M3 额度和首版发布规格

[规格索引](../README.md) · 规格 · [技术设计](design.md) · [任务清单](tasks.md)

## 范围

交付 [R4、R6](../../docs/product/scope.md#范围和需求)。超级管理员可预览和调整具体成员的额度。选择研发处只用于生成成员清单，控制台不管理企业默认额度。发布范围为 Linux、systemd 和 uv 单实例。

## 通过条件

管理员只能查看本人所在处成员的用量与当前限额。即使调额仅涉及本处成员，也不得查看调额历史、操作人、原因、批次和审计。直接请求记录或任务详情时拒绝访问，见 [A10](../../docs/quality/acceptance.md#r3)、[A15](../../docs/quality/acceptance.md#r4)。

| 任务 | 可观察的结果 | 验收 |
| --- | --- | --- |
| [M3-01](tasks.md#m3-01-预览与确认) | 未登录返回 401，普通管理员返回 403，均不创建写任务。同键同请求仅产生一个任务，重复占用被拒绝 | [A11–A12](../../docs/quality/acceptance.md#r4) |
| [M3-02](tasks.md#m3-02-执行与复核) | 原值改变时跳过冲突项，撤权或周期切换后不再发送后续批次。断连或重启后对未知结果只读核实，逐人展示差异并保留审计 | [A12–A15](../../docs/quality/acceptance.md#r4)、[A17 联测](../../docs/quality/acceptance.md#r5) |
| [M3-03](tasks.md#m3-03-企业联调) | 核实读取路径和写后可见性。获授权测试成员的原值、写入、逐人回查和限额数值恢复均有记录 | [C4–C5](../../docs/contracts/codebuddy-integration.md#企业联调记录) |
| [M3-04](tasks.md#m3-04-发布与恢复) | 能发现契约漂移、断链和迁移约束问题。升级失败时暂停写入，部署端可处理认证和调度中断。调额证据与审计长期保留 | [A15](../../docs/quality/acceptance.md#r4)、[A18、A20](../../docs/quality/acceptance.md#r6) |

### 调额排队时限

2026-12-17 确认 [R4 执行时限](../../docs/product/workflows/quota-adjustment.md#执行时限)，由 M3-01、M3-02 按 [A12–A13](../../docs/quality/acceptance.md#r4) 验证。

- 首次确认成功入队后，恰好 10 分钟仍可开始。超过 10 分钟仍未开始的任务自动失效，远端写入次数为零，释放全部目标占用并记录审计。继续调额须重新预览并确认。
- 重复确认和进程重启均不延长时限。已开始的任务不因超过 10 分钟而中止，仍须逐批复核。结果未知时只读回查。

## 首版范围调整

2026-12-17 确认[数据保留期限](../../docs/data/retention.md#保留期限)。数据库备份、从备份恢复和 A19 移至[低优先级长期目标](../../docs/operations/backup-restore.md)，首版不设备份频率、数据缺口或恢复时限要求。保留数据库迁移检查、进程重启恢复和调额防重放。
