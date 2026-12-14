---
title: 后台任务与恢复
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-14"
source_of_truth: "system-overview.md"
---

# 后台任务与恢复

适用于成员同步、周期刷新、用量查询和调额。[ADR-0003](decisions/ADR-0003-background-jobs.md)记录选型依据。调度状态只描述执行器进度，用户能看到的结果分别按[查询完整性](../product/workflows/usage.md#查询与完整性)和[调额复核](../product/workflows/quota-adjustment.md#中断与复核)解释。

## 任务领取和执行

1. 业务对象和任务记录在同一事务写入。相同企业的全量同步合并执行。周期计划推进和去重任务入库一起提交。
2. 应用启动时获取数据目录独占锁，创建共享的 HTTPX `AsyncClient`，由 asyncio 调度执行器。按到期时间、任务类型和执行代次领取工作。异步等待分页请求并限制并发。每个同步数据库步骤在同一工作线程内创建、使用和关闭独立的 SQLAlchemy 会话。
3. 每页或每批保存检查点。优先核实结果未知的写入，其次处理成员同步和交互查询。资格过期时挂起依赖同步的步骤，释放线程。远程调用在本地事务之外完成。
4. 关闭时停止领取，等待当前步骤收尾，再关闭 HTTP 客户端。重启后按任务类型恢复，写任务先检查已保存的发送意图，遵循[额度调整](../product/workflows/quota-adjustment.md#中断与复核)的恢复规则。

## 中断后如何继续

| 场景 | 执行器动作 | 制约条件 |
| --- | --- | --- |
| 工作重复唤醒 | 用条件更新领取到期任务，保存执行代次。提交检查点前核对所有权 | [活动任务去重与目标占用](../data/schema.md#持久化约束) |
| 分页中断 | 成员目录丢弃未完成轮次，从首页重新同步。用量任务可在原范围仍有效时按检查点继续 | [成员目录发布](../product/workflows/accounts.md#企业成员目录) |
| 资格已过期 | 等待同企业合并同步。挂起期间让出执行线程，恢复前重验发起人和对象范围 | [授权检查](../security/authorization.md) |
| 进程重启 | 标记旧实例未结束的工作，按业务记录分派核实或继续执行 | [调额中断与复核](../product/workflows/quota-adjustment.md#中断与复核) |
| 恢复旧数据库 | 启动时先隔离备份中的写任务，再按恢复流程对账 | [从备份恢复](../product/workflows/quota-adjustment.md#从备份恢复)、[恢复演练](../operations/backup-restore.md) |

队列积压、锁等待和上游故障的排查步骤见[故障手册](../operations/incident-runbook.md)。

## 扩展条件

单机写锁等待持续影响交互、任务积压无法消化或需要多实例时，记录负载证据，再评估独立执行器与 PostgreSQL。迁移时保持本地 API 和任务状态含义稳定。

---

[返回文档首页](../README.md)
