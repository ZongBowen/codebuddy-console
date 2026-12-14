---
title: 系统架构总览
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "../product/scope.md"
---

# 系统架构总览

首版采用模块化单体。FastAPI 同源提供静态资源和 `/api/v1`，单个 Uvicorn worker 管理请求与任务执行器。SQLite 保存业务数据和任务检查点，单机部署无需独立队列服务。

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
| `apps/web` | React、TypeScript、Vite、Ant Design、TanStack Query、ECharts | 页面、表格、图表与任务轮询，使用生成的接口类型 |
| `apps/server/app/core` | FastAPI 依赖、Pydantic、SQLAlchemy 会话 | 配置、当前身份、请求 ID、事务、时间和精度 |
| `accounts`、`directory`、`departments` | 独立业务模块 | 登录与资格、来源成员、归属变更各有写入入口 |
| `usage`、`quotas` | 查询服务与额度执行服务 | 统计口径、预览和写入状态分别维护 |
| `integrations/codebuddy` | 共享 HTTP 客户端和类型适配 | 统一认证、地址、分页、限流、字段转换与错误分类 |
| `operations`、`apps/server/migrations` | 调度、审计、健康检查、Alembic | 任务恢复与版本演进 |

路由调用业务服务，业务服务依赖存储层和适配器。浏览器只调用[本地 API](../contracts/api-guidelines.md)。企业凭据和服务地址由[部署配置](../operations/configuration.md)限定，敏感数据处理见[认证与响应边界](../security/authentication.md#敏感数据)。

## 运行与演进

- 浏览器从同源入口读取个人能力，按[服务端授权检查](../security/authorization.md)获取查询或任务 ID。前台按 ID 轮询，离开页面后由[后台执行器](runtime-flows.md)继续处理。
- 适配器负责[上游响应与错误分类](../contracts/codebuddy-integration.md)。[数据模型](../data/domain-model.md)说明领域关系，[持久化约束](../data/schema.md)说明事务与索引。
- 工程结构与构建见[开发指南](development.md)。单实例启动、版本配对和回退见[部署与发布](../operations/deployment.md)。

## 架构决策

| 记录 | 决策范围 |
| --- | --- |
| [ADR-0001](decisions/ADR-0001-fastapi-sqlite.md) | FastAPI、SQLite 和单机运行的适用条件 |
| [ADR-0002](decisions/ADR-0002-department-history.md) | 归属历史如何表达当前值 |
| [ADR-0003](decisions/ADR-0003-background-jobs.md) | 持久化调度、执行代次与中断恢复 |

影响多个模块且切换成本高的选择按[决策模板](decisions/template.md)记录。

---

[返回文档首页](../README.md)
