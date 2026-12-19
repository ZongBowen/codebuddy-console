---
title: 系统架构总览
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-19"
source_of_truth: "../product/scope.md"
---

# 系统架构总览

首版采用 Python 模块化单体，在 Linux 上由 systemd 管理单个 Uvicorn worker。FastAPI 同源提供前端静态资源和 `/api/v1`。SQLite 保存业务数据和任务检查点，应用内执行器处理后台任务。适用规模见[首版假设](../product/scope.md#首版假设)。

```mermaid
flowchart LR
    UI[浏览器] --> Entry[内网 HTTPS 入口]
    subgraph Service[控制台单实例]
        API[FastAPI 路由与鉴权] --> Domain[账户,研发处,用量,额度服务]
        Runner[后台执行器] --> Domain
        Domain --> Adapter[CodeBuddy 适配器]
    end
    Entry --> API
    Domain --> DB[(SQLite)]
    Runner --> DB
    Adapter --> Remote[CodeBuddy 企业 API]
```

## 模块边界

| 位置 | 建议实现 | 边界 |
| --- | --- | --- |
| `apps/web` | React、React Router、TypeScript、Vite、Tailwind CSS、TanStack Query、ECharts | 页面、表格、图表与任务轮询，使用生成的接口类型 |
| `apps/server/app/core` | FastAPI、Pydantic、pydantic-settings、SQLAlchemy 2.x 同步会话 | 配置、当前身份、请求 ID、事务、时间和精度 |
| `accounts`、`directory`、`departments` | 独立业务模块 | 登录与资格、来源成员、归属变更各有写入入口 |
| `usage`、`quotas` | 查询服务与额度执行服务 | 统计口径、预览和写入状态分别维护 |
| `integrations/codebuddy` | 共享 HTTPX `AsyncClient` 和类型适配 | 统一认证、地址、分页、限流、字段转换与错误分类 |
| `operations`、`apps/server/migrations` | asyncio 调度、审计、健康检查、Alembic | 任务恢复与版本演进 |

路由调用业务服务，业务服务依赖存储层和适配器。浏览器只调用[本地 API](../contracts/api-guidelines.md)。企业凭据和服务地址由[部署配置](../operations/configuration.md)限定，敏感数据处理见[认证与响应边界](../security/authentication.md#敏感数据)。

## 前端组件与样式

首版面向持续更新的桌面 Chrome。优先使用原生 HTML 控件，用 React 封装各页共用的按钮、筛选栏和状态标签。Tailwind CSS 通过[主题变量](https://tailwindcss.com/docs/theme)统一颜色、字号和间距，图标使用 Lucide React。

成员多选、日期范围校验和调额确认等交互由组件处理。按[页面与交互](../product/pages.md#状态反馈)检查键盘操作与状态提示，必要时按功能引入专用组件。

## 请求与状态管理

- 前端统一封装原生 Fetch，处理同源请求、CSRF、请求 ID 和[错误响应](../contracts/api-guidelines.md#分页和错误)。TanStack Query 管理当前账户、权限、业务数据与轮询，退出或切换账户时清理旧缓存。
- React Router 管理页面和 URL 查询参数，保存可分享的筛选项及查询 ID。表单、弹窗和抽屉使用组件本地状态，主题和全局偏好使用 React Context。首版不引入 Redux 或 Zustand。
- FastAPI 按操作选择同步或异步路由。上游请求使用异步 HTTPX。同步数据库操作、密码哈希和其他阻塞工作交给有界线程池，具体事务边界见[后台任务](runtime-flows.md#任务领取和执行)。

## 运行与演进

- 浏览器从同源入口读取个人能力，按[服务端授权检查](../security/authorization.md)获取查询或任务 ID。前台按 ID 轮询，离开页面后由[后台执行器](runtime-flows.md)继续处理。
- 适配器负责[上游响应与错误分类](../contracts/codebuddy-integration.md)。[数据模型](../data/domain-model.md)说明领域关系，[持久化约束](../data/schema.md)说明事务与索引。
- 工程结构与构建见[开发指南](development.md)。单实例启动、版本配对和升级检查见[部署与发布](../operations/deployment.md)。

## 架构决策

| 记录 | 决策范围 |
| --- | --- |
| [ADR-0001](decisions/ADR-0001-fastapi-sqlite.md) | FastAPI、SQLite 和单机运行的适用条件 |
| [ADR-0002](decisions/ADR-0002-department-history.md) | 归属历史如何表达当前值 |
| [ADR-0003](decisions/ADR-0003-background-jobs.md) | 持久化调度、执行代次与中断恢复 |
| [ADR-0004](decisions/ADR-0004-local-login-email.md) | 成员目录与本地账户在登录邮箱管理上的职责边界 |
| [ADR-0005](decisions/ADR-0005-usage-query-results.md) | 用量查询的整次提交与中断处理 |
| [ADR-0006](decisions/ADR-0006-super-admin-reset.md) | 部署端重新设置超管的权限与凭据处理 |
| [ADR-0007](decisions/ADR-0007-department-access.md) | 管理员按研发处只读，服务端限制操作与数据范围 |
| [ADR-0008](decisions/ADR-0008-admin-transfer.md) | 管理员调处与账户撤权在同一事务生效 |
| [ADR-0009](decisions/ADR-0009-usage-retention.md) | 长期保留用量查询及明细，按原查询 ID 从本地读取 |
| [ADR-0010](decisions/ADR-0010-usage-by-date.md) | 原区间合计方案，已由 ADR-0011 替代 |
| [ADR-0011](decisions/ADR-0011-usage-events.md) | 原事件覆盖方案，已由 ADR-0012 替代 |
| [ADR-0012](decisions/ADR-0012-usage-day-coverage.md) | 按成员自然日采集、永久复用历史用量，保留逐条计量明细 |
| [ADR-0013](decisions/ADR-0013-usage-event-fields.md) | 历史用量事件按实测字段保存，固定 8 位小数并拒绝精度损失 |

影响多个模块且切换成本高的选择按[决策模板](decisions/template.md)记录。

---

[返回文档首页](../README.md)
