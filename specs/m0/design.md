---
title: M0 接入和基础工程技术设计
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-15"
source_of_truth: "spec.md"
---

# M0 接入和基础工程技术设计

[规格索引](../README.md) · [规格](spec.md) · 技术设计 · [任务清单](tasks.md)

## 启动和持久化

M0-01 依照[开发指南](../../docs/architecture/development.md)在 `apps/server` 建立 uv 和 FastAPI 工程。由 Alembic 管理 SQLite 结构，部署时升级，启动时检查迁移版本并取得数据目录独占锁。用临时文件库和两个独立进程验证重复启动与锁释放，见[运行环境](../../docs/operations/deployment.md#运行环境)。

- 迁移和应用先将 `CODEBUDDY_DATA_DIR` 中的符号链接和 `..` 解析为实际目录，再用同一路径检查文件、锁定目录和连接 SQLite。在 Linux 上对目录本身取得非阻塞独占锁，持有到数据库连接关闭。启动失败和正常关闭均释放锁。
- 初始迁移只建立 Alembic 版本基线。显式迁移可建库和启用 WAL，`alembic current --check-heads` 和 `alembic check` 只读现有库，缺库时失败。使用同步 SQLAlchemy 连接，按[事务约定](../../docs/data/schema.md#事务)验证 WAL、外键和有界忙等待。
- [Alembic 执行入口](../../apps/server/migrations/env.py)在写迁移前显式执行 `BEGIN IMMEDIATE`，将表、索引和版本更新放入同一事务。以 `0001` 升级到 `0002` 为例，中途失败应回到 `0001` 并能直接重试。只读诊断不取得写锁。
- FastAPI 启动时核对库中版本与迁移脚本的唯一最新版本。检查失败则终止启动，升级须显式执行。日志分别显示数据库检查结果与迁移版本、Uvicorn 监听地址。只有监听成功才确认服务就绪，M0-01 不依赖 HTTP 路由。

## 只读接入

M0-02、M0-03 复用 [CodeBuddy 适配器](../../docs/architecture/system-overview.md#模块边界)。HTTPX 在数据库写事务外等待上游响应。同步 SQLAlchemy 会话按数据库步骤独立创建和关闭，遵循[任务执行与恢复](../../docs/architecture/runtime-flows.md#任务领取和执行)。

- 成员同步使用注入的 HTTPX 客户端，每页 200 人。按企业和轮次分事务暂存，验证响应页号、页大小、逐页实收数、唯一 UUID 和总数。中断时丢弃未发布数据，新一轮从首页开始。用第二个连接检查翻页期间的可见目录和写锁。
- M0-02 模拟验证[全量复查建议](../../docs/product/workflows/accounts.md#企业成员目录)。收齐后才与上一版在册 UUID 比较。若有缺失，再从首页读一遍，按 UUID 集合比较，忽略排序。复查失败或集合不一致时整轮不发布。两次一致时采用复查资料。此策略不能识别两次完全相同的漏报，企业行为仍待 C1 确认。
- 在同一短事务内更新来源资料、在册标记和成功轮次的 UTC 采样时间。按企业与 UUID 沿用本地 ID，离开时保留记录，来源启用状态独立保存。M0 只提供服务层测试入口，不创建账户或管理路由。
- M1 授权就绪前，通过自动化测试或部署端调用只读能力。模拟上游使用虚构数据，真实企业只读联调单列为 M0-05。

### M0-03 读取和对账

- 共用 HTTPX 客户端、认证、业务码和脱敏错误处理。读取周期或查询单页遇到可重试错误时最多再读一次。认证或权限失败、限流或服务端错误未恢复时停止后续批次，避免绕过等待提示。目录仍由同步服务决定是否从首页重读。
- 按[周期边界](../../docs/contracts/codebuddy-integration.md#周期边界)保留原始字段和观测时间。内部使用带时区的左闭右开区间。模拟按整秒查询，开始时固定实际截点，调用方显式指定上游终点是否包含。用固定时钟对比相邻与合并窗口。
- 两种 POST 查询按目标 UUID 去重、分批、翻页，空集合不发请求。核对有效总数、逐页实收、无效名单和未返回成员。异常批次保留可核实的值并记录失败页，跨页冲突的值不参与统计。限额缺失与显式空值分别映射。
- 用量从 JSON 数值直接按十进制解析。按[四人样例](../../docs/product/workflows/usage.md#四人对账样例)核对覆盖、合计和人均。仅在内存中验证接入，不增加查询快照表、管理路由或调额能力。模拟上游按方法和路径检查所有请求，区分 POST 查询与写操作。

## 契约和构建

M0-04 在现有后端入口上增加一个公开的 `GET /api/v1/health`。按[成功响应约定](../../docs/contracts/api-guidelines.md#分页和错误)返回固定的 `data.status`、空 `meta` 和每次生成的 `requestId`，禁止缓存。应用只在有构建产物时提供 `/` 和 `/assets`，静态路由不进入 API 契约，保留未知路径的 404。

按[生成与切换](../../docs/contracts/api-guidelines.md#生成与切换)离线调用应用的 `openapi()`，从同一份定义生成 YAML 和接口参考。类型生成器独立锁定依赖，读取 YAML，`apps/web` 只引用生成声明。用临时目录重复生成，逐文件与仓库副本比较，检查时不覆盖已有文件。

`apps/web` 按[工程工具](../../docs/architecture/development.md#工程工具)分别执行 ESLint、类型检查、Vitest 和 Vite 构建。用 Playwright 和 Chrome 在临时库、回环地址上验证生产构建、同源请求和失败恢复。将迁移、构建和文档检查纳入 [A18](../../docs/quality/acceptance.md#r6)，文档检查覆盖 `AGENTS.md`、`docs/` 和 `specs/` 的相对链接和标题锚点。尚无已发布版本时单列无法执行的升级与兼容性检查。
