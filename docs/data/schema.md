---
title: 数据库表与持久化约束
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-27"
source_of_truth: "domain-model.md"
---

# 数据库表与持久化约束

[迁移基线](../../apps/server/migrations/versions)为 `0001`。[M0-02 目录表](#m0-02-目录表)由 `0002` 建立，[M1-01 账户表](#m1-01-账户表)由 `0003` 建立，`0004` 移除目录邮箱及来源追踪字段，`0005` 增加[会话和链接](#m1-02-会话和链接)，`0006` 增加[研发处与归属](#m1-03-研发处与归属)，`0007` 支持[调处撤权](#m1-03-调处撤权)，`0008` 建立[周期和查询范围](#m2-01-时间与人员范围)，`0009` 接入[查询状态、每日覆盖和历史事件](#m2-用量查询与历史明细)。`0010` 建立[调额预览与确认](#m3-01-预览与确认)所需的表和索引，`0011` 补充周期复核证据，`0012` 支持[调额执行与复核](#m3-02-调额执行与复核)，`0013` 记录写入授权、预览取数时的审计序号和回查等待时限，`0014` 增加执行声明、企业限流与审计索引。其他业务结构仍为提案。领域关系见[领域模型](domain-model.md)。SQLAlchemy 模型描述目标结构，Alembic 迁移记录结构演进。

## 持久化约束

业务表显式携带 `enterprise_id`。本地主键采用整数，主表为 `(enterprise_id, id)` 建立唯一键，子表按同企业复合外键引用。远端 UUID 用文本保存。归档和停用保留历史引用，禁止级联删除历史归属、额度证据和审计。

| 表 | 关键数据 | 约束与访问方式 |
| --- | --- | --- |
| `enterprise_integrations` | 企业、服务地址、凭据引用、配置版本、能力 | 每企业一条有效配置，变更后使旧预览与缓存失效 |
| `directory_sync_runs`、`directory_sync_items` | 代次、页号、计数、暂存内容、错误 | 同次同步按 UUID 去重，完成后发布 |
| `members` | 远端 UUID、姓名、加入时间、存在及启用状态、成员版本 | 企业与 UUID 唯一，来源资料与本地归属分开更新 |
| `accounts` | 成员、登录邮箱、规范化邮箱、密码哈希、状态、角色、会话版本 | 企业内成员唯一、规范化邮箱唯一，激活前可无密码 |
| `sessions`、`account_tokens` | 摘要、用途、账户、版本、到期、撤销或消费时间 | 摘要唯一，过期满 7 天后清理，匿名会话允许空账户 |
| `departments`、`department_assignments` | 规范名、状态、成员、可空研发处、生效区间、名称快照、操作者 | 名称企业内唯一，按成员与时间查历史，按处查当前名单 |
| `quota_cycles` | 原始边界、规范化区间、模式、档位、配置版本和观测时刻 | 完整有效周期才进入选择器，企业和区间可查 |
| `usage_day_coverage`、`usage_events` | [每日完整覆盖与历史事件](#m2-用量查询与历史明细) | 每个企业、成员、自然日最多一条覆盖。按覆盖和事件时间检索明细，不关联查询或研发处 |
| `usage_queries`、`usage_query_targets` | 查询状态、报表与本次归属快照 | 仅供报表重开、下钻及授权核对 |
| `quota_previews`、`quota_preview_items` | 发起人、有效期、周期、范围、原因、每个成员的原值与目标值 | 预览与成员唯一，确认后冻结内容 |
| `quota_operations` | 预览 ID、发起人、幂等键、请求摘要、任务状态、确认时间、排队截止时间、首次开始时间 | 预览 ID 唯一，企业、发起人和幂等键联合唯一。首次确认固定[排队截止时间](../product/workflows/quota-adjustment.md#执行时限)，失效任务的首次开始时间为空 |
| `quota_batches`、`quota_operation_items` | 任务、发送意图、批次、成员、旧值、目标、回查、结果、释放时间 | 任务与成员唯一，未释放的成员只能被一个任务占用 |
| `background_jobs`、`job_schedules` | 任务类型、业务对象、状态、执行代次、检查点、下次运行时间 | 活动任务去重，按状态与到期时间领取 |
| `audit_logs` | 时间、操作者、角色、动作、对象、脱敏前后值、请求 ID | 应用仅追加，按企业、时间与对象查阅。更正通过新事件关联原记录 |

## M0-02 目录表

见[目录模型](../../apps/server/app/directory/models.py)和[迁移 0002](../../apps/server/migrations/versions/0002_成员目录与同步轮次.py)。业务字段由同步服务显式写入。

| 表 | 字段和约束 | 读取或恢复 |
| --- | --- | --- |
| `directory_sync_runs` | `id` 标识轮次，部分唯一索引 `uq_directory_running` 限制每企业至多一轮 `running`。初读 `scan=1`，复查为 2。`page_num` 从 0 记录最后暂存页，`total_count` 首页前可空。`request_id` 与脱敏 `error` 可空 | 仅 `published` 有 `sampled_at`。按企业、状态及 `id` 倒序取最近发布的采样时间。`failed` 不刷新目录 |
| `directory_sync_items` | 复合外键 `(enterprise_id, run_id)` 关联轮次，按企业、轮次、`scan`、`user_id` 唯一，`page_num` 从 1 开始 | 每页单独提交。发布或失败时清理本轮暂存，重启后的下次同步先使残留轮次失效，再从首页读取 |
| `members` | 企业与 `user_id` 唯一。`user_name`、`enabled` 必填，`joined_at` 可空。与暂存表共用来源字段。`present` 表示在册，`version` 初始为 1，资料、在册状态或归属变化时递增 | 读取在册名单需按企业和 `present` 筛选，禁用者仍可在册。离开时保留最后的来源资料和本地 ID，重新加入时复用。发布事务同时更新成员和轮次 |

`0002` 降级到 `0001` 会删除三张表。只在临时库演练降级。升级后检查[目录约束](../../apps/server/tests/test_directory_migration.py)并核对最近一次发布的成员和采样时间。

## M1-01 账户表

[账户模型](../../apps/server/app/accounts/models.py)按 [ADR-0004](../architecture/decisions/ADR-0004-local-login-email.md) 仅保存本地绑定。[迁移 0004](../../apps/server/migrations/versions/0004_本地登录邮箱.py) 接续[原型迁移 0003](../../apps/server/migrations/versions/0003_管理账户与邮箱记录.py)。

| 表 | 字段和约束 | 写入与恢复 |
| --- | --- | --- |
| `accounts` | 同企业外键关联成员，企业内 `member_id` 和 `normalized_email` 分别唯一。保留手工录入的 `login_email` 和规范化值。登录角色限 `super_admin` 和 `admin`，调处撤权后为空 | 初始化和控制台开通时为 `pending_activation`，密码哈希为空，`session_version` 为 1。`active` 要求已有密码哈希，`disabled` 保留绑定和邮箱占用 |
| `account_email_events` | 按账户、事件 ID 查本地邮箱历史。保留登录邮箱、规范化值、操作类型、操作者、同企业目录轮次和 UTC 时间 | 部署初始化记为 `bootstrap`，超管开通记为 `opened` 并关联同企业操作者。换绑时另记事件。事件与对应账户变更同事务提交，目录发布不写邮箱事件 |

`0004` 使用 SQLite 的 `DROP COLUMN`（3.35 及以上）移除 `members` 和 `directory_sync_items` 的 `email`。在外键检查开启的事务内重建账户和事件表，去掉 `email_source`、`directory_email` 和 `email_review_required`。保留原成员 ID、账户绑定、登录邮箱、规范化值与所有历史事件，包括旧的 `source_changed`。升级不自动开通或回填邮箱，目录发布不再写入邮箱事件。

只在临时库演练降级。`0004` 降回 `0003` 时保留账户和事件，来源按 `manual` 兼容旧结构，复核标记为假，目录邮箱为空。已移除的字段值无法通过降级还原。`0003` 降回 `0002` 会删除账户和邮箱记录。升级后复核成员绑定、角色、状态和邮箱操作记录，见[升级与恢复测试](../../apps/server/tests/test_account_migration.py)。

[调处撤权设计](../architecture/decisions/ADR-0008-admin-transfer.md)要求保留账户与成员的唯一绑定、邮箱占用和历史。降权后账户停用，原角色只作历史追溯，不能据此恢复管理员资格。[迁移 0007](#m1-03-调处撤权) 区分一般停用和调处撤权。

## M1-02 会话和链接

[迁移 0005](../../apps/server/migrations/versions/0005_会话与一次性链接.py)保留原账户和邮箱记录，扩展邮箱事件类型。控制台超管换绑记为 `rebound`。部署端重新设置时新建账户或变更登录邮箱记为 `recovered`，邮箱未变时不重复记录。

[部署端重新设置超管](../architecture/decisions/ADR-0006-super-admin-reset.md)沿用现有表。目标账户直接置为 `active`，角色、邮箱、密码哈希和操作记录 `reset_super_admin` 同时生效。换人时，原账户置为 `disabled` 并记 `recovery_superseded`。受影响的已有账户递增会话版本并撤销旧会话和未消费链接，不签发新令牌。以上操作及邮箱事件使用相同的目录轮次和时间，操作者为空，同一事务提交。目录发布独立提交的撤权仍记为 `directory_disabled`。

| 表 | 约束与用途 |
| --- | --- |
| `sessions` | 标识摘要作主键。匿名会话的账户和版本同时为空。按企业与账户撤销，检查空闲期限、绝对期限和撤销时间 |
| `account_tokens` | 令牌摘要作主键。关联同企业账户，绑定规范化邮箱、用途与版本，消费时间与撤销时间互斥 |
| `account_events` | 按企业、账户和事件 ID 查交付、消费、改密、角色、停用和恢复操作，保留同企业操作者和目录轮次。目录发布及部署操作的账户操作者为空 |

[会话服务](../../apps/server/app/accounts/auth.py)创建匿名会话时按[保留期限](retention.md#保留期限)清理本企业 `expires_at` 已过去至少 7 天的会话和链接。空闲过期、撤销或消费不提前删除记录。仅在临时库演练降级，降回 `0004` 会删除上述三表，出现旧版无法表示的邮箱事件时降级失败并回滚。

## M1-03 研发处与归属

[迁移 0006](../../apps/server/migrations/versions/0006_研发处与归属历史.py) 给原库所有成员从升级时刻起补一条待分配记录，保留成员版本和账户。新成员从完整发布的采样时刻开始记录。早于首条记录的归属未知。[模型](../../apps/server/app/departments/models.py)使用同企业复合外键关联成员、研发处和操作者。

| 表 | 约束与用途 |
| --- | --- |
| `departments` | 企业内规范名唯一，`archived_at` 为空表示可用。版本从 1 开始，重命名和归档时递增。归档保留名称占用 |
| `department_assignments` | 以[开放记录](#唯一部分索引)为当前归属。保存生效时的名称和操作者，待分配时研发处 ID 和名称均为空。区间结束时刻严格晚于起点。按当前研发处统计在册人数，按成员和生效时刻查历史 |
| `department_events` | 同事务追加创建、重命名、归档、调处和确认离开记录。保存操作者、角色、时间、前后处名与 ID。人工调处按人记录原因，同批共享本地请求 ID。自动移出时操作者为空，按 `directory:轮次ID` 追溯 |

重命名不改写旧区间。创建查询时从开放记录与研发处表读取当前 ID、名称和版本，连同成员版本保存。调处和同步确认离开见[业务流程](../product/workflows/departments.md)。降回 `0005` 将删除上述三张表，仅限临时库演练。

## M1-03 调处撤权

[迁移 0007](../../apps/server/migrations/versions/0007_调处撤销管理角色.py) 在同一事务中暂存引用账户的六张表的数据，重建账户表并恢复外键引用。保持原账户、版本、凭据摘要和历史记录。旧的停用账户保留角色，升级时不推断过去是否发生过调处。

- `accounts.role` 为空表示没有管理角色，仅允许账户停用且密码哈希为空。调离原处的管理员在归属变更事务中清空角色与密码，递增会话版本并撤销全部会话和未消费链接。一般停用保留角色。
- `account_events` 增加可空的 `request_id`。`admin_revoked_transfer` 与对应成员的 `department_events` 共享请求 ID、生效时间和操作者。完整复查确认离开使用 `directory:轮次ID`。重新授权记为 `admin_regranted`，回到待激活。
- 仅在临时库演练降级。`0006` 不支持空角色，仍有撤权账户时降级将失败并回滚。可降级的库也会丢失账户事件请求 ID。参见[迁移测试](../../apps/server/tests/test_department_migration.py)。

## M2 用量查询与历史明细

[M2-01](#m2-01-时间与人员范围) 已保存查询输入和目标。[M2-02](../../specs/m2/tasks.md#m2-02-完整性与访问控制) 已实现每日覆盖与事件表及索引，沿用 [ADR-0012](../architecture/decisions/ADR-0012-usage-day-coverage.md)。历史事件字段和数值精度按 [ADR-0013](../architecture/decisions/ADR-0013-usage-event-fields.md) 设计。时间语义、计费规则和零值依据由 [C3 明细联调](../contracts/codebuddy-integration.md#c3-成员用量明细)复核。两张历史表独立于报表、查询 ID 和研发处。无采集版本表或有效版本指针。

### 每日完整覆盖

`usage_day_coverage` 只保存达到确认时间并完整提交的自然日。除兼容旧记录的采样起止列外，以下字段均非空。

| 字段 | 来源与约束 |
| --- | --- |
| `id` | 本地整数主键，另设 `UNIQUE (enterprise_id, id)` 供明细引用 |
| `enterprise_id`、`member_id` | 同企业复合外键引用成员，按上游 `userId` 解析本地成员 ID |
| `usage_date` | 企业时区自然日，使用 `YYYY-MM-DD`。E1 取北京时间日期。约束 `UNIQUE (enterprise_id, member_id, usage_date)` |
| `event_count`、`total_consumed` | 当日所属明细的实际行数和十进制合计。行数为非负整数，合计存固定 8 位小数的十进制文本，均无默认值 |
| `collected_at`、`collected_start`、`collected_end`、`evidence` | `collected_at` 保留 UTC 采集结束时间。新记录同时保存实际采样起止时间，旧记录缺少起止列时按 `collected_at` 作为单点范围。`evidence` 为 JSON 文本，字段 `type` 取 `detail` 或 `zero_summary`，`profile` 取采集客户端的 `ReadProfile.version`。禁止存原始响应或游标 |

写入前核对条数、合计和每行的本地日期。已确认无事件的零用量日保留一条覆盖，条数和合计均为零，无子行。有零消耗明细时仍按实际条数保留。缺少覆盖记录表示尚未完整采集，不能按零统计。

### 历史用量事件

`usage_events` 每行对应 `POST /usage/members/detail` 返回的一条纳入计费的 `items[]`。同一覆盖允许多行内容完全相同。按 [E1 实测](../contracts/codebuddy-integration.md#e1-m2-00-00-明细请求与响应)映射以下 25 个顶层字段，表中每行按顺序一一对应。除特别说明外，来源值均按文本保存。

| 上游字段 | 事件列 | 约束与用途 |
| --- | --- | --- |
| `userId`、`userName` | `user_id`、`user_name` | 来源 UUID 必填，须匹配覆盖对应的同企业成员。姓名只反映事件采集时的上游返回 |
| `usageTime` | `usage_time_raw` | 保留非空来源文本，另生成用于时间筛选的 `usage_time` |
| `creditConsumed` | `credit_consumed` | 非空，[固定 8 位小数](#时间与精度)，缺失或无效不得补零 |
| `recordId`、`requestId`、`eventId` | `record_id`、`request_id`、`event_id` | 明细行的标识可重复，`requestId` 取自行内，不能用响应外层请求号替代 |
| `eventType`、`messageId`、`triggerId` | `event_type`、`message_id`、`trigger_id` | 保留事件类型及消息和触发标识 |
| `principalType` | `principal_type` | 按 [C3 计费口径](../contracts/codebuddy-integration.md#e1-m2-00-05-计费口径) 仅保存目标成员的 `user` 事件，排除 `app`，主体缺失或未知时整次失败 |
| `consumptionType` | `consumption_type` | 保留消耗类型，不用于筛选成员用量 |
| `packageId` | `package_id` | 仅保留来源字段，不用于判断归属、筛选或计算用量 |
| `modelName`、`client`、`clientId` | `model_name`、`client`、`client_id` | 保留模型、客户端及应用标识 |
| `appName`、`appType`、`instanceId` | `app_name`、`app_type`、`instance_id` | 保留企业实测的应用和实例信息 |
| `oneidUserId`、`oneidUnionId`、`oneidAliasId`、`oneidUsername` | `oneid_user_id`、`oneid_union_id`、`oneid_alias_id`、`oneid_username` | 保留 OneID 来源字段，不用于账户绑定 |
| `departmentId`、`departmentInfo` | `department_id`、`department_info` | 上游部门标识及可空的 JSON 对象文本。保留对象内的 `departmentId`、`departmentName`、`displayName`、`fullPath`、`parentId`，不关联本地研发处 |

事件表还包含以下本地字段。分页响应整体不入库。

| 本地字段 | 约束与用途 |
| --- | --- |
| `id` | 本地自增整数主键，不按上游标识、内容或哈希建立唯一约束 |
| `enterprise_id`、`coverage_id` | 非空复合外键引用 `usage_day_coverage (enterprise_id, id)`，由覆盖确定成员和日期 |
| `usage_time` | 非空，按 [E1 约定](../contracts/codebuddy-integration.md#e1-m2-00-03-日内与跨零点边界)将无时区的 `usageTime` 从北京时间转为 UTC，保留秒位。建立 `(coverage_id, usage_time)` 索引 |
| `missing_fields` | 非空 JSON 数组文本，列出该行未返回的可选顶层字段名，全部返回时为 `[]`。缺失与显式 `null` 均存 SQL `NULL`，只有缺失的字段列入数组。空字符串原样保留 |

仅允许可选字段为空或缺失。部门对象内部按原键保留缺失、`null` 和空字符串的区别。公开定义中可选的 `projectId`、`sessionId` 未出现在本次样本，暂不设列。后续新增字段按 [C3](../contracts/codebuddy-integration.md#c3-成员用量明细) 复核后再调整映射。响应外层字段、游标、凭据和未核对的扩展属性不落库。

先按权限确定目标，用第一条查询逐人核对所需日期。整日直接使用日合计。首尾不足整日时，针对对应覆盖使用第二条查询，将[实际统计区间](../product/workflows/usage.md#时间和人员范围)的整分钟边界转为 UTC，按半开区间过滤。保留每笔事件，不建分钟汇总表。对同一时段只取其中一种结果。应用层用十进制求和，避免 SQLite 把文本转成浮点数。

```sql
SELECT id, usage_date, event_count, total_consumed,
       collected_at, collected_start, collected_end, evidence
FROM usage_day_coverage
WHERE enterprise_id = :enterprise_id AND member_id = :member_id
  AND usage_date >= :first_date AND usage_date < :end_date_exclusive
ORDER BY usage_date;

SELECT e.usage_time, e.credit_consumed
FROM usage_day_coverage AS c
JOIN usage_events AS e ON e.enterprise_id = c.enterprise_id AND e.coverage_id = c.id
WHERE c.enterprise_id = :enterprise_id AND c.member_id = :member_id
  AND c.id = :coverage_id
  AND e.usage_time >= :start_at AND e.usage_time < :end_exclusive
ORDER BY e.usage_time, e.id;
```

### M2-01 时间与人员范围

[迁移 0008](../../apps/server/migrations/versions/0008_周期与用量查询范围.py) 新增四张表。时间点统一按 UTC、固定六位小数存储，保留上游原始周期文本。表间关联使用同企业复合外键。原始筛选数组的每项由服务端在保存前校验所属企业和权限。

| 表 | 写入与约束 |
| --- | --- |
| `member_departures` | [完整发布](../../apps/server/app/directory/store.py)确认离开时保存当次 `joined_at` 与采样时刻 `departed_at`，包括待分配成员。若连续两次在册且新加入时间晚于上次采样，用新加入时间作为此前经历的离开上界。按企业、成员和离开上界索引 |
| `quota_cycles` | 企业、客户端读取配置版本、档位、模式与三项原始边界共同唯一，重复观测更新最近时间。规范化起止成对可空，按企业和起点索引。无订阅或边界异常时仅留原始观测，不提供选择 |
| `usage_queries` | 保存发起账户、授权处（超管为空）、筛选处、待分配筛选、可空周期 ID、创建时刻、时区和可空确认时间。`requested_member_ids` 用 SQL NULL 表示省略，否则保存经权限校验的原始 JSON 数组，含空数组、重复项及按时间排除的 ID。起点早于实际截点，后者不晚于请求排他终点和创建时刻 |
| `usage_query_targets` | 每个查询内成员 ID、UUID 分别唯一。冻结显示名、在册状态、加入时间未知标记、成员版本、研发处 ID、名称和版本。待分配时三个处字段同时为空 |

旧库逐条回填 `departed` 事件，包括已重新加入的成员。仅对当前不在册且最近一次离开晚于已知加入时间的成员，将该加入时间写入最近一次记录。已被覆盖的历史加入时间保留未知。当前不在册且最后一次在册经历缺少离开记录时，采用本企业最近完整发布的采样时间作为上界，无证据时保持未知。升级后核对[迁移验证](../../apps/server/tests/test_usage_migration.py)中的索引、外键及回填结果。降回 `0007` 会删除上述四张表，仅在临时库演练。

### 查询与报表

[迁移 0009](../../apps/server/migrations/versions/0009_用量每日覆盖与历史事件.py) 保留原 ID 和名单。原查询默认标为 `scope_only`，不会在升级后发起采集。降回 `0008` 会丢失历史两表及查询的状态与结果，仅在临时库演练。

`usage_queries.status` 限定为 `scope_only`、`queued`、`running`、`complete` 或 `failed`。按企业、状态和 ID 建立索引 `ix_usage_query_queue`。排队和运行期间以可空的 `session_digest` 关联原会话摘要，结束时清空。会话过期或记录清理后任务无法通过复核，不依赖会话外键保留查询。摘要不进入响应。仅失败时填写 `failure_reason`，仅成功时保存 JSON 报表 `report`。非空成功查询的 `collected_start` 和 `collected_end` 取所有用到的历史覆盖与远程采样时间的最小值和最大值。

| 表 | 主要字段 | 约束与用途 |
| --- | --- | --- |
| `usage_queries` | 企业、查询 ID、请求范围与实际截点、企业时区与确认时间配置、授权范围、任务状态、采集时间范围、报表快照 | 快照只用于重开原 ID 和下钻。成功时冻结本次汇总和逐人展示结果，失败时无用量结果。禁止把快照用于新查询统计 |
| `usage_query_targets` | 企业、查询 ID、成员及其 UUID、显示名、归属 ID 和名称、版本 | 每次查询每人唯一，保存当时的授权名单与归属。与查询、成员建立同企业复合外键 |

今天和未到确认时间的昨天只在本次成功报表中保留统计结果，不写历史两表。刷新新建报表，不改写已确认日期和旧报表。

## M3-01 预览与确认

[迁移 0010](../../apps/server/migrations/versions/0010_调额预览与确认.py) 只新增表和索引，保留已有周期和用量结果。降回 `0009` 会删除下列全部证据，仅限空调额表的临时库演练。实际约束见[调额模型](../../apps/server/app/quotas/models.py)。

| 表 | 写入与约束 |
| --- | --- |
| `quota_previews` | 同企业关联发起账户、周期、目录轮次和可空研发处。保存接入版本、名单版本、绝对目标、原因、上游请求 ID、创建与到期时刻。有限值为 1–999999999 的整数，不限量数值为空 |
| `quota_preview_items` | 同一预览内成员 ID 与 UUID 各自唯一。冻结姓名、成员版本、逐人原值、限额观测时间、可空的参考用量和处理方式。绝对目标取所属预览，差额按原值和目标计算 |
| `quota_operations` | 每份预览至多一行，复合外键约束企业和发起人与预览一致。企业、发起人和幂等键摘要联合唯一。请求摘要用于重放比对。以任务行持久化排队状态，按企业、状态和排队截止时间索引。排队和失效时首次开始时间均为空 |
| `quota_operation_items` | 仅保存待调整成员，复合外键同时约束任务、所属预览及其逐人成员。任务内成员唯一，[部分索引](#唯一部分索引)约束跨任务占用。确认时 `released_at` 为空，排队失效时记录释放时刻并标为 `not_sent` |
| `quota_audit_logs` | 追加预览、确认和排队失效事件，记录角色、发起账户或系统身份、本地请求 ID 和 UTC 时间。通过预览和任务引用追溯逐人证据。独立于会话和一次性链接，按[保留策略](retention.md#保留期限)长期保留 |

[迁移 0011](../../apps/server/migrations/versions/0011_调额周期复核证据.py) 增加三个可空字段。旧记录未保存这些信息，升级时均保留为空。降回 `0010` 会丢失失效标记和复核证据，只在临时副本演练。

- `quota_previews.cycle_changed_at` 记录确认时首次发现周期不符的 UTC 观测时刻。有值的预览只能重开核对，不能入队。临时读取失败不设置该字段。
- `quota_audit_logs.cycle_observed_at` 和 `cycle_request_id` 随首次确认审计保存本次复核时间和上游请求 ID。缺失或未通过脱敏校验的上游 ID 留空。后续周期读取和同键重放不更新这两个字段。

在[确认事务](../../apps/server/app/quotas/operations.py)内，任务、全部目标占用和确认审计一起提交或回滚。只有事务提交后预览才算已消费，任务失效后仍保留预览引用。首个入队时刻与截止时间从取得写锁后的服务端时钟计算。

### M3-02 调额执行与复核

[迁移 0012](../../apps/server/migrations/versions/0012_调额执行与复核.py) 保留已有预览、确认、占用及原排队时限。新增列对旧记录均为空。存在已开始任务时拒绝降级，以免遗失发送意图。

| 表 | 约束与恢复依据 |
| --- | --- |
| `quota_operations` | `owner` 为单步执行代次，空值表示没有在途步骤。首次领取以原截止时间、排队状态和空开始时间为条件。仅当前代次可提交检查点 |
| `quota_operation_items` | 增加可空的 `note` 记录冲突、未发送或人工结束原因。已核实、冲突、未发送或人工结束时释放占用，回查中与待复核继续占用 |
| `quota_batches` | 按企业引用任务。每批一条发送意图，保留时间、可空的上游请求 ID、写调用结束时间、影响人数和错误。按企业和 `next_check_at` 索引，到期只读回查。尝试次数只增不减 |
| `quota_batch_targets` | 企业、任务、成员为主键，分别以复合外键引用同一任务的批次和执行成员。写前复核与发送意图一同提交，禁止同一执行成员再次关联批次 |
| `quota_audit_logs` | 追加执行、恢复、复核和处置事件。`evidence` 按[契约](../contracts/api-guidelines.md#调额执行与复核)保存批次引用、逐人观测、上游请求 ID 或人工处置材料。数值和操作时间缺失时保留空值 |

[迁移 0013](../../apps/server/migrations/versions/0013_调额写入授权与回查等待.py)保留历史证据，存在已开始的任务时拒绝降级。

- `quota_previews.write_enabled` 记录生成时是否允许写入，旧记录默认为否。执行器启动或确认检查时，旧版未开始的任务转为 `expired`，释放目标，追加 `reconfirm_required` 审计。原预览不会再次开放。
- `quota_previews.audit_cursor` 保存取数前本企业最大的调额审计 ID，无记录时为 0。按成员检索该序号之后人工结束的执行项，避免因时间精度或并发取数接受处置前的原值。
- `quota_batches.retry_not_before` 记录上游要求的最早回查时间，空值表示无额外限制。按企业和非空时刻建立部分索引，人工重新核实时仍受该时限约束。

[迁移 0014](../../apps/server/migrations/versions/0014_调额执行声明与企业限流.py) 只在能确认已获授权时允许远端调额。已有执行记录时拒绝降级。

- `quota_operations.execution_confirmed` 仅在客户端显式声明执行的首次确认中写为真。旧记录默认假，即使预览可写也不补授权。启动时旧队列失效，已开始任务只停止未发部分，已发部分按原意图回查。
- `quota_throttles` 每个企业至多一行。`limits_not_before` 和 `update_not_before` 分别保存调额执行器的 C4、C5 最早请求时刻，空值表示没有限制。升级时将各企业原批次中最晚的 C4 等待时限带入新表。写前复读即使未创建批次也能保存等待提示。并发提示取较晚者。
- `ix_quota_audit_preview` 按 `enterprise_id, preview_id, id` 建立，支持任务详情按企业及预览定位后顺序返回审计。保留原按时间索引。

[临时库升级测试](../../apps/server/tests/test_quota_execution.py)覆盖已有排队记录的升级、独立进程中断、外键和完整性检查。

## 字段与默认值

下表列出影响查询和写入的字段约定。其他列在所属模块实现时补齐字典。未确定的约束由后端维护者在对应迁移前核对。

| 字段或字段组 | 拟议类型与空值 | 默认值与校验 |
| --- | --- | --- |
| `id`、`enterprise_id`、来源 UUID | 本地 ID 用整数，来源 UUID 用文本。企业标识必填 | 业务写入提供企业标识，引用目标必须属于同一企业 |
| 登录邮箱 | 本地账户的登录邮箱及规范化值必填 | 按[开通与邮箱](../product/workflows/accounts.md#开通与邮箱)校验，未开通成员无需邮箱 |
| `sessions.account_id`、密码哈希 | 匿名会话的账户引用、激活前的哈希可空 | 登录与激活按[认证流程](../security/authentication.md)赋值 |
| `department_assignments` | `member_id`、`valid_from` 非空。`department_id`、`valid_to` 可空 | 新开放区间的 `valid_to` 为 `NULL`，结束时严格晚于起点 |
| `usage_events.credit_consumed` | 单条消耗量为非空的 8 位小数文本，所属覆盖非空 | 无默认值，按十进制解析，缺失不能补零 |
| 限额和发送意图 | 有限额度为整数，其他情况保留类型。发送意图在写前落库 | 数值范围按[上游接入](../contracts/codebuddy-integration.md)校验。回查时间和结果独立记录 |
| `quota_operation_items` | `member_id` 非空，`released_at` 允许空 | 建立占用时为空，释放条件见[中断与复核](../product/workflows/quota-adjustment.md#中断与复核) |

## 唯一部分索引

以下 [SQLite 唯一部分索引](https://www.sqlite.org/partialindex.html)中，归属索引由 `0006` 建立，额度索引由 `0010` 建立。成员字段非空。结束归属时要求终点晚于起点。历史导入在事务中另行检查所有区间是否相交。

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

用于筛选和比较的时刻统一存 UTC 固定精度文本。消耗量从上游 JSON 数值直接解析为 `Decimal`，按数值求和、排序后分页，显示时统一舍入。有限额度用整数和范围约束，不限量显式记录类型。

[历史事件和每日覆盖](#m2-用量查询与历史明细)使用 SQLite `TEXT`，以非负、非科学计数法、固定 8 位小数的形式存储。单笔先校验有限性和精度，`0.12` 保存为 `0.12000000`，`0.123456780` 保存为 `0.12345678`。若第 9 位或其后任一位非零，整次查询失败并提示“用量精度异常”，禁止截断或舍入。日合计按每笔精确值相加，已确认零用量存 `0.00000000`。不对上游汇总 `totalUsed` 预先量化。

## 事务

使用本地磁盘，开启 WAL，各连接启用外键和有界忙等待。涉及读取后更新的写入采用短 `BEGIN IMMEDIATE` 事务。锁冲突回滚并重新校验，只重试本地事务。参见 [SQLite WAL](https://www.sqlite.org/wal.html)。

业务对象与入队记录一起提交，远程调用在事务外完成。表重建后核对外键和部分索引，执行[升级检查](../operations/deployment.md#发布)。删除及清理见[保留策略](retention.md)。

M2 按 [ADR-0005](../architecture/decisions/ADR-0005-usage-query-results.md) 将查询输入和结果分开。上游读取期间不逐批写入用量。提交时复核权限、任务所有权和每日覆盖。并发时若该日已提交，复用已有覆盖并据此核算报表，不能向已存在的覆盖追加明细。

全部校验通过后将新增每日覆盖及其明细、报表快照和成功状态一起提交，按 [ADR-0009](../architecture/decisions/ADR-0009-usage-retention.md) 长期保留。全部命中本地时只新增查询及其快照。任一步失败整笔回滚，仅在查询上记录失败状态和脱敏原因。

---

[返回文档首页](../README.md)
