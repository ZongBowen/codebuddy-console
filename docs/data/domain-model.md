---
title: 领域模型与对象关系
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-19"
source_of_truth: "../product/scope.md"
---

# 领域模型与对象关系

一个企业成员最多关联一个控制台账户，可拥有多条先后生效的研发处归属。一次用量查询冻结成员集合，成功时冻结展示结果，失败时没有用量结果。同一企业的每位成员每天至多一条完整覆盖，每条覆盖关联零到多条用量事件。一次额度预览最多产生一个执行任务，任务下有多个批次和逐人结果。一次远程调额写请求对应一条批次记录，回查保留独立观测时间。

## 领域关系

```mermaid
erDiagram
    MEMBER ||--o| ACCOUNT : "开通"
    MEMBER ||--o{ ASSIGNMENT : "归属历史"
    DEPARTMENT o|--o{ ASSIGNMENT : "归属目标"
    USAGE_QUERY ||--o{ QUERY_TARGET : "冻结本次名单和归属"
    MEMBER ||--o{ QUERY_TARGET : "本次目标"
    MEMBER ||--o{ USAGE_DAY_COVERAGE : "每日完整覆盖"
    USAGE_DAY_COVERAGE ||--o{ USAGE_EVENT : "逐条计量"
    QUOTA_PREVIEW ||--o{ PREVIEW_ITEM : "预览明细"
    MEMBER ||--o{ PREVIEW_ITEM : "目标成员"
    QUOTA_PREVIEW ||--o| QUOTA_OPERATION : "首次确认"
    QUOTA_OPERATION ||--o{ QUOTA_BATCH : "分批"
    QUOTA_OPERATION ||--|{ OPERATION_ITEM : "逐人结果"
    QUOTA_BATCH o|--o{ OPERATION_ITEM : "实际发送"
    MEMBER ||--o{ OPERATION_ITEM : "占用与释放"
```

| 对象 | 身份与生命周期 |
| --- | --- |
| 企业与接入配置 | 企业限定对象范围。配置版本标识一次读取、预览或任务依赖的接入条件 |
| 目录与成员 | 一次同步暂存多页，完整后发布目录代次。UUID 识别来源成员，本地 ID 供业务引用。详见[成员同步](../product/workflows/accounts.md) |
| 账户与组织 | 登录账户、企业成员资格和[研发处归属](../product/workflows/departments.md)独立变化。归属记录可指向空研发处 |
| 周期与查询 | 周期限定统计区间。[新查询](../product/workflows/usage.md#本地读取与刷新)按授权成员和自然日选取历史或实时用量，快照只用于重看和下钻 |
| 每日覆盖与事件 | 覆盖唯一标识已确认的成员自然日。无事件的已知零用量仍有覆盖，重复明细按实际条数保留。未确认日期不写历史两表 |
| 预览与执行 | [调额](../product/workflows/quota-adjustment.md)区分候选成员和执行成员。未发送的执行目标可没有发送批次 |
| 后台任务与审计 | [执行器](../architecture/runtime-flows.md)通过业务对象定位工作。审计事件串联动作、操作者、目标、请求及观测时间 |

物理表、精度和索引见[持久化设计](schema.md)。过期与归档见[数据保留](retention.md)。

---

[返回文档首页](../README.md)
