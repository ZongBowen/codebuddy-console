---
title: 数据库备份与恢复长期规划
status: proposed
owner: 运维维护者
last_reviewed: "2026-12-17"
source_of_truth: "deployment.md"
---

# 数据库备份与恢复长期规划

**2026-12-17 已移出首版，优先级低。** 以下是未来方案。首版不交付每日备份、升级前备份、还原和演练，不承诺数据恢复时限。数据库或磁盘损坏时，长期保留的业务记录仍可能丢失。现阶段升级和故障处置见[发布流程](deployment.md#发布)。

## 创建备份

建议每日和升级前使用 [SQLite 在线备份接口](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)创建独立快照。记录快照时间、应用版本与迁移版本，校验后复制到独立存储。保留期和查阅范围见[保留策略](../data/retention.md)。

## 恢复步骤

备份后的远端变更不会随本地数据库回退。升级验证失败或从备份重建时，按以下顺序操作。

1. 暂停业务写入和新任务领取。保留失败现场，在干净目录恢复匹配的应用版本和数据库快照。
2. 核对版本、数据库完整性、外键与[业务约束](../data/schema.md#唯一部分索引)。不满足条件时保持暂停，检查备份版本或换用已验证快照。
3. 在执行器恢复领取前，按[从备份恢复](../product/workflows/quota-adjustment.md#从备份恢复)隔离旧写任务。撤销旧会话和未消费令牌。
4. 对照本地角色与最新企业资格完成复核。逐项只读比对远程限额，核对待处理任务、实际观测与备份状态，记录审计缺口。
5. 检查登录、同步、用量和只读任务恢复。复核差异并记录结论后按[发布流程](deployment.md#发布)开放业务。仍不确定的目标按[故障手册](incident-runbook.md)处置。

## 校验与记录

对恢复副本执行以下检查。第一条应仅返回 `ok`，第二条应无违规记录。

```sql
PRAGMA integrity_check;
PRAGMA foreign_key_check;
```

从 `0006` 起核对 `uq_assignment_open` 仍为唯一部分索引。以下查询应返回零行，再抽查调处前后区间连续、操作记录和研发处在册人数。详细约束见[研发处与归属](../data/schema.md#m1-03-研发处与归属)。

```sql
SELECT m.enterprise_id, m.id
FROM members m LEFT JOIN department_assignments a
  ON a.enterprise_id = m.enterprise_id AND a.member_id = m.id AND a.valid_to IS NULL
GROUP BY m.enterprise_id, m.id HAVING count(a.id) <> 1;
```

未来启用备份后，记录数据库和备份体积。恢复时按备份内的早期查询 ID 核对原采样时间、归属、汇总和逐人明细，确认无需请求上游用量接口。备份后新增的查询计入恢复缺口。

演练时另核对额度占用索引。使用模拟上游覆盖“备份时排队，备份后已写成功”的任务，恢复期间该任务的远程写入次数应为零。

| 演练项目 | 记录内容 | 当前状态 |
| --- | --- | --- |
| 版本回退 | 应用及迁移版本、备份标识、检查结果、验证人和耗时 | 待演练 |
| 远端核实 | 成员范围、观测和差异、待核实记录、审计缺口、开放写入时间 | 待演练 |

企业运维在备份功能排期后 确定允许的数据缺口和恢复时间。演练结果关联[A19](../quality/acceptance.md#r6)和[版本记录](../product/scope.md#版本记录)。

---

[返回文档首页](../README.md)
