# CodeBuddy 内部控制台开发指引

用中文沟通和维护项目文档。先按本次请求确定范围，查看 `git status --short` 和相关改动，保留已有工作。讨论方案时给出判断和依据，实施时只处理本次任务。

## 从哪里开始

- 项目采用规格驱动开发（SDD）。从[规格索引](specs/README.md)定位里程碑和任务，首次开发可从 [M0-01](specs/m0/tasks.md#m0-01-后端启动与数据库迁移)开始。[文档首页](docs/README.md)索引长期维护的规则，[原始需求](docs/req-original.md)保留原文，[交付计划](docs/product/scope.md#交付计划)定义 M0–M3。
- 需求用 R 编号，授权用 [P 编号](docs/product/roles-and-permissions.md)，上游联调用 [C 编号](docs/contracts/codebuddy-integration.md#企业联调记录)，验收用 [A 编号](docs/quality/acceptance.md)。引用与本次变更相关的编号即可。
- 区分已确认的约束、`proposed` 中的建议和实际交付记录。遇到影响业务结果的冲突，指出冲突位置，按[维护约定](docs/README.md#维护约定)处理。局部实现细节可自行决定并验证。

## 实现边界

- 依照[架构](docs/architecture/system-overview.md)和[开发指南](docs/architecture/development.md)。后端位于 `apps/server`，使用 uv、FastAPI、同步 SQLAlchemy 和 SQLite。前端位于 `apps/web`，使用 pnpm、React、TypeScript 7 和 Tailwind CSS。保留开发指南中的 ESLint 兼容配置。
- 同步覆盖全员，登录仅面向两种管理角色。服务端按权限矩阵检查每个入口。处理[成员同步](docs/product/workflows/accounts.md)时收齐全部分页再判断人员变化。统计按[查询创建时的归属](docs/product/workflows/usage.md#时间和人员范围)冻结，缺失用量不能补零。
- [调额](docs/product/workflows/quota-adjustment.md)仅限超级管理员，按成员执行。写入结果未知时只读回查，禁止自动重发。网络请求放在数据库写事务之外。
- 本地开发和自动化测试使用模拟上游、虚构数据和临时数据库。真实企业联调仅在用户授权范围内进行，M0 只读。凭据、令牌和真实成员资料不得写入仓库、日志或测试报告。

## 一次变更如何完成

1. 先读对应的 `spec.md`、`design.md` 和 `tasks.md`，按需查阅链接的专题。新增或改变行为时，先写明范围和可验证的通过条件，再更新设计和任务，随后实现。新增或调整设计时，判断是否涉及跨模块且切换成本高的决策。符合条件时，按[架构决策模板](docs/architecture/decisions/template.md)新增 ADR，并在相关设计和任务中引用。修复已定义行为可直接引用现有规格。
2. 按[测试策略](docs/quality/test-strategy.md)覆盖成功及相关失败路径。改表附 Alembic 迁移，改接口更新生成源并重新导出契约和类型。不要手改生成物。
3. 根据仓库实际存在的配置运行相关检查。工程尚未建立时不假定命令可用。首次建好模块时，把验证过的启动、测试和构建命令补进[开发指南](docs/architecture/development.md#构建与调试)。
4. 按[变更检查表](docs/architecture/development.md#同一次变更需要检查什么)核对差异、文档链接和编号。同步更新受影响的专题。在 `tasks.md` 中仅勾选已验证的任务，附测试位置和结果，注明未验证项。模拟测试、企业联调和正式验收分别记录。

## 跨会话代码评审

用户按需在独立会话发起 `/review`。评审和复审均为可选步骤。日常开发不主动读取 `reviews/`。会话通过同一工作目录中的[本地评审记录](specs/README.md#本地评审记录)交接。

- **保存本次评审结果**时，读取[代码评审模板](specs/templates/review.md)，根据当前会话实际收到的评审结果在 `reviews/` 新建记录，返回相对路径。仅保存评审记录，保留原始意见并脱敏。没有可用的评审结果时说明情况，不能据此标为 `clean`。
- **处理评审**时，指定文件就只读该文件。“最新一次”按文件名中的时间定位，指定任务时先按 `scope` 匹配，包含该任务的合并评审也算。处理所有未解决评审时先筛选 `status: open`。筛选只读文件名和 YAML 头，再按需读命中的正文。找不到匹配记录时说明情况。
- **处理问题**时，结合评审版本、当前代码、规格和测试逐项核实。修复成立的问题并验证，必要时补回归测试。不采纳时说明依据，延期时在对应 `tasks.md` 登记。按问题编号追加处理结果和验证证据，更新文件状态，保留原始意见与历史记录。
- **复审**时，按上一轮的问题和处理记录核对当前改动。保存时另建文件，用 `previous_review` 关联上一轮，逐项说明复核结果。
