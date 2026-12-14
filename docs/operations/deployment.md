---
title: 部署与发布
status: proposed
owner: 运维维护者
last_reviewed: "2026-12-14"
source_of_truth: "../architecture/system-overview.md"
---

# 部署与发布

## 运行环境

服务以单实例运行，应用版本与数据库迁移版本配对。TLS 由内部入口终结。应用使用本地持久化目录，数据、备份、凭据分开管理。启动检查迁移版本、目录锁、数据库连接、后台心跳。上游可用性单独报告。

## 首次部署

1. 核对[部署配置](configuration.md)、企业标识和持久化目录。准备与目标应用版本对应的迁移。
2. 初始化数据库并检查[约束和索引](../data/schema.md)。由单实例取得目录锁，核实执行器心跳。
3. 在部署端执行只读连接检查，按[开通与邮箱](../product/workflows/accounts.md#开通与邮箱)完成首次全量同步和首位超管激活。
4. 检查同源入口、登录、角色可见范围与当前周期。记录应用、迁移和接入版本。联调证据归入[C1–C5](../contracts/codebuddy-integration.md#企业联调记录)。

## 发布

暂停新任务和写入，等待检查点落库，停止应用。先生成升级前备份，执行 Alembic 迁移，再检查约束、索引、登录、同步、用量和任务恢复。验证通过后开放业务写入。SQLite 重建表时采用 [Alembic 批量迁移](https://alembic.sqlalchemy.org/en/latest/batch.html)。

若迁移或验证失败，保持写入暂停，按[备份与回退](backup-restore.md)恢复。成功后记录[发布版本](../product/scope.md#版本记录)和[A18–A20](../quality/acceptance.md#r6)证据。

## 日常监控

监控最近同步成功时间、上游延迟及失败率、查询缺失数、待核实人数、队列积压、数据库和 WAL 大小及最近备份结果。客户端错误提示提供本地请求 ID，运维可据此关联脱敏事件。

处理异常时按[故障手册](incident-runbook.md)区分本地状态、上游接入和单项任务结果。当前尚未发布应用，运维维护者在 M3 演练时补入实际命令、结果和耗时。

---

[返回文档首页](../README.md)
