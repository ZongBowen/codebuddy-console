---
title: 部署与发布
status: proposed
owner: 运维维护者
last_reviewed: "2026-12-29"
source_of_truth: "../architecture/system-overview.md"
---

# 部署与发布

## 运行环境

首版仅支持 Linux + systemd + uv。部署目标是单台服务器，暂不提供 Docker 镜像或其他部署方式。TLS 由内部入口终结。上线前在目标机核实 CodeBuddy API 连通性、代理要求和依赖获取方式。

- 构建端按[开发指南](../architecture/development.md#m0-04-契约和前端构建)生成静态文件。将整个 `apps/web/dist` 随应用放入版本目录，保留与 `apps/server` 的相对位置，启动前核对 `index.html` 和 `assets/`。由 FastAPI 同源提供，生产服务无需启动 Node.js。
- 部署时在版本目录下的 `apps/server` 执行 `uv sync --locked --no-dev`，确保 Uvicorn 和 Alembic 在生产环境可用。应用、静态文件、依赖锁文件和迁移版本配套发布。
- systemd 使用专用服务账户，工作目录设为该版本的 `apps/server`，通过虚拟环境内 Uvicorn 的绝对路径启动单个 worker。依赖同步和迁移在发布阶段完成，服务重启不重新安装依赖。
- 数据目录独立于版本目录，SQLite 文件保存在本地持久化磁盘。数据与凭据分开管理。启动检查迁移版本、目录锁、数据库连接、后台心跳。上游可用性单独报告。

[M0-01](../../specs/m0/tasks.md#m0-01-后端启动与数据库迁移) 已验证后端基础。设置[数据目录](configuration.md#部署输入)后，停服执行 `.venv/bin/alembic upgrade head` 和 `.venv/bin/alembic current --check-heads`，随后以 `.venv/bin/uvicorn app.main:app --workers 1 --lifespan on` 启动。应用启动时取得目录锁，检查数据库版本和 WAL 模式。按[启动日志](../architecture/development.md#m0-01-本地启动)核对迁移版本和监听地址，监听成功后才确认服务就绪。检查失败时见[故障手册](incident-runbook.md#定位故障)。[本机演练](#本机演练)覆盖 systemd 用户服务。目标机的系统服务、入口代理、后台心跳和上游检查须单独验证。

[M0-04](../../specs/m0/tasks.md#m0-04-接口契约和前端构建) 可打开 `/` 核对静态资源和[本地响应](../contracts/api-guidelines.md#已实现接口)。若接口响应正常但首页返回 404，检查静态文件是否配套，补齐后重启服务。企业接入和后台心跳需另行检查。

### 单实例服务单元

[systemd 示例](../../deploy/codebuddy-console.service)使用专用账户 `codebuddy`、版本链接 `/opt/codebuddy-console/current` 和回环端口 8000。由部署维护者按现场调整。将应用环境变量放在仅授权人员可读的 `/etc/codebuddy-console/runtime.env` 中。用 `CODEBUDDY_ENTERPRISE_FILE` 指向单独的受控文件，确保服务账户可读。数据目录须在版本目录外并允许服务账户写入。按[部署输入](configuration.md#部署输入)逐项核对，首次启动保持调额写入关闭。

安装前以 `systemd-analyze verify /path/to/codebuddy-console.service` 检查实际路径。单元的 `ExecStartPre` 只读检查数据库，失败时不会运行 Uvicorn。单元不安装依赖、不迁移、不处理凭据。正常停服由应用收尾。`Restart=on-abort` 只对未捕获的异常信号自动重启。启动前检查退出失败或超时后单元保持失败，先按[故障手册](incident-runbook.md#接入和调度恢复)排查，确认可恢复后再人工启动。

示例单元设置 `TimeoutStartSec=15min`，给 `ExecStartPre` 的全库外键与完整性扫描预留时间。15 分钟是示例初值。首次部署及数据量明显增长后，维护者应在目标机停服演练中用 `time .venv/bin/python -m scripts.check_release` 测量当前数据规模下的耗时。按最慢实测、磁盘负载和预计增长留出余量。若需调整，在服务单元的 `[Service]` 下覆盖 `TimeoutStartSec`，重载后用 `systemctl show codebuddy-console.service -p TimeoutStartUSec -p Restart` 核实。超时则保持停写，先区分慢检查和检查失败，保留完整检查。

## 首次部署

[M1-01 初始化命令](../../specs/m1/tasks.md#m1-01-初始化与开通)已用全员无邮箱的模拟目录验证。升级至 [`0008`](../data/schema.md#m2-01-时间与人员范围) 前确认运行环境的 SQLite 支持 [DROP COLUMN](../data/schema.md#m1-01-账户表)。升级后核对已离开成员的回填和四张新增表，重启服务后再开放查询。

1. 核对[部署配置](configuration.md)、企业标识和持久化目录，准备版本目录、虚拟环境和 systemd 服务单元。
2. 停服执行 Alembic 迁移，检查[约束和索引](../data/schema.md)。确认授权后，按下方初始化命令完成只读连接检查、全量同步和首位超管开通。
3. 停服期间交付首位超管链接，再由 systemd 启动服务，核对目录锁并由本人激活。
4. 检查同源入口、登录、角色可见范围与当前周期。记录应用、迁移和接入版本。联调证据归入[C1–C5](../contracts/codebuddy-integration.md#企业联调记录)。

[M1-01](../../specs/m1/tasks.md#m1-01-初始化与开通) 使用与迁移一致的 `CODEBUDDY_DATA_DIR`。仅在已获授权的 Linux 部署端，从 `apps/server` 执行 `.venv/bin/python -m scripts.bootstrap_admin --env-file /path/to/enterprise.env`，将示例路径替换为[受控配置文件](configuration.md#部署输入)。在支持隐藏输入的终端按提示输入核验过的成员 UUID 和本人确认的登录邮箱。无法关闭回显时命令会退出。命令只向上游读取成员，在本地写入目录和待激活账户。

已有任何账户时停止初始化。全量同步失败时不使用旧目录。登录邮箱为空或格式无效时，核对本地输入后重试。开通失败后，已经完整发布的目录仍然保留。命令不签发链接，也不能恢复账户。详见[初始化和人工交付](../product/workflows/accounts.md#初始化和人工交付)。

### 部署端交付与恢复

仅限获授权的操作人员。先核验本人、成员 UUID 和登录邮箱，停服并按[配置说明](configuration.md#部署输入)使用同一数据目录和企业文件。使用未录屏、未记录会话的受控终端，命令从 `apps/server` 执行。每次从首页完整同步，核验失败时停止操作。

**首次激活。** [交付命令](../../apps/server/scripts/deliver_admin.py)须提供 `CODEBUDDY_PUBLIC_ORIGIN`。初始化后尚无可用超管时，执行 `.venv/bin/python -m scripts.deliver_admin activation --env-file /path/to/enterprise.env`，将文件路径替换为部署路径。链接仅在控制终端展示一次。按[人工交付](../product/workflows/accounts.md#初始化和人工交付)私聊发送给本人，重启服务后由本人设置密码。

**重新设置超管。** 已初始化企业的唯一超管忘密、离职或换人，统一执行[重新设置命令](../../apps/server/scripts/reset_super_admin.py)。旧版 `deliver_admin reset` 和 `deliver_admin recover` 已移除。首次部署仍按上面的初始化与首次激活流程操作。

```bash
.venv/bin/python -m scripts.reset_super_admin --env-file /path/to/enterprise.env
```

1. 将示例路径换成受控企业配置文件路径。每次按提示隐藏输入目标成员 UUID、登录邮箱、新密码和确认密码。密码为 12 至 256 个字符。禁止通过参数、环境变量、文件或聊天消息传递密码。无法关闭回显时命令中止。
2. 命令从首页完整同步，核验企业、成员资格和邮箱占用。若有多名可用超管，请由在任超管通过控制台管理账户。若已无可用超管，仍可按 UUID 指定在册且启用的成员。其他账户占用的邮箱不能使用，包括原超管的地址。
3. 成功后无需交付链接，启动服务后由本人用新凭据登录。复核超管权限、旧会话和旧链接失效，并按同步轮次核对[账户和邮箱记录](../data/schema.md#m1-02-会话和链接)。换人时确认原账户已停用，成员绑定、归属和历史保留。

换人成功也会撤销旧版部署端尚未激活的接任资格及链接，其他日常 P4 开通的账户不受影响。重新设置失败时账户变更和审计一起回滚。完整同步已经确认的禁用或离开仍生效。按[故障处置](incident-runbook.md#定位故障)核对后再操作。

## 发布

准备新版本与依赖。暂停新任务和写入，等待检查点落库，通过 systemd 停止服务。执行 Alembic 迁移，再切换版本并启动服务。服务单元变更时先执行 `systemctl daemon-reload`。检查约束、索引、登录、同步、用量和任务恢复，验证通过后开放业务写入。SQLite 重建表时采用 [Alembic 批量迁移](https://alembic.sqlalchemy.org/en/latest/batch.html)。

在候选版本的 `apps/server` 中，使用与服务相同的运行账户、数据目录和配置，停服后依次执行下列命令。升级前先确认已有库路径，缺失时停止升级并排查。只有新装可用空目录。任何一步失败都要中止发布并保持停写。

```bash
.venv/bin/alembic upgrade head &&
.venv/bin/alembic current --check-heads &&
.venv/bin/alembic check &&
.venv/bin/python -m scripts.check_release
```

[发布检查](../../apps/server/scripts/check_release.py)在目录锁内只读检查迁移版本、WAL、外键、SQLite 完整性，以及同时限制同步轮次、当前归属和调额占用的三个部分唯一索引。索引定义按当前模型生成的 SQL 精确比对，遇到手工改动应先核实差异，禁止自动重建。Alembic 另行比较完整模型。确认同版本的静态资源配套后切换版本，启动服务并核对 `/api/v1/health`、`/`、`/login` 与页面加载的 JS 和 CSS。超管在“接入状态”核对配置版本、读取配置、写入开关及最近全量同步时间。在授权范围内测试连接，核对真实任务前先检查已登记的发送意图。

升级调额功能时保持[调额写入开关](configuration.md#部署输入)关闭。迁移至 [`0014`](../data/schema.md#m3-02-调额执行与复核) 后首次启动，核对缺少执行声明的旧排队任务已失效、未发送、占用已释放，审计有 `reconfirm_required`。已登记发送意图的成员仍只读回查。旧标签页即使能生成新预览，也不能首次确认，须刷新以加载已说明远端执行的新页面。真实企业开放写入须另有明确授权，完成发布检查后再启用开关、重启并重新预览与确认。模拟测试不构成企业写入授权。

若迁移或验证失败，保持停写，保留现场，核对实际迁移版本、数据库完整性和应用兼容性，修复并复验后再开放。禁止直接清空或降级生产库。首版没有内置[备份与恢复](backup-restore.md)。成功后记录[发布版本](../product/scope.md#版本记录)和[A18、A20](../quality/acceptance.md#r6)证据。

### 本机演练

2026-12-29 在 Linux 上按[开发指南](../architecture/development.md#m3-04-发布与恢复)执行 `bash scripts/drill-systemd.sh`，使用隔离运行依赖两次分别耗时约 9 秒和 7 秒，包含临时环境安装、临时库建库、检查、启动、重启、静态资源比对和停止后复查。每轮重启前后进程不同，迁移均为 `0014`。演练使用临时用户单元、随机回环端口和无企业配置的隔离环境。系统单元示例另以本地可执行文件路径做语法检查。未安装生产服务或切换实际版本。

同日复审时，在独立临时用户单元内把启动超时缩短为 500 毫秒，以等待 5 秒模拟缓慢检查。原策略会再次启动检查，改用 `on-abort` 后保持 `failed`，结果为 `timeout`，重启计数为 0。另用临时进程验证异常信号终止后恢复一次。示例单元保留 15 分钟初值，目标机大库仍待计时。

## 日常监控

监控最近同步成功时间、上游延迟及失败率、用量查询失败次数、待核实人数、队列积压、数据库和 WAL 大小。客户端错误提示提供本地请求 ID，运维可据此关联脱敏事件。

处理异常时按[故障手册](incident-runbook.md)区分本地状态、上游接入和单项任务结果。目标机演练和发布时补记实际版本、命令、结果与耗时。

---

[返回文档首页](../README.md)
