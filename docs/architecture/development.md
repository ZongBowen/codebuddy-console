---
title: 开发、构建与变更检查
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-29"
source_of_truth: "system-overview.md"
---

# 开发、构建与变更检查

当前可在 Linux 本地验证 [M0-01 后端启动与数据库迁移](../../specs/m0/tasks.md#m0-01-后端启动与数据库迁移)、[M0-02 只读成员同步](../../specs/m0/tasks.md#m0-02-只读成员同步)、[M0-03 周期、用量和限额读取](../../specs/m0/tasks.md#m0-03-周期用量和限额读取)、[M0-04 接口契约和前端构建](../../specs/m0/tasks.md#m0-04-接口契约和前端构建)、[M1-01 初始化与开通](#m1-01-初始化与开通)、[M1-02 登录与停用](#m1-02-登录与停用)、[M1-03 研发处与调处](#m1-03-研发处与调处)、[M2-00 明细与整日对账](#m2-00-明细与整日对账)、[M2-01 时间与人员范围](#m2-01-时间与人员范围)、[M2-02 完整性与访问控制](#m2-02-完整性与访问控制)、[M2-03 看板与下钻](#m2-03-看板与下钻)、[M3-01 预览与确认](#m3-01-预览与确认)、[M3-02 执行与复核](#m3-02-执行与复核)、[M3-03 联调模拟](#m3-03-企业联调)和 [M3-04 发布与恢复](#m3-04-发布与恢复)。

## 工程目录

| 位置 | 职责与调试入口 |
| --- | --- |
| [`specs/`](../../specs/README.md) | 按里程碑和变更查找规格、设计和任务进度 |
| [`docs/`](../README.md) | 查阅业务规则、技术约束、契约和验证记录 |
| [apps/web](../../apps/web) | 服务状态页、同源请求和浏览器测试。按生成声明核对响应与请求 ID |
| [tools/openapi](../../tools/openapi) | 与应用分开安装和锁定的 TypeScript 类型生成器 |
| [后端入口](../../apps/server/app/main.py) 与 [app/core](../../apps/server/app/core) | FastAPI 生命周期、运行配置、数据目录锁和数据库连接。后续加入请求上下文、身份、事务与错误处理 |
| `apps/server/app/` 下的业务模块 | 按[模块边界](system-overview.md#模块边界)组织，领域测试用固定时钟和模拟适配器 |
| [成员目录](../../apps/server/app/directory)和 [CodeBuddy 适配器](../../apps/server/app/integrations/codebuddy) | 通过模拟上游重放完整分页、跨页变更和错误，检查暂存与发布 |
| [apps/server/migrations](../../apps/server/migrations) | Alembic 迁移，验证空库、已发布版本升级和回退后的业务约束 |

## 依赖管理

| 工程 | 首版基线 | 安装与锁定 |
| --- | --- | --- |
| `apps/server` | Python 3.14、uv | 提交 `pyproject.toml` 和 `uv.lock`，持续集成使用 [`uv sync --locked`](https://docs.astral.sh/uv/concepts/projects/sync/) |
| `apps/web` | Node.js 26 LTS、pnpm、TypeScript 7 | 提交 `package.json` 和 `pnpm-lock.yaml`，持续集成使用 [`pnpm install --frozen-lockfile`](https://pnpm.io/cli/install) |

后端初始化使用 Python 3.14.4 和 uv 0.13.13，依赖版本见 [uv.lock](../../apps/server/uv.lock)。Node.js 和 pnpm 用于前端开发与构建，部署交付前端静态文件，见[运行环境](../operations/deployment.md#运行环境)。

## 工程工具

| 用途 | 后端 | 前端 |
| --- | --- | --- |
| 格式与静态检查 | Ruff 格式化与检查，Pyright 类型检查 | Prettier 格式化，ESLint 检查，`tsc --noEmit` 类型检查 |
| 自动化测试 | pytest | Vitest 单元测试，Playwright 在 Chrome 运行端到端测试 |
| 配置与运行日志 | pydantic-settings、标准库 `logging` | 使用接口返回的请求 ID 定位问题 |

时间处理优先使用语言标准库，遵循[查询区间](../product/workflows/usage.md#时间和人员范围)与[存储精度](../data/schema.md#时间与精度)约定。Git 提交采用 Conventional Commits，涉及需求时在正文标明相关编号。

### TypeScript 与 ESLint 兼容方案

2026-12-14 核对时，[`typescript-eslint` 8.75.0](https://github.com/typescript-eslint/typescript-eslint/blob/v8.75.0/packages/typescript-eslint/package.json) 声明支持 TypeScript `>=4.8.4 <6.1.0`。直接加载 7.0.2 会报错。按[微软的并行安装方案](https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/#running-side-by-side-with-typescript-6.0)，用 pnpm 别名让 ESLint 读取 TS 6 API，应用的 `tsc` 仍使用 TS 7。以下为单独验证过的 `package.json` 片段。

```json
{
  "devDependencies": {
    "typescript": "npm:@typescript/typescript6@^6.0.2",
    "typescript7": "npm:typescript@7.0.2",
    "eslint": "10.17.0",
    "typescript-eslint": "8.75.0",
    "prettier": "3.10.3"
  }
}
```

临时 TS/TSX 样例通过严格依赖安装和锁文件重装。`pnpm exec tsc --version` 返回 7.0.2，`pnpm exec tsc6 --version` 返回 6.0.3。前者检出类型不匹配，ESLint 通过后者的 API 检出未使用变量和未处理的 Promise。类型感知规则受 TS 6 语义限制。升级时核对[官方支持范围](https://typescript-eslint.io/users/dependency-versions/)，复测这些用例和前端构建后再移除别名。

M0-04 按此方案将依赖锁定在[应用锁文件](../../apps/web/pnpm-lock.yaml)。`openapi-typescript` 7.13.0 与 TS 5.9.3 单独使用[工具锁文件](../../tools/openapi/pnpm-lock.yaml)，只将生成的声明交给前端检查，避免影响应用和 ESLint 的依赖解析。

## 构建与调试

### M0-01 本地启动

在 Linux 上从仓库根目录执行。使用本地磁盘上的临时目录，无需企业配置或上游服务。迁移和启动在同一个终端中执行，重启时沿用原来的 `CODEBUDDY_DATA_DIR`。

```bash
cd apps/server
uv sync --locked
export CODEBUDDY_DATA_DIR="$(mktemp -d)"
uv run --locked alembic upgrade head
uv run --locked alembic current --check-heads
uv run --locked alembic check
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 0 --workers 1 --lifespan on
```

当前 `alembic current --check-heads` 应显示 `0014 (head)`。升级前核对[账户迁移](../data/schema.md#m1-01-账户表)、[归属回填](../data/schema.md#m1-03-研发处与归属)、[调处撤权与降级限制](../data/schema.md#m1-03-调处撤权)、[周期与离开记录回填](../data/schema.md#m2-01-时间与人员范围)、[每日覆盖与事件表](../data/schema.md#m2-用量查询与历史明细)、[调额入队约束](../data/schema.md#m3-01-预览与确认)及[执行授权、限流和审计索引](../data/schema.md#m3-02-调额执行与复核)。应用、初始化命令和 Alembic 共用目录锁，运行迁移、初始化或诊断前先停服。`current` 和 `check` 只读现有库，缺库时失败，保留原有日志模式。

数据库检查通过后，日志会显示对应的迁移版本，当前为 `database=ok migration=0014`。等同一进程输出 `Uvicorn running on` 和实际监听地址后，才确认服务就绪。端口绑定失败时见[启动排查](../operations/incident-runbook.md#定位故障)。按 Ctrl+C 关闭后可再次执行启动命令。

### M0-02 模拟成员同步

在 `apps/server` 完成 `uv sync --locked` 后执行。测试自行创建临时文件库和 HTTPX 模拟上游，无需启动服务或配置企业凭据。

```bash
uv run --locked pytest -q tests/test_directory.py tests/test_directory_migration.py
```

[同步测试](../../apps/server/tests/test_directory.py)按企业共享一个 `DirectorySync` 实例，调用 `await service.sync()` 得到已发布的轮次 ID。上游基址、客户端和虚构凭据由测试注入。检查点和采样时间见[目录表](../data/schema.md#m0-02-目录表)。此阶段未接入定时调度，启动服务不会请求上游，也不提供成员 HTTP 路由。

### M0-03 模拟周期、用量和限额读取

在 `apps/server` 完成 `uv sync --locked` 后执行。测试使用固定时钟、虚构 UUID 和 HTTPX 模拟上游，无需数据库、企业凭据或运行中的服务。

```bash
uv run --locked pytest -q tests/test_usage.py
```

[只读测试](../../apps/server/tests/test_usage.py)向 [UsageReader](../../apps/server/app/usage/reader.py) 注入 [CodeBuddyClient](../../apps/server/app/integrations/codebuddy/client.py)。`cycle()` 返回周期观测，空周期的 `window` 为 `None`。`usage()` 接受成员 UUID 和带时区的时间窗口，返回实际区间、分页记录及对账结果。`limits()` 单独读取限额。调试时对照[时间假设](../contracts/codebuddy-integration.md#c2-时间假设)和[四人样例](../product/workflows/usage.md#四人对账样例)。这些服务没有开放 HTTP 路由。

### M0-04 契约和前端构建

以下命令均从仓库根目录执行。使用 Node.js 26、pnpm 12.28.0、Python 3.14 和 uv。浏览器测试使用本机稳定版 Chrome，可用 `CHROME_PATH` 指定 Linux 可执行文件的绝对路径。

首次安装依赖后检查文档和生成结果。只有修改路由或模型时才需要去掉 `--check` 更新生成物。

```bash
uv sync --directory apps/server --locked
pnpm --dir tools/openapi install --frozen-lockfile --strict-peer-dependencies
pnpm --dir apps/web install --frozen-lockfile --strict-peer-dependencies
uv run --directory apps/server --locked python -m scripts.check_docs
uv run --directory apps/server --locked python -m scripts.contracts --check
```

[生成脚本](../../apps/server/scripts/contracts.py)无需数据目录或运行中的服务。执行 `uv run --directory apps/server --locked python -m scripts.contracts` 会写入 [OpenAPI](../contracts/openapi.yaml)、[接口参考](../contracts/api-reference.md)和[前端类型](../../apps/web/src/api/schema.d.ts)。带 `--check` 时在两个临时目录重复生成，再与工作区逐字节比较。生成物缺失、过期或两次结果不同均返回非零退出码。草案的切换见[接口约定](../contracts/api-guidelines.md#生成与切换)。

单独检查前端时依次执行以下命令。Playwright 启动临时库和随机回环端口的单实例服务，测试使用上一步构建的 `apps/web/dist`。

```bash
pnpm --dir apps/web format:check
pnpm --dir apps/web lint
pnpm --dir apps/web typecheck
pnpm --dir apps/web test
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e
```

本地调试可按 [M0-01](#m0-01-本地启动) 在构建完成后启动后端，打开日志中的实际监听地址。应用创建时检测 `apps/web/dist/index.html` 和 `assets/`，两者齐全时提供首页和静态资源。没有构建产物时仍可启动后端并访问 `GET /api/v1/health`。开发时如需热更新，将后端端口改为 8000，在另一个终端运行 `pnpm --dir apps/web dev`，由 Vite 代理 `/api`。

运行 `bash scripts/check.sh` 可从锁文件开始复现[全部本地检查](../../scripts/check.sh)。脚本检查文档、契约、后端静态规则与编译，使用临时目录检查迁移、模型一致性和 pytest，再执行前端各项检查。当前缺少上个发布版，不能据此判断跨版本接口兼容性和发布库升级结果。

### M0-05 企业只读联调

从仓库根目录执行。先运行[模拟联调测试](../../apps/server/tests/test_check_codebuddy.py)。测试只使用临时配置、虚构成员和 HTTPX 模拟上游。常规启动及 `bash scripts/check.sh` 不执行真实联调。

```bash
uv run --directory apps/server --locked pytest -q tests/test_check_codebuddy.py
```

仅在已获授权的目标环境运行[部署端命令](../../apps/server/scripts/check_codebuddy.py)。示例使用[受控文件](../operations/configuration.md#部署输入)和本次 [E1 配置](../contracts/codebuddy-integration.md#e1-只读联调)。`--env-file` 相对 `apps/server` 解析，也可传绝对路径。凭据不要放入命令行。

```bash
uv run --directory apps/server --locked python -m scripts.check_codebuddy --env-file ../../.env --profile e1-20261215
```

2026-12-15 联调时，WSL 连接超时后曾在同机 Windows 的隔离环境中额外安装 `tzdata` 完成复验。现在锁定的运行依赖已包含该包。在 Windows 上从 `apps/server` 使用 `uv.exe run --isolated --locked --no-dev python -m scripts.check_codebuddy --help` 检查启动。在获授权的 E1 环境复验时，将 `--help` 替换为 `--env-file ../../.env --profile e1-20261215`。

Linux 上从仓库根目录执行以下命令可模拟没有系统时区数据的环境。这些检查不读取真实企业配置。

```bash
PYTHONTZPATH="" uv run --directory apps/server --isolated --locked --no-dev python -m scripts.check_codebuddy --help
PYTHONTZPATH="" uv run --directory apps/server --locked pytest -q tests/test_check_codebuddy.py
```

企业联调命令从首页读取两遍全量目录，核对当前周期、未来终点截断、相邻两日与合并窗口、两种限额读取及一个虚构 UUID。混入虚构 UUID 后，在册成员的用量应与同一历史窗口相等，两条路径的限额都应与本轮已知限额一致。只在内存中比较，不连接控制台数据库。

两轮目录一致后，按页序输出通过格式校验且未命中成员名单的请求 ID。目录尚未核实、请求号缺失或被过滤时显示 `—`。非零退出时核对配置、首个失败页或差异人数。零退出只表明本轮样本通过，须另记缺失场景、版本和实际证据。

复现 M0-03 的两种假设可选 `utc-inclusive` 或 `utc-exclusive`，均使用 UTC 且不兼容旧版 `-1`。更换企业或版本时重新核对 C1–C4。运行前确认授权范围包含全量目录和在册成员的用量、限额读取。

### M1-01 初始化与开通

在 `apps/server` 完成 `uv sync --locked` 后执行。以下命令只查看帮助并使用临时 SQLite 库、虚构成员和模拟上游，覆盖 [ADR-0004](decisions/ADR-0004-local-login-email.md) 的账户和目录边界，无需企业配置。

```bash
uv run --locked python -m scripts.bootstrap_admin --help
uv run --locked pytest -q tests/test_accounts.py tests/test_account_migration.py
uv run --locked pytest -q tests/test_directory.py tests/test_directory_migration.py tests/test_check_codebuddy.py
```

[部署命令](../../apps/server/scripts/bootstrap_admin.py)在终端隐藏输入成员 UUID 和登录邮箱，再完整同步并创建待激活账户。实际使用见[首次部署](../operations/deployment.md#首次部署)。[账户服务](../../apps/server/app/accounts/service.py)的 `bootstrap` 与 `open_account` 都要求显式传入 `email`，后者复核 P4。该阶段的测试用夹具模拟已激活的操作者。

### M1-02 登录与停用

在 `apps/server` 按锁文件安装依赖后运行以下检查。测试只使用临时库和模拟企业。部署端实际参数与授权范围见[交付与恢复](../operations/deployment.md#部署端交付与恢复)。

```bash
uv run --locked python -m scripts.deliver_admin --help
uv run --locked python -m scripts.reset_super_admin --help
uv run --locked pytest -q tests/test_reset_super_admin.py tests/test_auth.py tests/test_accounts.py tests/test_account_migration.py tests/test_web.py
```

[部署端账户服务](../../apps/server/app/accounts/deployment.py)复核本轮目录和目标身份。首次激活交付链接，[重新设置超管](decisions/ADR-0006-super-admin-reset.md)直接写入新凭据。[专项测试](../../apps/server/tests/test_reset_super_admin.py)用模拟终端、两页成员目录和本地认证接口验证输入保护、登录、换人、撤销、企业隔离和审计失败回滚。

从仓库根目录按 [M0-04](#m0-04-契约和前端构建) 安装依赖并更新契约后，执行以下命令。浏览器用例临时生成登录密码，[测试服务](../../apps/server/scripts/serve_test.py)绑定随机回环端口，模拟首次手动同步中断、再次同步确认离开。登录页位于 `/login`，服务状态页仍位于 `/`。

```bash
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e
```

[浏览器配置](../../apps/web/playwright.config.ts)每轮生成测试密码，关闭截图、录像、追踪和失败页面快照。认证用例通过[测试助手](../../apps/web/e2e/helpers.ts)输入密码、打开一次性链接。升级 Playwright 时用占位符模拟表单失败、导航失败和导航后断言失败，检查终端和 `error-context.md` 均不含密码或链接片段。

### M1-03 研发处与调处

从仓库根目录按 [M0-04](#m0-04-契约和前端构建) 安装依赖。下列测试使用虚构成员、模拟上游和临时库。

```bash
uv run --directory apps/server --locked pytest -q tests/test_departments.py tests/test_department_migration.py
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e departments.spec.ts
```

[接口测试](../../apps/server/tests/test_departments.py)验证管理员仅能读取本人所在处，拒绝写入时不触发同步。并发用例在两名超管各自取得 SQLite 连接后放行写入。[浏览器测试](../../apps/web/e2e/departments.spec.ts)验证超管选人、冲突和刷新复核、降权预览、管理员只读、撤权后退出与重新授权。Playwright 为账户与研发处分别启动单实例服务，隔离数据和请求限流。核对旧库升级与快照恢复见[迁移测试](../../apps/server/tests/test_department_migration.py)。

### M2-00 明细与整日对账

从仓库根目录运行[明细和对账测试](../../apps/server/tests/test_usage_details.py)及 M0 回归。只读帮助和模拟测试均无需企业配置。

```bash
uv run --directory apps/server --locked python -m scripts.check_codebuddy --help
PYTHONTZPATH="" uv run --directory apps/server --locked pytest -q tests/test_usage_details.py tests/test_usage.py tests/test_check_codebuddy.py tests/test_directory.py
```

仅在获授权的 E1 部署环境使用下列命令。先核对本次授权的企业、日期和成员。用 `C3_CONFIG` 和 `C3_MEMBERS_FILE` 指定[受控文件](../operations/configuration.md#部署输入)的绝对路径，`C3_DAY` 为已结束且零点仍在滚动 90 天内的北京时间日期，格式为 `YYYY-MM-DD`。

```bash
uv run --directory apps/server --locked python -m scripts.check_codebuddy \
  --env-file "$C3_CONFIG" --profile e1-20261215 \
  --detail-date "$C3_DAY" --members-file "$C3_MEMBERS_FILE"
```

未指定 [M3-03](#m3-03-企业联调) 的 `--limits-only` 时，两项明细参数都省略则执行 [M0-05](#m0-05-企业只读联调)，只提供一项时拒绝执行。明细模式只按名单请求这一天的 V2 明细和汇总，不读取目录、周期或限额，不连接业务库。未核对全量目录，输出中不公开请求号。

按[逐人对账规则](../../specs/m2/spec.md#整日逐人对账)查看三组人数。退出码 0 表示全员可核实，金额差异仍按明细减汇总输出。非零时按失败原因检查名单、日期、分页及零值证据。向 [C3](../contracts/codebuddy-integration.md#企业联调记录)追加脱敏结论，模拟结果和企业证据分开记录。

### M2-01 时间与人员范围

从仓库根目录按 [M0-04](#m0-04-契约和前端构建) 准备依赖。以下检查使用临时 SQLite、模拟周期和目录，无需企业配置。

```bash
TZ=UTC PYTHONTZPATH="" uv run --directory apps/server --locked pytest -q tests/test_usage_queries.py tests/test_usage_migration.py tests/test_usage_details.py tests/test_usage.py tests/test_departments.py tests/test_directory.py
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e usage.spec.ts departments.spec.ts
```

[接口测试](../../apps/server/tests/test_usage_queries.py)覆盖 P2、无订阅、自定义时间、排队和调处后重开。[迁移测试](../../apps/server/tests/test_usage_migration.py)从 `0007` 验证多次离开与回归的历史选人、待分配离开回填和跨企业约束。[浏览器测试](../../apps/web/e2e/usage.spec.ts)在独立的临时服务上先取得当前周期，第二次进入用量页模拟无订阅。另用浏览器时钟和模拟接口核对跨期提交、保留历史选择及最近同步时间。按 ID 读取原名单不触发用量采集。可选确认时间见[运行参数](../operations/configuration.md#运行参数)。

### M2-02 完整性与访问控制

在 `apps/server` 完成 `uv sync --locked` 后运行。测试使用临时 SQLite、虚构事件和模拟上游，不需要企业凭据。

```bash
TZ=UTC PYTHONTZPATH="" uv run --locked pytest -q \
  tests/test_usage_collection.py tests/test_usage_history.py \
  tests/test_usage_batches.py tests/test_usage_access.py \
  tests/test_usage_migration.py tests/test_usage_queries.py tests/test_usage_details.py
```

[采集专项](../../apps/server/tests/test_usage_collection.py)用 E1 模拟 HTTP 验证排队、重启、P2 复核、历史复用、滚动起点、采集时刻、零值证据与精度。[历史复用](../../apps/server/tests/test_usage_history.py)验证确认时刻、自然日缺口、分段采样、事件字段与报表契约。[批量与重启](../../apps/server/tests/test_usage_batches.py)用独立连接检查最后 10 人返回前及回滚后的数据库，并在子进程内模拟提交前退出。[权限测试](../../apps/server/tests/test_usage_access.py)复核 300 人整月覆盖、调处、撤权与共享 ID。[迁移测试](../../apps/server/tests/test_usage_migration.py)核对 `0008` 旧名单升级后保持 `scope_only` 及降级恢复。前端按 [M2-01](#m2-01-时间与人员范围) 的浏览器命令检查轮询、失败提示和撤权退出。

[容量回归](../../apps/server/tests/usage_capacity.py)单独运行，每组使用独立进程。测试构造 31 天和 62 天、每人每天 38 笔虚构事件。模拟首次查询上游读取期间同步目录并排入第二次相同查询，事件首批写入后由另一会话请求 `GET /me`。检查两个报表、一次采集的页数、事件数和每日覆盖数，记录从取得 SQLite 写锁至归还连接的耗时及并发响应时间。内存为测试进程峰值，主库体积不含 WAL。四组常规数据每行 5 个字段，最后一组以 350 人、62 天和 25 个字段复测，另查 SQLite 写锁超时次数。

```bash
for days in 31 62; do
  for size in 280 350; do
    uv run --locked pytest -qs tests/usage_capacity.py -k "$size and $days" || exit 1
  done
done
uv run --locked pytest -qs tests/usage_capacity.py -k full-fields
```

### M2-03 看板与下钻

在仓库根目录完成依赖安装后运行。Playwright 使用独立临时库、模拟 E1 和本地生产构建。看板服务只在测试脚本带 `--dashboard` 参数时启用四人样例与模拟限额变更。

```bash
uv run --locked --directory apps/server pytest -q tests/test_dashboard.py tests/test_web.py
pnpm --dir apps/web test
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e dashboard.spec.ts usage.spec.ts
```

[看板接口测试](../../apps/server/tests/test_dashboard.py)验证 P2 和原筛选复用。[浏览器测试](../../apps/web/e2e/dashboard.spec.ts)在两个独立会话内检查 A16–A17，真实调额后回读留待 M3。

### M3-01 预览与确认

完成[依赖安装](#m0-04-契约和前端构建)后从根目录运行。测试使用临时 SQLite 和 HTTPX 模拟上游，无需配置企业接入。浏览器为调额场景单独启动四人样例服务。

```bash
uv run --locked --directory apps/server pytest -q tests/test_quotas.py tests/test_usage.py tests/test_startup.py tests/test_usage_migration.py tests/test_web.py
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e quotas.spec.ts dashboard.spec.ts
```

[接口测试](../../apps/server/tests/test_quotas.py)覆盖权限、选人、限额读取、幂等确认、并发占用、排队失效与确认审计。另在临时副本上验证从 `0010` 升级时保留原任务和占用。[浏览器测试](../../apps/web/e2e/quotas.spec.ts)在服务端已入队后中断确认响应，检查手动重试沿用预览 ID 与原键。本阶段仅本地入队，调度、执行与复核见 [M3-02](../../specs/m3/tasks.md#m3-02-执行与复核)。

### M3-02 执行与复核

完成[依赖安装](#m0-04-契约和前端构建)后从根目录运行。以下用例使用临时 SQLite、虚构成员及模拟上游。无需企业配置。

```bash
uv run --locked --directory apps/server pytest -q tests/test_quota_execution.py tests/test_quotas.py tests/test_startup.py tests/test_dashboard.py tests/test_web.py
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e quotas.spec.ts dashboard.spec.ts
```

[执行与恢复测试](../../apps/server/tests/test_quota_execution.py)覆盖独立连接、按批复核、未知写入、重启与权限。子进程在模拟上游收下首批后退出，父进程用原库核实只读恢复及尾批。临时副本分别从 `0011` 和 `0013` 升至 [`0014`](../../apps/server/migrations/versions/0014_调额执行声明与企业限流.py)，检查旧任务失效、原键重放、回查等待继承和审计查询计划。模拟写入须在新预览上明确确认执行。已有执行记录时拒绝降级。[浏览器服务](../../apps/server/scripts/serve_test.py)在四人样例中按 UUID 保存模拟限额，批量场景有意遗漏一名成员。测试服务仅在四人模拟样例显式开启调额写入。正常服务默认关闭，见[部署输入](../operations/configuration.md#部署输入)。手动复核只读。真实写后可见性见 [M3-03](../../specs/m3/tasks.md#m3-03-企业联调)。

### M3-03 企业联调

从根目录运行以下检查。[C4 复验](../../apps/server/tests/test_check_codebuddy.py)使用 HTTPX 模拟服务，[C5 写入与恢复](../../apps/server/tests/test_quota_execution.py)另用临时 SQLite 和虚构成员。两者均无需企业配置。

```bash
uv run --directory apps/server --locked python -m scripts.check_codebuddy --help
uv run --directory apps/server --locked pytest -q tests/test_check_codebuddy.py tests/test_usage.py tests/test_usage_details.py tests/test_quotas.py tests/test_quota_execution.py
```

仅在获授权的 E1 环境执行下列只读命令。按[部署输入](../operations/configuration.md#部署输入)准备受控配置和名单文件的绝对路径。名单模式只读当前周期及指定成员的两路限额，不核实在册资格，隐藏请求号。只有授权包含完整目录和全员汇总与限额时，才可省略 `--members-file`，此时从首页读两轮完整目录。

```bash
uv run --directory apps/server --locked python -m scripts.check_codebuddy \
  --env-file "$C4_CONFIG" --profile e1-20261215 --limits-only \
  --members-file "$C4_MEMBERS_FILE"
```

退出码 0 表示此次两路限额均完整、已知且逐人一致。显式 `null` 和整数 `-1` 分开计数，按读取配置解释。未出现的字段形态仍须单列。只读命令不执行调额，也不能测量写后延迟。

C5 按[联调设计](../../specs/m3/design.md#m3-03-企业联调)取得环境、指定成员、临时目标和恢复授权。超管用 [P5](../product/roles-and-permissions.md#权限矩阵) 分别预览确认临时调整和恢复，用 P6 核对批次与审计。恢复前复读，原值已恢复时无需再写，出现第三种值时停止。响应未知时按[故障手册](../operations/incident-runbook.md#核实调额任务)只读核实。向 [C4–C5](../contracts/codebuddy-integration.md#企业联调记录)追加脱敏结果，保留未实测项。

### M3-04 发布与恢复

在仓库根目录使用[现有工具链](#工程工具)。以下命令仅用模拟上游、临时库和本机 Chrome。专项覆盖 [A15、A18、A20](../quality/acceptance.md#m3-04-发布前核对) 与 P7。

```bash
uv run --directory apps/server --locked pytest -q tests/test_integration.py tests/test_release.py tests/test_quota_execution.py tests/test_reset_super_admin.py tests/test_startup.py tests/test_web.py
pnpm --dir apps/web build
pnpm --dir apps/web test:e2e integration.spec.ts dashboard.spec.ts
```

[契约检查](../../apps/server/scripts/contracts.py)的 `--check --baseline` 接受本项目生成的旧版 OpenAPI。逐项比较既有路径的公共参数、原操作及组件，删除、必填项、类型或枚举变化会以非零状态退出。旧路径首次添加公共参数也会报告差异。对每个旧操作比较其实际认证要求，操作级 `security` 优先，显式空列表表示不继承全局要求。只新增未启用的认证方案、独立操作、端点和组件允许通过。该比较也会报告描述或可选字段的改动，需人工核对兼容性。首版用 M3-03 开发提交演练，有发布版后改用上个发布版本的文件。

```bash
baseline="$(mktemp)"
git show 56f8522:docs/contracts/openapi.yaml > "$baseline"
bash scripts/check.sh --baseline "$baseline"
```

[本地 systemd 演练](../../scripts/drill-systemd.sh)需要运行中的用户管理器、curl 和前端构建产物。运行 `bash scripts/drill-systemd.sh`。脚本用 `uv sync --locked --no-dev` 在临时目录中安装运行依赖并创建独立数据库，迁移至当前版本后执行[只读检查](../../apps/server/scripts/check_release.py)。先用单独的临时单元模拟检查超时，确认失败后无自动重启。再用临时用户单元沿用[示例单元](../../deploy/codebuddy-console.service)的重启策略及启动超时，启动和重启前均通过 `ExecStartPre` 检查临时库。仅监听回环随机端口，核对进程更换、健康响应、首页、登录页及其 JS 和 CSS，再停服复查。未配置企业，不改动部署单元。正式发布步骤见[部署说明](../operations/deployment.md#发布)。

### 后端检查与构建

在已完成 `uv sync --locked` 的 `apps/server` 中执行。pytest 使用独立临时库和回环地址的随机端口。

```bash
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked pyright
uv run --locked pytest -q
```

后端随源码部署。在独立版本目录的 `apps/server` 中安装运行依赖并检查字节码编译，迁移和服务进程直接调用虚拟环境内的程序，见[部署说明](../operations/deployment.md#运行环境)。

```bash
uv sync --locked --no-dev
.venv/bin/python -m compileall -q app migrations
```

### 后续模块联调

1. 在独立数据目录准备文件数据库和模拟上游。用多连接复核[SQLite 事务](../data/schema.md#事务)。
2. 启动单实例服务，确认迁移版本、目录锁和心跳。以固定样例触发同步，跟踪请求 ID、任务 ID、代次和分页检查点。
3. 从已实现的端点导出契约并生成前端类型。通过 [`@tailwindcss/vite` 插件](https://tailwindcss.com/docs/installation/using-vite)将样式纳入 Vite 构建。验证静态资源同源访问，并检查生产构建中[各类状态提示](../product/pages.md#状态反馈)的样式。
4. 按[测试策略](../quality/test-strategy.md)验证两种管理角色和未开通账户的拒绝路径。只有[企业联调](../contracts/codebuddy-integration.md#企业联调记录)使用目标环境，联调结果单独记录。

## 契约演进

| 内容 | 设计阶段 | 对应功能实现后 |
| --- | --- | --- |
| 本地 API | 在[控制台接口](../contracts/api-guidelines.md)中维护请求、响应、空值、权限、示例和错误 | FastAPI 路由与 Pydantic 模型定义实际字段。生成 `contracts/openapi.yaml`，再生成 TypeScript 类型和接口参考 |
| 数据库 | [数据库设计](../data/schema.md) 记录拟议字段、默认值、可空性、索引、精度与删除行为 | SQLAlchemy 模型描述目标结构，Alembic 迁移记录已发布库的演进。文档保留关系图、约束理由和查询场景 |
| 上游 API | [上游接入](../contracts/codebuddy-integration.md) 区分公开定义、客户端策略和待验证项 | 记录企业版本、验证时间、脱敏样例与契约测试。适配器按已验证的配置转换 |
| 业务规则 | 原始需求与已接受的产品规则，提案标明假设 | 产品规则定义预期，验收记录实现结果。行为不一致时登记差异并修正实现或重新评审规则 |

手写接口与生成结果的交接按[逐端点切换](../contracts/api-guidelines.md#生成与切换)执行。提交时注明受影响的 R、P、C、A 编号。设计阶段核实样例和链接，代码建立后附实现与验证结果。

## 同一次变更需要检查什么

按[SDD 工作流程](../../specs/README.md#工作流程)，从本次规格的通过条件出发，选取下表中适用的检查。把实际运行结果或证据链接写回对应任务，企业联调与正式验收分别更新 C、A 编号下的记录。

| 变更 | 同步修改 | 验证 |
| --- | --- | --- |
| 业务行为或权限 | 对应产品规则、实现与相关 A 编号 | 允许和拒绝路径，后台任务与前端反馈 |
| 本地接口 | 路由、模型、生成契约、调用方和示例 | 对上个发布版比较删除端点、必填项、类型及枚举变化，重新生成后检查工作区差异 |
| 上游接口 | 适配器、脱敏样例、接入记录和受影响的业务流程 | 模拟旧版与新版响应，复核相关 C 编号 |
| 表结构或数据规则 | 模型、迁移、约束说明及升级步骤 | 空库建表、旧库升级、约束和索引检查 |
| 发布和配置 | 部署说明、配置说明、故障处理和版本记录 | 验证升级异常停写、角色、任务与远端观测 |

## 变更示例

假设以后允许取消尚未发送的调额任务。此例不纳入首版范围。

1. 在新变更的 `spec.md` 中写明谁可以取消、允许取消的状态，以及“取消成功”和“已开始发送”两种结果。
2. 在 `design.md` 中说明取消与任务领取的先后关系、冲突响应和成员占用释放方式。在 `tasks.md` 中拆分实现和并发验证任务。
3. 采纳后同步更新调额流程、接口、持久化约束和验收场景。权限或运行步骤发生变化时，再更新权限矩阵或运维文档。

## 变更追溯

以确认调额为例，从 [M3-01](../../specs/m3/tasks.md#m3-01-预览与确认)关联的 [R4](../product/scope.md#范围和需求)和 [P5](../product/roles-and-permissions.md) 找到[预览确认规则](../product/workflows/quota-adjustment.md#预览和确认)、[接口示例](../contracts/api-guidelines.md#调额示例)与[持久化约束](../data/schema.md#持久化约束)。实现见[调额模块](../../apps/server/app/quotas)。交付时把测试结果写入[A11–A15](../quality/acceptance.md#r4)，由[版本记录](../product/scope.md#版本记录)关联发布版本。

---

[返回文档首页](../README.md)
