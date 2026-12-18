---
title: M0 接入和基础工程任务清单
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-17"
source_of_truth: "spec.md"
---

# M0 接入和基础工程任务清单

[规格索引](../README.md) · [规格](spec.md) · [技术设计](design.md) · 任务清单

按[交付计划](../../docs/product/scope.md#交付计划)拆分。M0-01 提供后端入口，之后可分别推进只读接入和 M0-04。M0-05 在本地只读验证后开展。勾选时附测试位置和实际结果，企业联调和验收结论链接到对应专题。

## M0-01 后端启动与数据库迁移

范围为 R6、A18 的基础部分。参考[开发指南](../../docs/architecture/development.md)、[持久化约束](../../docs/data/schema.md#事务)和[部署要求](../../docs/operations/deployment.md#运行环境)。

- [x] 在 `apps/server` 建立 uv 项目、FastAPI 应用入口、最小配置和 Alembic 迁移环境。提供本地启动检查，能辨认应用状态与数据库迁移版本。
- [x] 用临时目录从空库应用迁移，重复升级后版本不变。验证未迁移或版本不匹配时启动失败，迁移后启动、关闭、再次启动均成功。测试无需企业凭据，也不访问上游。
- [x] 在独立进程中验证同时使用同一数据目录的第二个实例被拒绝，第一个实例关闭后可以重新启动。
- [x] 记录可复现的安装、迁移、启动、静态检查和 pytest 命令。仅交付后端基础，不展开前端页面、账户、同步或额度功能。
- [x] 回归验证符号链接后接 `..` 时目录锁和数据库路径一致，Alembic 诊断命令不建库、不改日志模式，端口占用时不误报服务就绪。

2026-12-14 在 Linux 上完成本地验证，复现步骤见[构建与调试](../../docs/architecture/development.md#构建与调试)。

- [迁移与启动测试](../../apps/server/tests/test_startup.py)验证空库连续升级两次均为 `0001 (head)`，多连接启用 WAL、外键和 5 秒忙等待。缺库、迁移版本缺失或不匹配、WAL 未启用时均拒绝启动。
- [路径与诊断回归测试](../../apps/server/tests/test_startup.py)核对实际数据库文件与目录锁。版本查询和结构检查在缺库时失败，保留已有库的 DELETE 日志模式，检查空文件时不创建版本表。
- [独立进程测试](../../apps/server/tests/test_single_instance.py)验证数据库检查通过后以 `Uvicorn running on` 确认监听成功。端口占用时进程退出且无就绪提示。第二个实例因目录占用退出，首个进程关闭后新进程可启动。
- pytest 共 15 项通过，含 7 项新增回归测试。Ruff 格式和规则检查、Pyright、`alembic check` 均通过。分别用 `uv sync --locked` 和 `uv sync --locked --no-dev` 安装依赖，仅含运行依赖的环境通过字节码编译、迁移、启动和关闭检查。

无已发布版本可验证跨版本升级。未执行企业联调、systemd 部署演练或 A18 正式验收。业务表约束、接口契约和前端构建留给后续任务。

## M0-02 只读成员同步

关联 R1、P3、C1 和 A04 的目录部分。参考[成员目录](../../docs/product/workflows/accounts.md#企业成员目录)、[接入契约](../../docs/contracts/codebuddy-integration.md)和[任务恢复](../../docs/architecture/runtime-flows.md)。

- [x] 在模拟上游提供 280 人和 350 人两组目录。每页 200 人时都应拉取两页，完整后一次发布，重复同步不增加重复成员或自动开通账户。
- [x] 第二页失败、重复或计数漂移时保留旧目录及原采样时间。模拟跨页换人且总人数不变，验证从首页复查一致、不一致和失败三种结果，记录复查建议的适用范围。
- [x] 在 M1 登录授权可用前，通过测试或部署端入口验证同步，避免暴露无鉴权的管理接口。

2026-12-14 在 Linux 上使用 HTTPX 模拟上游、虚构成员和临时 SQLite 库完成[本地验证](../../docs/architecture/development.md#m0-02-模拟成员同步)。

- [同步测试](../../apps/server/tests/test_directory.py)验证 280 人按 200 + 80、350 人按 200 + 150 读取。第二页请求期间，另一连接可取得写锁且只能读到上一版目录。重复同步保留成员 ID，未开通账户。模拟上游只收到成员 GET 请求，本地成员查询和同步路由均返回 404。
- [跨页换人测试](../../apps/server/tests/test_directory.py)中，1 号离开、281 号加入，两页拼接后仍有 280 个不同 UUID，却遗漏 201 号。复查名单不同或复查中断时保留旧目录和采样时间。两次 UUID 集合一致时才确认离开，重新加入沿用本地 ID。首次同步和两次相同的漏报仍有局限，见[复查建议](../../docs/product/workflows/accounts.md#企业成员目录)。
- [迁移测试](../../apps/server/tests/test_directory_migration.py)验证从 `0001` 升级至 `0002`、唯一约束、跨企业外键、临时库回退和再次升级。同步测试覆盖发布中途回滚及恢复第一页暂存后的备份，恢复副本通过完整性和外键检查，再同步从首页开始。
- 目录专项 28 项、后端全量 43 项通过。Ruff 格式和规则检查、Pyright、`alembic check`、文档相对链接和锚点检查通过。锁文件安装通过，仅含运行依赖的环境通过字节码编译、迁移、启动和关闭检查。

2026-12-15 评审修复后新增 12 项回归测试。目录专项 40 项、后端全量 55 项通过，Ruff 格式和规则检查、Pyright、`alembic current --check-heads` 和 `alembic check` 均通过。

- [x] [同步取消测试](../../apps/server/tests/test_directory.py)验证单个等待者取消不影响其他调用方，最后一个等待者取消时等待数据库线程和轮次清理完成后才释放目录锁，收尾期间的新调用从首页重启。
- [x] [迁移中断测试](../../apps/server/tests/test_directory_migration.py)分别在创建 `members` 和更新版本号前中断，验证保留 `0001`、无残留业务表并能重试升级。另在临时内存库执行离线升级 SQL，版本为 `0002`，外键检查通过。
- [x] [C1 模拟测试](../../apps/server/tests/test_directory.py)验证无效 `joinedAt` 不改变目录与采样时间。HTTP 429 响应头 `Retry-After` 为空时停止，缺失时按默认 1 秒退避并重试一次。

[C1 企业联调](../../docs/contracts/codebuddy-integration.md#企业联调记录)留给 M0-05。[A04 正式验收](../../docs/quality/acceptance.md#r1)及 P3 授权、登录和会话撤销待 M1 验证。

## M0-03 周期、用量和限额读取

关联 R3、R4 和 C2–C4 的只读部分。参考[周期边界](../../docs/contracts/codebuddy-integration.md#周期边界)与[用量样例](../../docs/product/workflows/usage.md#四人对账样例)。

- [x] 模拟正常周期、空周期和异常边界。用周期末秒事件核对相邻窗口与合并查询，单列时间边界假设。
- [x] 分批翻页区分明确为零、未返回、无效成员和分页不完整。用四人样例核对完整与部分合计及人均值。
- [x] 在用量汇总和限额查询中区分有限、不限量和未知。上述测试中远端写请求数为零。

2026-12-15 在 Linux 上以固定时钟、虚构 UUID 和 HTTPX 模拟上游完成[本地验证](../../docs/architecture/development.md#m0-03-模拟周期用量和限额读取)。[专项测试](../../apps/server/tests/test_usage.py)共 54 项通过，后端全量 109 项通过。

- C2 覆盖按订阅日切分、自然月、空周期和异常边界。两种[终点假设](../../docs/contracts/codebuddy-integration.md#c2-时间假设)下，相邻窗口分别为 3、4，合并为 7。末秒只计入前一窗口，未来终点按查询开始时固定的截点读取。
- C3 完整时为 4/4、合计 20.00、人均 5.00。乙处成员未返回时为 3/4、已获得 12.75，无人均值。另测明确零值、无效名单、截断、中断、跨页冲突与总数同时变化、十进制小额求和及无可验证结果。
- C4 两种读接口均将显式 `null` 识别为不限量，缺失、旧版 `-1` 和异常值为未知。501 个 UUID 默认分两批。认证失败或限流未恢复时停止后续批次。模拟上游只收到周期 GET 与两种查询 POST，写请求为 0。
- `uv sync --locked`、Ruff 格式和规则检查、Pyright、字节码编译均通过。临时库升级后为 `0002 (head)`，`alembic current --check-heads` 和 `alembic check` 通过。文档相对链接和锚点检查通过。

2026-12-15 评审修复后新增 12 项[回归测试](../../apps/server/tests/test_usage.py)。修复前 11 项失败、1 项成功，修复后全部通过。M0-03 专项 66 项、后端全量 121 项通过，Ruff 格式和规则检查、Pyright 均通过。

- [x] CR-001 分页参数错误与跨页冲突同时出现时，用量和限额报告均撤回冲突值。模拟前页用量为 5 和 2，撤回 5 后仅计入 2。
- [x] CR-002 429 或 503 后重试超时、业务码异常或字段无效时只发出两次请求，停止后续批次。重试成功时可继续下一批。
- [x] CR-003 人均计算保留小额用量。两人分别消耗 `0.01` 和 `1e-32` 时，按半偶舍入保留两位小数得到 `0.01`。

[C2–C4 企业只读联调](../../docs/contracts/codebuddy-integration.md#企业联调记录)留给 M0-05，时间精度、实际终点、历史覆盖、批量和企业版本差异待核实。未执行[正式验收](../../docs/quality/acceptance.md#r3)或 C5 写入。

## M0-04 接口契约和前端构建

关联 R6、A18。参考[契约切换](../../docs/contracts/api-guidelines.md#生成与切换)和[前端工具链](../../docs/architecture/development.md#工程工具)。后端入口可用后即可开始。

- [x] 从实际路由导出 OpenAPI 和接口参考，独立生成前端类型。相同输入重复生成无差异，未实现的接口保留草案状态。
- [x] 在 `apps/web` 验证锁文件安装、ESLint、TS 7 类型检查、测试和 Vite 构建。用最小页面验证同源静态资源、只读 `GET /api/v1/health` 和失败重试，检查无构建产物及未知 API 的行为。
- [x] 将文档链接、生成结果、迁移与构建检查做成可重复运行的命令，记录哪些 A18 条件仍需已发布版本才能验证。

2026-12-15 在 Linux 上按[开发指南](../../docs/architecture/development.md#m0-04-契约和前端构建)运行 [`bash scripts/check.sh`](../../scripts/check.sh) 通过。使用临时 SQLite 库、回环地址和 Chrome 159，未访问企业服务。

- [首份契约](../../docs/contracts/openapi.yaml)的 `info.version` 为 `0.1.0`，仅包含本地响应检查。业务端点保留在[草案目录](../../docs/contracts/api-guidelines.md#接口目录)。OpenAPI、[接口参考](../../docs/contracts/api-reference.md)和[前端声明](../../apps/web/src/api/schema.d.ts)重复生成两次，与工作区逐字节一致。
- [后端专项 7 项](../../apps/server/tests/test_web.py)、全量 128 项通过。验证生成物缺失或过期时报错且不覆盖文件、文档断链与失效锚点、无前端产物启动、未知接口 404 和健康接口拒绝 POST。文档相对链接与标题、uv 锁文件安装、Ruff、Pyright 和字节码编译均通过。空库升级至 `0002 (head)`，Alembic 版本与结构检查通过，[迁移回归](../../apps/server/tests/test_directory_migration.py)覆盖外键和唯一约束。
- 使用 Node.js 26.15.0、pnpm 12.28.0，应用与生成工具分别通过冻结锁文件安装。Prettier、ESLint、TS 7.0.2 类型检查、[Vitest 7 项](../../apps/web/src/api/health.test.ts)和 Vite 生产构建通过。临时反例中 TS 7 检出不符合生成声明的状态值，使用 TS 6 API 的 ESLint 检出未使用变量与未处理的 Promise。
- [Playwright 2 项](../../apps/web/e2e/health.spec.ts)通过。首页、脚本、样式和 API 同源，页面显示实际请求 ID。模拟 503 时保留上次成功记录，键盘重试后 ID 更新。另验证 Vite 开发代理可访问本地接口。

2026-12-15 评审修复。补充回归用例后，修复前 Vitest 4 项失败、Playwright 3 项失败。修复后 `bash scripts/check.sh` 全部通过，含后端 128 项、Vitest 11 项和 Playwright 4 项。另在 Chrome 连续运行 3 轮，12 次均通过。

- [x] CR-001 [浏览器测试](../../apps/web/e2e/health.spec.ts)验证收到同源 302 时不请求跳转目标，提示重试，上次成功时间和请求 ID 保持不变。
- [x] CR-002 [响应校验测试](../../apps/web/src/api/health.test.ts)验证拒绝 `text/plain`、`application/jsonp` 和缺少媒体类型的 JSON，接受带字符集参数、大小写混合的 `application/json`。
- [x] CR-003 [键盘测试](../../apps/web/e2e/health.spec.ts)仅用一次 Tab 定位按钮。收到 503 后直接按 Enter 可重试，成功后焦点仍在按钮。请求进行中按 Enter 和空格不会重复发送。

尚无上个发布版，未比较端点删除、必填项、类型与枚举变化，也未从已发布数据库升级。[A18 正式验收](../../docs/quality/acceptance.md#r6)留给 M3，企业只读联调留给 M0-05。

## M0-05 企业只读联调

按[企业联调记录](../../docs/contracts/codebuddy-integration.md#企业联调记录)核对 C1–C3、C4 只读部分。仅在已授权的目标环境执行。

- [x] 用模拟上游验证部署端只读联调命令，覆盖成功、配置与读取失败、对账差异和脱敏输出。与企业实测分别记录。
- [x] 复现 E1 日期、分页与旧版限额差异，验证按配置适配及默认行为隔离。
- [x] 核对网络、企业版本和只读能力。逐项记录脱敏样本、预期与实际差异及对应回归测试。未具备条件的项目保留“待联调”。
- [x] 对照 M0 完成依据列明已验证项和缺口。C5 写入属于 M3，不在本阶段执行。

2026-12-15 完成 [E1 只读联调与差异记录](../../docs/contracts/codebuddy-integration.md#e1-只读联调)。按[部署端命令](../../docs/architecture/development.md#m0-05-企业只读联调)在已授权环境读取，未写入企业或本地业务库。WSL 首轮可达，后续出现连接超时。同机 Windows 隔离环境复验通过。接口版本为 `/api/v1`，企业发行版本未在响应中暴露，待部署维护者确认。

| [M0 完成依据](spec.md#完成依据) | 已验证 | 缺口与后续 |
| --- | --- | --- |
| C1 目录 | 两轮各 200 + 91 人，UUID 集合一致。291 人均未返回邮箱字段 | 同名、禁用、离开、跨页换人只有模拟证据。[R1 变更记录](../../docs/product/scope.md#范围和需求)已明确登录邮箱由本地设置 |
| C2 时间 | 周期末秒与下期相邻。北京时间整日相加与合并值逐人一致，UTC 对照仅 87/291 一致 | 历史日内查询无法可靠表达。秒级事件、上游刷新截点、空周期和自然月待联调 |
| C3 用量 | 291 人全部返回，当前段 46 个明确零值。分批复验 30 天和 90 天前的两个整日，虚构 UUID 与缺失分开处理 | 历史覆盖起点、离职样本、最大批量待联调。2026-12-17 已确认 [M2 整次查询规则](../../docs/product/workflows/usage.md#查询与完整性) |
| C4 读取 | 有限 289 人、不限量 2 人，两路逐人一致。虚构 UUID 也可得到限额行 | 不能靠限额判断在册。显式 `null` 待联调，写后延迟复验与 C5 留给 M3 |
| 基础工程与 A18 | M0-01 至 M0-04 已验证启动、迁移、模拟目录发布、接口生成和同源构建 | 无已发布版可比较升级与兼容性。未执行 A04、A18 等正式验收或版本发布 |

**本地验证。** [联调命令与配置隔离](../../apps/server/tests/test_check_codebuddy.py)新增 13 项通过，连同[目录](../../apps/server/tests/test_directory.py)、[迁移](../../apps/server/tests/test_directory_migration.py)和[用量](../../apps/server/tests/test_usage.py)专项共 119 项通过。均使用虚构数据，未访问真实企业。

在 Linux 上指定本机 Chrome 159 及其运行库后，[全量检查](../../scripts/check.sh)通过。后端 pytest 141 项、Vitest 11 项、Playwright 4 项全部通过。文档链接与锚点、契约重复生成、锁文件安装、Ruff、Pyright、字节码编译、临时库迁移至 `0002 (head)` 及结构检查、前端格式与静态检查、TS 7 类型检查和 Vite 生产构建均通过。

2026-12-16 评审修复。[联调专项测试](../../apps/server/tests/test_check_codebuddy.py)新增 11 项，修复前 11 项失败、原有 13 项通过。修复后在 Linux 设置 `PYTHONTZPATH=""`，专项 24 项和后端全量 152 项全部通过。

- [x] CR-001 受控文件末尾的企业标识或凭据引号未闭合时，命令以 1 退出，模拟上游收到 0 个请求。
- [x] CR-002 混合样本中在册成员的同窗口用量变化、汇总限额变化、限额查询缺字段或读数变化，均使核对失败。
- [x] CR-003 首页回显后续页成员 UUID、后续查询回显、初读重试、认证及查询失败时，输出均不含成员 UUID。有效的独立请求号仍可见。
- [x] CR-004 运行依赖锁定 `tzdata` 2026.6。Linux 和 Windows 仅安装锁定运行依赖的隔离环境均通过 [`--help` 启动检查](../../docs/architecture/development.md#m0-05-企业只读联调)，Linux 无系统时区数据时成功收集专项 24 项。

`uv lock --check`、`uv sync --locked`、Ruff 格式与规则、Pyright、字节码编译和文档链接检查均通过。本轮只使用模拟上游和临时配置，未重跑企业联调或正式验收。12 月 15 日的实测记录保留原结论。
