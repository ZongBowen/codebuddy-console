---
title: 运行配置与来源
status: proposed
owner: 运维维护者
last_reviewed: "2026-12-16"
source_of_truth: "../architecture/system-overview.md"
---

# 运行配置与来源

本页列出部署需要提供的配置及建议初值。[M0-01 本地启动](../architecture/development.md#m0-01-本地启动)只读取 `CODEBUDDY_DATA_DIR`。企业相关参数在接入功能启用时配置。

## 部署输入

| 项目 | 默认值或要求 | 来源 |
| --- | --- | --- |
| 企业标识与服务地址 | 企业标识必填。标准服务基址见[上游接入](../contracts/codebuddy-integration.md) | 部署配置限定地址，核对企业版本 |
| 企业凭据 | 无默认值，只记录凭据引用 | 部署环境或受控文件注入，凭据与企业标识配套 |
| 企业时区 | `Asia/Shanghai` | 企业配置，影响整日区间转换 |
| 运行环境 | Linux、systemd、uv，内部 HTTPS 入口，单个 Uvicorn worker | [服务部署与发布](deployment.md#运行环境) |
| 账户通知 | 首版无需 SMTP 配置，邮箱用作登录标识 | [初始化和人工交付](../product/workflows/accounts.md#初始化和人工交付) |
| 数据目录 | `CODEBUDDY_DATA_DIR` 必填，指向版本目录外的本地持久化绝对路径。目录锁和 `console.sqlite3` 使用解析符号链接和 `..` 后的同一实际目录。首次升级可创建目录 | 迁移进程和服务进程使用同一环境变量 |
| 备份位置 | 备份另存，凭据独立管理 | 运维配置，路径依环境指定 |
| 数据保留期限 | 由企业确认后配置 | [保留期限](../data/retention.md#保留期限) |

[M0-05 部署端命令](../architecture/development.md#m0-05-企业只读联调)只读取显式指定的 dotenv 文件，使用 `enterpriseId`、`apiKey` 和 `baseUrl`，不做变量插值。任一行解析失败时拒绝整份配置，不使用已读到的旧值发起请求。地址限定为[标准服务基址](../contracts/codebuddy-integration.md)，不跟随重定向。配置文件由部署端限制访问，不纳入版本控制。读取规则由 `--profile` 显式指定，`e1-20261215` 仅对应[本次观测](../contracts/codebuddy-integration.md#e1-只读联调)，不改变服务启动配置。

[M1-01 初始化命令](deployment.md#首次部署)复用企业联调的配置读取逻辑（本地原型中位于 `apps/server/scripts/enterprise.py`）。只读取成员，无需用量配置 `--profile`。另从环境读取 `CODEBUDDY_DATA_DIR`，写入已完成迁移的本地库。按[新设计](../../specs/m1/design.md#账户与会话)，成员 UUID 和登录邮箱均在终端交互输入，配置文件不提供登录邮箱或角色。

## 运行参数

| 项目 | 建议初值 | 来源与调整依据 |
| --- | --- | --- |
| 成员全量同步间隔 | 5 分钟 | 执行器计划，根据全量同步耗时调整 |
| 成员资格有效期 | 15 分钟 | 认证配置，超过期限先[合并同步](../security/authentication.md#登录与会话) |
| 激活与重置链接有效期 | 24 小时 | 账户配置，实际消费见[激活与重置](../security/authentication.md#激活与重置) |
| 会话空闲和绝对期限 | 待确认 | 认证配置，M1 由后端维护者确认 |
| 完整查询缓存复用时长 | 5 分钟 | 查询配置，仅影响[结果复用](../product/workflows/usage.md#查询与完整性) |
| 调额预览有效期 | 10 分钟 | 调额配置，适用于[首次确认](../product/workflows/quota-adjustment.md#预览和确认) |
| 读写批量 | 见[批量策略](../contracts/codebuddy-integration.md#批量策略) | 按企业和接入版本记录 C3、C5 结论 |
| 回查观察窗口、退避和最大尝试次数 | 待联调 | 接入维护者依据 C4、C5 在 M3 确认 |
| 写锁等待和任务并发 | M0-01 每个 SQLite 连接忙等待上限为 5 秒，任务并发待测 | 后端与运维依据 M2 负载结果确认 |

## 接入配置变更

记录新配置版本。更换受控配置并重载服务后，先通过只读检查核对企业和能力，再完整同步。使旧版本的预览和缓存失效。核对[执行中的批次](../product/workflows/quota-adjustment.md#批次执行)和[上游适配差异](../contracts/codebuddy-integration.md#企业联调记录)后再开放写入。故障处理见[恢复手册](incident-runbook.md)。

---

[返回文档首页](../README.md)
