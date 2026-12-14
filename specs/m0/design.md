---
title: M0 接入和基础工程技术设计
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "spec.md"
---

# M0 接入和基础工程技术设计

[规格索引](../README.md) · [规格](spec.md) · 技术设计 · [任务清单](tasks.md)

## 启动和持久化

M0-01 依照[开发指南](../../docs/architecture/development.md)在 `apps/server` 建立 uv 和 FastAPI 工程。由 Alembic 管理 SQLite 结构，部署时升级，启动时检查迁移版本并取得数据目录独占锁。用临时文件库和两个独立进程验证重复启动与锁释放，见[运行环境](../../docs/operations/deployment.md#运行环境)。

## 只读接入

M0-02、M0-03 复用 [CodeBuddy 适配器](../../docs/architecture/system-overview.md#模块边界)。HTTPX 在数据库写事务外等待上游响应。同步 SQLAlchemy 会话按数据库步骤独立创建和关闭，遵循[任务执行与恢复](../../docs/architecture/runtime-flows.md#任务领取和执行)。

- 成员按轮次暂存。收齐所有页后核对页号、唯一 UUID 数和总数，再与上一完整版本比较并在短事务内发布。中断时丢弃本轮，从首页重试。模拟总人数不变但跨页换人，评估[全量复查建议](../../docs/product/workflows/accounts.md#企业成员目录)能否防止误判。
- 周期、用量与限额按[接入契约](../../docs/contracts/codebuddy-integration.md)分别映射。使用固定时钟、分页样例和[四人对账样例](../../docs/product/workflows/usage.md#四人对账样例)检查边界和缺失。按上游操作语义统计写入次数，区分使用 POST 的查询与调额。
- M1 授权就绪前，通过自动化测试或部署端调用只读能力。模拟上游使用虚构数据，真实企业只读联调单列为 M0-05。

## 契约和构建

M0-04 在后端入口可用后即可开展。按[生成与切换](../../docs/contracts/api-guidelines.md#生成与切换)从实际路由导出 OpenAPI，生成前端类型。`apps/web` 按[工程工具](../../docs/architecture/development.md#工程工具)分别执行类型检查、ESLint 和构建，用最小页面验证同源服务。

重复生成后检查差异。将迁移、构建和文档检查纳入 [A18](../../docs/quality/acceptance.md#r6)，文档检查覆盖 `AGENTS.md`、`docs/` 和 `specs/`。尚无已发布版本时单列无法执行的升级与兼容性检查。
