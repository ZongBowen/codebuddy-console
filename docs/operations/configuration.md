---
title: 运行配置与来源
status: proposed
owner: 运维维护者
last_reviewed: "2026-12-29"
source_of_truth: "../architecture/system-overview.md"
---

# 运行配置与来源

本页列出部署需要提供的配置及建议初值。[M0-01 本地启动](../architecture/development.md#m0-01-本地启动)只读取 `CODEBUDDY_DATA_DIR`。企业相关参数在接入功能启用时配置。

## 部署输入

| 项目 | 默认值或要求 | 来源 |
| --- | --- | --- |
| 企业标识与服务地址 | 企业标识必填。标准服务基址见[上游接入](../contracts/codebuddy-integration.md) | 部署配置限定地址，核对企业版本 |
| 企业凭据 | 无默认值，只记录凭据引用 | 部署环境或受控文件注入，凭据与企业标识配套 |
| 企业时区 | `Asia/Shanghai` | [E1 用量时间约定](../contracts/codebuddy-integration.md#e1-m2-00-03-日内与跨零点边界)采用北京时间，适用于请求边界、无时区明细解析和自然日划分 |
| 运行环境 | Linux、systemd、uv，内部 HTTPS 入口，单个 Uvicorn worker | [服务部署与发布](deployment.md#运行环境) |
| 账户通知 | 首版无需 SMTP 配置，邮箱用作登录标识 | [初始化和人工交付](../product/workflows/accounts.md#初始化和人工交付) |
| 数据目录 | `CODEBUDDY_DATA_DIR` 必填，指向版本目录外的本地持久化绝对路径。目录锁和 `console.sqlite3` 使用解析符号链接和 `..` 后的同一实际目录。首次升级可创建目录 | 迁移进程和服务进程使用同一环境变量 |
| 数据保留期限 | 业务历史长期保留，会话和链接过期满 7 天后清理 | [保留期限](../data/retention.md#保留期限) |
| 用量读取配置 | `CODEBUDDY_USAGE_PROFILE=default`。启用已核对的 E1 明细读取时设为 `e1-20261215` | 服务启动将配置映射为受控的 `ReadProfile`。未知值拒绝启动，不能在环境中注入未核对的上游差异 |
| 调额写入开关 | `CODEBUDDY_QUOTA_WRITE_ENABLED` 默认 `false`。仅在企业授权且完成[发布检查](deployment.md#发布)后显式设置为 `true` 并重启 | 只影响远端调额和首次确认。配置企业文件不会打开写入。停写仍处理原队列超时、已发批次的只读回查和人工复核 |
| 调额接入版本 | `CODEBUDDY_INTEGRATION_VERSION` 默认 `1`，1–64 位 ASCII 字母、数字、下划线、点或连字符 | 部署端为每次接入变更指定新版本，包括凭据轮换。只填版本标识，禁止填入凭据。首次确认同时校验此标识和读取配置版本 |

[M0-05 部署端命令](../architecture/development.md#m0-05-企业只读联调)只读取显式指定的 dotenv 文件，使用 `enterpriseId`、`apiKey` 和 `baseUrl`，不做变量插值。任一行解析失败时拒绝整份配置，不使用已读到的旧值发起请求。地址限定为[标准服务基址](../contracts/codebuddy-integration.md)，不跟随重定向。配置文件由部署端限制访问，不纳入版本控制。读取规则由 `--profile` 显式指定，`e1-20261215` 仅对应[本次观测](../contracts/codebuddy-integration.md#e1-只读联调)，不改变服务启动配置。

服务端周期观测使用本次客户端的 `ReadProfile.version`。默认配置标为 `default`，具名配置取对应版本名，直接注入的未命名非默认配置按读取规则区分。同企业相同边界的各版本观测分别保留。

[M2-00 整日对账](../architecture/development.md#m2-00-明细与整日对账)复用上述配置。用 `--members-file` 指定本次授权的非空 UTF-8 文本文件，`--detail-date` 指定查询日，两项须同时提供。文件存放在仓库外，由部署端限制访问，不能将成员资料写入命令行或报告。

每行一个成员 UUID，按 `8-4-4-4-12` 分组，用连字符分隔，只接受 ASCII 十六进制数字，字母可大写或小写。忽略行首尾空白，按首次出现顺序去重。允许正常的文件末尾换行。空行、纯空白行和格式错误均会中止对账，命令提示首个错误行号，不回显内容，也不请求上游。

[M3-03 限额复验](../architecture/development.md#m3-03-企业联调)使用 `--limits-only`，与 `--detail-date` 互斥。可用同一格式的 `--members-file` 限定名单，提供时不读目录，省略时须有全员读取授权。该模式只读，不使用调额写入开关。

[M1-01 初始化命令](deployment.md#首次部署)复用企业联调的[配置读取逻辑](../../apps/server/app/integrations/codebuddy/enterprise.py)。只读取成员，无需用量配置 `--profile`。另从环境读取 `CODEBUDDY_DATA_DIR`，写入已完成迁移的本地库。按[账户设计](../../specs/m1/design.md#账户与会话)，成员 UUID 和登录邮箱均在终端交互输入，配置文件不提供登录邮箱或角色。

M1-02 服务进程用 `CODEBUDDY_ENTERPRISE_FILE` 指定同一份受控文件。未提供时仅开放服务状态，账户入口返回 503。启用时还须设置 `CODEBUDDY_PUBLIC_ORIGIN`，值为浏览器实际访问的 HTTPS 来源，含非默认端口，省略路径。启动和部署端交付使用同一规则规范化来源，转换主机名并省略默认端口，拒绝空端口、非数字及超出 1–65535 范围的端口。签发链接和验证 Origin 均使用规范化结果。只有在 localhost 和 127.0.0.1 开发时允许 HTTP，Cookie 仍使用 Secure。入口代理须保留 Origin，只信任已配置代理转发的客户端地址，访问日志排除查询串、请求体、Cookie 和令牌。

[重新设置超管](deployment.md#部署端交付与恢复)复用初始化命令的 `CODEBUDDY_DATA_DIR` 和 `--env-file`，无需 `CODEBUDDY_PUBLIC_ORIGIN`。成员 UUID、登录邮箱和两次新密码均从终端隐藏输入，命令不从环境变量或文件读取这些值。

## 运行参数

| 项目 | 建议初值 | 来源与调整依据 |
| --- | --- | --- |
| 成员全量同步间隔 | 5 分钟 | 执行器计划，根据全量同步耗时调整 |
| 成员资格有效期 | 15 分钟 | 认证配置，超过期限先[合并同步](../security/authentication.md#登录与会话) |
| 激活与重置链接有效期 | 24 小时 | 账户配置，实际消费见[激活与重置](../security/authentication.md#激活与重置) |
| 会话空闲和绝对期限 | 空闲 30 分钟、最长 12 小时，匿名 15 分钟 | [认证实现](../../apps/server/app/accounts/auth.py)的模拟验证值，部署前复核 |
| 认证限流 | 每分钟每个规范化邮箱 8 次登录，每来源 90 次写入与 CSRF 请求合计 | 单实例内存计数，重启清空。部署前结合代理和使用人数复核 |
| 历史用量确认时间 | `CODEBUDDY_USAGE_CONFIRMATION_TIME` 可选，格式为北京时间 `HH:MM`。M2-01 冻结配置，M2-02 按创建时刻判定历史自然日，未配置时不登记永久覆盖，无固定默认值。M2-00-09 仍暂缓 | 供应方异步链路说明和 T+1 复测作为后续排查依据。若发现延迟入账、历史读数修订或对账回溯不一致，再依据 [C3 延迟入账观察](../contracts/codebuddy-integration.md#m2-00-明细接口验证清单)重新确定确认时间和补救方式 |
| 调额预览有效期 | 10 分钟，最迟到周期终点 | [预览服务](../../apps/server/app/quotas/previews.py)只在首次确认时限制有效期 |
| 调额任务排队时限 | 10 分钟（已确认） | 从首次确认入队起独立计时，仅约束[尚未开始的任务](../product/workflows/quota-adjustment.md#执行时限) |
| 读写批量 | 见[批量策略](../contracts/codebuddy-integration.md#批量策略) | [E1 六人复验](../contracts/codebuddy-integration.md#e1-m3-03-六人复验)已核实每批 1、2、3 人的有限值写入，尚未实测上限 |
| 回查观察窗口、退避和最大尝试次数 | [执行器](../../apps/server/app/quotas/state.py)成功响应后立即回查，结果未知先等 2 秒。仍未核实则分别再等 2 秒、5 秒，自动回查共至多 3 次。上游 `Retry-After` 要求等待更久时按较晚时刻调度 | 人工重新核实每次只回查一轮。[E1 单人实测](../contracts/codebuddy-integration.md#e1-m3-03-写入与恢复)和[六人复验](../contracts/codebuddy-integration.md#e1-m3-03-六人复验)均在首次回查时达到目标，保留立即回查。未知结果的观察窗口和后续退避仍只有模拟证据 |
| 写锁等待和任务并发 | M0-01 每个 SQLite 连接忙等待上限为 5 秒，任务并发待测 | 后端与运维依据 M2 负载结果确认 |

## 接入配置变更

记录新配置版本。更换受控配置后按[接入恢复](incident-runbook.md#接入和调度恢复)执行只读检查、服务重启和完整同步。超管的[接入状态](../contracts/api-guidelines.md#企业接入诊断)显示版本、读取配置和写入开关，凭据仅由部署端维护。使旧版本的预览和当前额度缓存失效。已保存的同企业历史用量按日期查找。核对[执行中的批次](../product/workflows/quota-adjustment.md#批次执行)和[上游适配差异](../contracts/codebuddy-integration.md#企业联调记录)后再开放写入。故障处理见[恢复手册](incident-runbook.md)。

---

[返回文档首页](../README.md)
