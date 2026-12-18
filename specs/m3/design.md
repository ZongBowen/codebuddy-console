---
title: M3 额度和首版发布技术设计
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-17"
source_of_truth: "spec.md"
---

# M3 额度和首版发布技术设计

[规格索引](../README.md) · [规格](spec.md) · 技术设计 · [任务清单](tasks.md)

## 预览和批次执行

按 [P2、P6](../../docs/product/roles-and-permissions.md#权限矩阵) 分开当前限额读取和历史查询。仅超管可读逐人调额记录、调额批次与审计。管理员通过成员页或用量页查看当前限额时，服务端剔除上游最近操作人、操作时间及历史变动字段。

M3-01 按[预览和确认](../../docs/product/workflows/quota-adjustment.md#预览和确认)固定发起人、成员 UUID、原值、目标和周期。确认时校验 [P5](../../docs/product/roles-and-permissions.md#权限矩阵) 与预览归属，在同一短事务中消费预览、占用成员、创建任务并记录审计。用并发请求验证幂等和冲突。

M3-02 按[批次执行](../../docs/product/workflows/quota-adjustment.md#批次执行)逐批复核权限、人员、周期和原值。先持久化发送意图，再在事务外调用上游。模拟断连、重启和返回人数不足，按[中断与复核](../../docs/product/workflows/quota-adjustment.md#中断与复核)逐人比对。结果未知时保留占用，禁止自动重发。

### 首次执行与排队超时

M3-01 在首次确认入队的事务中保存服务端确认时间和[排队截止时间](../../docs/product/workflows/quota-adjustment.md#执行时限)。同键同请求始终返回原任务，不改截止时间。

M3-02 在调度和重启恢复时检查排队任务，首次领取也必须检查。取得写锁后读取当前时间，按任务仍为 `queued` 且从未开始的条件更新，只有更新成功者可以推进任务。

- 当前时间不晚于截止时间时，转为 `running` 并记录首次开始时间，提交后进入首批复核。
- 超过截止时间时，转为终态 `expired`。在同一事务内结束后台任务、标记目标未发送、释放占用并记录超时审计。禁止发送调额请求。

已开始的任务重启后按原执行进度和发送意图恢复。调额证据和审计按[保留策略](../../docs/data/retention.md#保留期限)长期保留。

## 联调与恢复

M3-03 先用模拟上游覆盖异常，再在明确授权的环境和测试成员范围内验证 [C4–C5](../../docs/contracts/codebuddy-integration.md#企业联调记录)。记录脱敏证据，核对实际限额恢复结果。

M3-04 延续 [M0 的契约和构建检查](../m0/design.md#契约和构建)。按[发布流程](../../docs/operations/deployment.md#发布)配套交付应用和迁移版本。升级失败保持停写，检查版本和约束后修复。演练正常进程重启、认证与调度故障。

[数据库备份与恢复](../../docs/operations/backup-restore.md)移至长期规划，A19 不计入首版发布条件。
