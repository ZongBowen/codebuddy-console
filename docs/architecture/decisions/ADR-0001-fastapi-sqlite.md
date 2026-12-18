---
title: ADR-0001 FastAPI、SQLite 与单机部署
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-17"
source_of_truth: "../../product/scope.md"
---

# ADR-0001 FastAPI、SQLite 与单机部署

## 背景

首版服务一个企业，需要同源网页、API、后台任务和可演练的升级回退。参见[R6](../../product/scope.md#范围和需求)。

2026-12-17 [R6 调整](../../product/scope.md#范围和需求)将数据库备份及还原演练移出首版，以下相关内容仅适用于长期规划。单机架构决定不变。

## 候选方案

比较单机 FastAPI 加 SQLite 与应用多实例加独立数据库。前者减少部署组件，后者便于分散处理负载和扩展写入能力。

## 决定

首版按[系统架构](../system-overview.md)运行单个 Uvicorn worker，数据文件放本地磁盘。部署时应用与 Alembic 迁移版本配对。

## 理由

由同一应用提供网页与 API，任务记录可与业务对象同事务提交。运维可针对单一数据目录实施[备份与恢复](../../operations/backup-restore.md)。

## 代价

单机停机影响服务。并发写入需要控制事务长度，远端调用与数据库写事务分开。

## 复评条件

后端与运维在 M2 测量写锁等待和队列积压。出现多实例需求或持续写入瓶颈时，按[扩展条件](../runtime-flows.md#扩展条件)复评。

## 替代关系

无。与[ADR-0003](ADR-0003-background-jobs.md)配合。

---

[返回文档首页](../../README.md)
