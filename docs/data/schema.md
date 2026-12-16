---
title: 数据库表与持久化约束
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-16"
source_of_truth: "domain-model.md"
---

# 数据库表与持久化约束

[迁移基线](../../apps/server/migrations/versions)为 `0001`。[M0-02 目录表](#m0-02-目录表)由 `0002` 建立，[M1-01 账户表](#m1-01-账户表)由 `0003` 建立，`0004` 移除目录邮箱及来源追踪字段，其他业务结构仍为提案。领域关系见[领域模型](domain-model.md)。SQLAlchemy 模型描述目标结构，Alembic 迁移记录结构演进。

## 持久化约束

业务表显式携带 `enterprise_id`。本地主键采用整数，主表为 `(enterprise_id, id)` 建立唯一键，子表按同企业复合外键引用。远端 UUID 用文本保存。归档和停用保留历史引用，禁止级联删除历史归属、额度证据和审计。

| 表 | 关键数据 | 约束与访问方式 |
| --- | --- | --- |
| `enterprise_integrations` | 企业、服务地址、凭据引用、配置版本、能力 | 每企业一条有效配置，变更后使旧预览与缓存失效 |
| `directory_sync_runs`、`directory_sync_items` | 代次、页号、计数、暂存内容、错误 | 同次同步按 UUID 去重，完成后发布 |
| `members` | 远端 UUID、姓名、加入时间、存在及启用状态、成员版本 | 企业与 UUID 唯一，来源资料与本地归属分开更新 |
| `accounts` | 成员、登录邮箱、规范化邮箱、密码哈希、状态、角色、会话版本 | 企业内成员唯一、规范化邮箱唯一，激活前可无密码 |
| `sessions`、`account_tokens` | 摘要、用途、账户、版本、到期、撤销或消费时间 | 摘要唯一，按到期时间清理，匿名会话允许空账户 |
| `departments`、`department_assignments` | 规范名、状态、成员、可空研发处、生效区间、名称快照、操作者 | 名称企业内唯一，按成员与时间查历史，按处查当前名单 |
| `quota_cycles` | 原始边界、规范化区间、模式、档位、配置版本和观测时刻 | 完整有效周期才进入选择器，企业和区间可查 |
| `usage_queries`、`usage_query_items` | 范围、版本、状态、采样区间、人数、成员、归属、用量与额度 | 查询与成员唯一，缺失用量允许空值并带原因 |
| `quota_previews`、`quota_preview_items` | 发起人、有效期、周期、范围、原因、每个成员的原值与目标值 | 预览与成员唯一，确认后冻结内容 |
| `quota_operations` | 预览 ID、发起人、幂等键、请求摘要、任务状态 | 预览 ID 唯一，企业、发起人和幂等键联合唯一 |
| `quota_batches`、`quota_operation_items` | 任务、发送意图、批次、成员、旧值、目标、回查、结果、释放时间 | 任务与成员唯一，未释放的成员只能被一个任务占用 |
| `background_jobs`、`job_schedules` | 任务类型、业务对象、状态、执行代次、检查点、下次运行时间 | 活动任务去重，按状态与到期时间领取 |
| `audit_logs` | 时间、操作者、角色、动作、对象、脱敏前后值、请求 ID | 应用仅追加，按企业、时间与对象查阅。更正通过新事件关联原记录 |

## M0-02 目录表

见[目录模型](../../apps/server/app/directory/models.py)和[迁移 0002](../../apps/server/migrations/versions/0002_成员目录与同步轮次.py)。业务字段由同步服务显式写入。

| 表 | 字段和约束 | 读取或恢复 |
| --- | --- | --- |
| `directory_sync_runs` | `id` 标识轮次，部分唯一索引 `uq_directory_running` 限制每企业至多一轮 `running`。初读 `scan=1`，复查为 2。`page_num` 从 0 记录最后暂存页，`total_count` 首页前可空。`request_id` 与脱敏 `error` 可空 | 仅 `published` 有 `sampled_at`。按企业、状态及 `id` 倒序取最近发布的采样时间。`failed` 不刷新目录 |
| `directory_sync_items` | 复合外键 `(enterprise_id, run_id)` 关联轮次，按企业、轮次、`scan`、`user_id` 唯一，`page_num` 从 1 开始 | 每页单独提交。发布或失败时清理本轮暂存，重启后的下次同步先使残留轮次失效，再从首页读取 |
| `members` | 企业与 `user_id` 唯一。`user_name`、`enabled` 必填，`joined_at` 可空。与暂存表共用来源字段。`present` 表示在册，`version` 初始为 1，资料或在册状态变化时递增 | 读取在册名单需按企业和 `present` 筛选，禁用者仍可在册。离开时保留最后的来源资料和本地 ID，重新加入时复用。发布事务同时更新成员和轮次 |

`0002` 降级到 `0001` 会删除三张表。只在临时库演练降级。恢复时使用[配套快照](../operations/backup-restore.md#恢复步骤)，检查[目录约束](../../apps/server/tests/test_directory_migration.py)并核对最近一次发布的成员和采样时间。

## M1-01 账户表

[账户模型](../../apps/server/app/accounts/models.py)按 [ADR-0004](../architecture/decisions/ADR-0004-local-login-email.md) 仅保存本地绑定。[迁移 0004](../../apps/server/migrations/versions/0004_本地登录邮箱.py) 接续[原型迁移 0003](../../apps/server/migrations/versions/0003_管理账户与邮箱记录.py)。

| 表 | 字段和约束 | 写入与恢复 |
| --- | --- | --- |
| `accounts` | 同企业外键关联成员，企业内 `member_id` 和 `normalized_email` 分别唯一。保留手工录入的 `login_email` 和规范化值。角色限 `super_admin` 和 `admin` | 开通时状态为 `pending_activation`，密码哈希为空，`session_version` 为 1。`active` 要求已有密码哈希，`disabled` 保留绑定和邮箱占用 |
| `account_email_events` | 按账户、事件 ID 查本地邮箱历史。保留登录邮箱、规范化值、操作类型、操作者、同企业目录轮次和 UTC 时间 | 部署初始化记为 `bootstrap`，超管开通记为 `opened` 并关联同企业操作者。换绑时另记事件。事件与对应账户变更同事务提交，目录发布不写邮箱事件 |

`0004` 使用 SQLite 的 `DROP COLUMN`（3.35 及以上）移除 `members` 和 `directory_sync_items` 的 `email`。在外键检查开启的事务内重建账户和事件表，去掉 `email_source`、`directory_email` 和 `email_review_required`。保留原成员 ID、账户绑定、登录邮箱、规范化值与所有历史事件，包括旧的 `source_changed`。升级不自动开通或回填邮箱，目录发布不再写入邮箱事件。

只在临时库演练降级。`0004` 降回 `0003` 时保留账户和事件，来源按 `manual` 兼容旧结构，复核标记为假，目录邮箱为空。已移除的字段值只能从升级前备份还原。`0003` 降回 `0002` 会删除账户和邮箱记录。按[恢复步骤](../operations/backup-restore.md#恢复步骤)复核成员绑定、角色、状态和邮箱操作记录，见[升级与恢复测试](../../apps/server/tests/test_account_migration.py)。

## 字段与默认值

下表列出影响查询和写入的字段约定。其他列在所属模块实现时补齐字典。未确定的约束由后端维护者在对应迁移前核对。

| 字段或字段组 | 拟议类型与空值 | 默认值与校验 |
| --- | --- | --- |
| `id`、`enterprise_id`、来源 UUID | 本地 ID 用整数，来源 UUID 用文本。企业标识必填 | 业务写入提供企业标识，引用目标必须属于同一企业 |
| 登录邮箱 | 本地账户的登录邮箱及规范化值必填 | 按[开通与邮箱](../product/workflows/accounts.md#开通与邮箱)校验，未开通成员无需邮箱 |
| `sessions.account_id`、密码哈希 | 匿名会话的账户引用、激活前的哈希可空 | 登录与激活按[认证流程](../security/authentication.md)赋值 |
| `department_assignments` | `member_id`、`valid_from` 非空。`department_id`、`valid_to` 可空 | 新开放区间的 `valid_to` 为 `NULL`，结束时严格晚于起点 |
| `usage_query_items` | 消耗量为可空十进制文本，关联成员和查询非空 | 缺失时附原因，不能默认零。汇总前按数值解析 |
| 限额和发送意图 | 有限额度为整数，其他情况保留类型。发送意图在写前落库 | 数值范围按[上游接入](../contracts/codebuddy-integration.md)校验。回查时间和结果独立记录 |
| `quota_operation_items` | `member_id` 非空，`released_at` 允许空 | 建立占用时为空，释放条件见[中断与复核](../product/workflows/quota-adjustment.md#中断与复核) |

## 唯一部分索引

建议在迁移中建立以下两个 [SQLite 唯一部分索引](https://www.sqlite.org/partialindex.html)。成员字段非空。结束归属时要求终点晚于起点。历史导入在事务中另行检查所有区间是否相交。

```sql
CREATE UNIQUE INDEX uq_assignment_open
ON department_assignments (enterprise_id, member_id)
WHERE valid_to IS NULL;

CREATE UNIQUE INDEX uq_quota_member_active
ON quota_operation_items (enterprise_id, member_id)
WHERE released_at IS NULL;
```

第一个索引防止并发写入两条开放归属。[调处事务](../product/workflows/departments.md#调处与初始导入)负责保证连续性和历史不重叠。第二个索引限制跨任务的成员占用。[执行器](../architecture/runtime-flows.md)负责检查执行代次，值班处置见[故障手册](../operations/incident-runbook.md)。

## 时间与精度

时间统一存 UTC 固定精度文本。消耗量从上游 JSON 数值直接解析为 `Decimal`，规范化为十进制文本存储，按数值求和、排序后分页，显示时统一舍入。有限额度用整数和范围约束，不限量显式记录类型。

## 事务

使用本地磁盘，开启 WAL，各连接启用外键和有界忙等待。涉及读取后更新的写入采用短 `BEGIN IMMEDIATE` 事务。锁冲突回滚并重新校验，只重试本地事务。参见 [SQLite WAL](https://www.sqlite.org/wal.html)。

业务对象与入队记录一起提交，远程调用在事务外完成。表重建后核对外键和部分索引，执行[升级与恢复检查](../operations/backup-restore.md)。删除及清理见[保留策略](retention.md)。

---

[返回文档首页](../README.md)
