---
title: 部署与发布
status: proposed
owner: 运维维护者
last_reviewed: "2026-12-16"
source_of_truth: "../architecture/system-overview.md"
---

# 部署与发布

## 运行环境

首版仅支持 Linux + systemd + uv。部署目标是单台服务器，暂不提供 Docker 镜像或其他部署方式。TLS 由内部入口终结。上线前在目标机核实 CodeBuddy API 连通性、代理要求和依赖获取方式。

- 构建端按[开发指南](../architecture/development.md#m0-04-契约和前端构建)生成静态文件。将整个 `apps/web/dist` 随应用放入版本目录，保留与 `apps/server` 的相对位置，启动前核对 `index.html` 和 `assets/`。由 FastAPI 同源提供，生产服务无需启动 Node.js。
- 部署时在版本目录下的 `apps/server` 执行 `uv sync --locked --no-dev`，确保 Uvicorn 和 Alembic 在生产环境可用。应用、静态文件、依赖锁文件和迁移版本配套发布。
- systemd 使用专用服务账户，工作目录设为该版本的 `apps/server`，通过虚拟环境内 Uvicorn 的绝对路径启动单个 worker。依赖同步和迁移在发布阶段完成，服务重启不重新安装依赖。
- 数据目录独立于版本目录，SQLite 文件保存在本地持久化磁盘。数据、备份、凭据分开管理。启动检查迁移版本、目录锁、数据库连接、后台心跳。上游可用性单独报告。

[M0-01](../../specs/m0/tasks.md#m0-01-后端启动与数据库迁移) 已验证后端基础。设置[数据目录](configuration.md#部署输入)后，停服执行 `.venv/bin/alembic upgrade head` 和 `.venv/bin/alembic current --check-heads`，随后以 `.venv/bin/uvicorn app.main:app --workers 1 --lifespan on` 启动。应用启动时取得目录锁，检查数据库版本和 WAL 模式。按[启动日志](../architecture/development.md#m0-01-本地启动)核对迁移版本和监听地址，监听成功后才确认服务就绪。检查失败时见[故障手册](incident-runbook.md#定位故障)。心跳、上游检查和 systemd 部署演练尚未验证。

[M0-04](../../specs/m0/tasks.md#m0-04-接口契约和前端构建) 可打开 `/` 核对静态资源和[本地响应](../contracts/api-guidelines.md#已实现接口)。若接口响应正常但首页返回 404，检查静态文件是否配套，补齐后重启服务。企业接入和后台心跳需另行检查。

## 首次部署

[M1-01 初始化命令](../../specs/m1/tasks.md#m1-01-初始化与开通)已用全员无邮箱的模拟目录验证。升级至 `0004` 前请备份原库，并确认运行环境的 SQLite 支持 [DROP COLUMN](../data/schema.md#m1-01-账户表)。

1. 核对[部署配置](configuration.md)、企业标识和持久化目录，准备版本目录、虚拟环境和 systemd 服务单元。
2. 停服执行 Alembic 迁移，检查[约束和索引](../data/schema.md)。确认授权后，按下方初始化命令完成只读连接检查、全量同步和首位超管开通。
3. 由 systemd 启动服务，检查目录锁和执行器心跳。按[人工交付](../product/workflows/accounts.md#初始化和人工交付)完成首位超管激活。交付和激活待 M1-02。
4. 检查同源入口、登录、角色可见范围与当前周期。记录应用、迁移和接入版本。联调证据归入[C1–C5](../contracts/codebuddy-integration.md#企业联调记录)。

[M1-01](../../specs/m1/tasks.md#m1-01-初始化与开通) 使用与迁移一致的 `CODEBUDDY_DATA_DIR`。仅在已获授权的 Linux 部署端，从 `apps/server` 执行 `.venv/bin/python -m scripts.bootstrap_admin --env-file /path/to/enterprise.env`，将示例路径替换为[受控配置文件](configuration.md#部署输入)。在支持隐藏输入的终端按提示输入核验过的成员 UUID 和本人确认的登录邮箱。无法关闭回显时命令会退出。命令只向上游读取成员，在本地写入目录和待激活账户。

已有任何账户时停止初始化。全量同步失败时不使用旧目录。登录邮箱为空或格式无效时，核对本地输入后重试。开通失败后，已经完整发布的目录仍然保留。命令不签发链接，也不能恢复账户。详见[初始化和人工交付](../product/workflows/accounts.md#初始化和人工交付)。

## 发布

准备新版本与依赖。暂停新任务和写入，等待检查点落库，通过 systemd 停止服务。生成升级前备份，执行 Alembic 迁移，再切换版本并启动服务。服务单元变更时先执行 `systemctl daemon-reload`。检查约束、索引、登录、同步、用量和任务恢复，验证通过后开放业务写入。SQLite 重建表时采用 [Alembic 批量迁移](https://alembic.sqlalchemy.org/en/latest/batch.html)。

若迁移或验证失败，保持写入暂停，按[备份与回退](backup-restore.md)恢复。成功后记录[发布版本](../product/scope.md#版本记录)和[A18–A20](../quality/acceptance.md#r6)证据。

## 日常监控

监控最近同步成功时间、上游延迟及失败率、查询缺失数、待核实人数、队列积压、数据库和 WAL 大小及最近备份结果。客户端错误提示提供本地请求 ID，运维可据此关联脱敏事件。

处理异常时按[故障手册](incident-runbook.md)区分本地状态、上游接入和单项任务结果。当前尚未发布应用，运维维护者在 M3 演练时补入实际命令、结果和耗时。

---

[返回文档首页](../README.md)
