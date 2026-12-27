---
title: M3 额度和首版发布任务清单
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-27"
source_of_truth: "spec.md"
---

# M3 额度和首版发布任务清单

[规格索引](../README.md) · [规格](spec.md) · [技术设计](design.md) · 任务清单

依赖 [M0 限额读取](../m0/spec.md)、[M1 管理账户](../m1/spec.md)和 [M2 看板](../m2/spec.md)。本地自动化验证使用模拟上游，企业写入单列为 M3-03。

## M3-01 预览与确认

依据[预览与确认通过条件](spec.md#m3-01-预览与确认)和[预览快照与入队设计](design.md#m3-01-预览快照与入队)，覆盖 P5 页面、接口、迁移、事务并发与失败回滚。仅使用模拟上游。

- [x] 按 [R4](../../docs/product/scope.md#范围和需求)、[P5](../../docs/product/roles-and-permissions.md#权限矩阵) 实现单人及批量预览、幂等确认、目标占用和审计。
- [x] 验证越权、跨发起人确认、重复提交和目标冲突，记录 [A11–A12](../../docs/quality/acceptance.md#r4) 结果。
- [x] 首次确认入队时固定[排队截止时间](design.md#首次执行与排队超时)。验证重复确认不续期，原任务失效后只能通过新预览再次发起调额。

**2026-12-26 本地验证**

- [后端调额测试](../../apps/server/tests/test_quotas.py) 17 项通过。未登录返回 401，管理员返回 403，其他超管访问本人以外的预览返回 404。5 次同键并发确认只入队一次。重叠占用、同键异请求、同预览换键均返回 409。模拟占用或审计写入中断后，任务与占用一起回滚，原预览仍可确认。
- [浏览器测试](../../apps/web/e2e/quotas.spec.ts)通过。验证同值禁用确认、按成员和研发处选人、有限和不限量、冲突成员标记。服务端入队后丢弃响应，手动重试沿用同一预览及幂等键，返回原任务。
- [确认入队](../../apps/server/app/quotas/operations.py)使用固定时钟验证。首次入队后满 10 分钟重放仍为原排队任务，再过 1 微秒重放返回失效状态。原截止时间不变，目标未发送、释放占用并追加审计。新预览与新键可重新入队。
- [迁移 0010](../../docs/data/schema.md#m3-01-预览与确认)通过空库升级、已有周期的临时库 `0009 → 0010 → 0009 → 0010`、外键与完整性检查、唯一部分索引和 Alembic 模型一致性检查。调额、启动、用量迁移与接口专项共 58 项通过。复现方式见[开发指南](../../docs/architecture/development.md#m3-01-预览与确认)。

按[本地检查脚本](../../scripts/check.sh)运行并分项复测，后端 pytest 439 项、Vitest 13 项、Chrome Playwright 30 项通过。Ruff、Pyright、字节码编译、文档链接、OpenAPI 与前端类型重复生成、Prettier、ESLint、TypeScript 和前端生产构建通过。

本次只在确认事务中检查已过期的排队任务。定时检查、启动恢复、首次领取竞争、写前复核、远端执行及结果页留待 M3-02。未访问真实企业，未执行 C4–C5 企业联调或正式验收。

**2026-12-26 评审修复与回归**

- CR-001、CR-004 · [首次确认与重放](../../apps/server/app/quotas/operations.py)在事务外复读当前周期，返回后重新鉴权并检查重放和冲突。新请求发生业务冲突时仍提交旧任务的超时状态、释放和审计。[调额回归](../../apps/server/tests/test_quotas.py)覆盖订阅取消、档位和周期模式变化、读数期间退出、预览过期、并发入队及连续冲突。
- CR-002、CR-003、CR-006、CR-007 · [预览服务](../../apps/server/app/quotas/previews.py)按冻结的成员版本拒绝资格中断后恢复的目标，排除异常页明确标记无效的成员。预览后研发处归档返回 409，初选已归档处仍为 404。含 NUL 的原因返回 422。[用量读取回归](../../apps/server/tests/test_usage.py)另核对异常页的无效声明与用量对账分类。
- CR-005 · [调额表单](../../apps/web/src/quotas.tsx)与用量页共用周期刷新逻辑。[浏览器回归](../../apps/web/e2e/quotas.spec.ts)覆盖到期、定时器延迟、等待新周期、上游仍返回旧周期，以及周期或名单变化后禁用确认。

后端调额、用量读取、启动、迁移和接口专项共 138 项通过，其中调额 31 项。全量 pytest 453 项、Vitest 13 项、Chrome Playwright 33 项通过。Ruff、Pyright、字节码编译、迁移至 `0010` 和模型一致性、契约与类型重复生成、文档链接、Prettier、ESLint、TypeScript 和生产构建均通过。使用模拟上游和临时数据库验证，未开展企业联调或正式验收。

**2026-12-27 复审处理记录**

- 本轮 CR-001 · [读取回归](../../apps/server/tests/test_usage.py)与[调额测试](../../apps/server/tests/test_quotas.py)验证整页字段校验失败时仍排除本批明确无效的成员。错误页不提供用量，批外声明不影响其他批次。
- 本轮 CR-002、CR-003 · [迁移 0011](../../docs/data/schema.md#m3-01-预览与确认)保存周期变化时间及首次确认的上游周期请求 ID 和观测时间。恢复周期、换键或并发复查晚到均不能重新启用已失效预览。临时读取失败仍可重试。重放不改写确认审计。
- 本轮 CR-004 · [确认接口](../../apps/server/app/quotas/routes.py)生成本地请求 ID，确认冲突响应和该请求已提交的超时审计使用同一 ID。重复请求各有独立 ID，超时事件只追加一次。

2026-12-26 运行[后端专项](../../docs/architecture/development.md#m3-01-预览与确认) 148 项、全量 pytest 463 项、Vitest 13 项、Chrome Playwright 33 项，均通过。Ruff、Pyright、字节码编译、空库迁移、带已有任务和占用的临时库升级、Alembic 模型一致性、契约与类型重复生成、TypeScript、前端构建和文档链接检查通过。仅使用模拟上游与临时库，未开展企业联调或正式验收。

## M3-02 执行与复核

- [ ] 实现分批写前复核、发送、只读回查和人工结束，核对 [P5 与 P6](../../docs/product/roles-and-permissions.md#权限矩阵)。按 [ADR-0007](../../docs/architecture/decisions/ADR-0007-department-access.md) 验证管理员能看本处当前限额，不能读取本处逐人调额历史、任何调额批次、企业任务或审计，覆盖直接访问及成员详情。
- [ ] 按[排队时限](spec.md#调额排队时限)验证 10 分钟边界、超时与领取并发、重启恢复和多批执行跨过截止时间。核对失效任务零写入、占用释放和审计，记录 [A12–A13](../../docs/quality/acceptance.md#r4) 结果。
- [ ] 复现原值变化、撤权、跨周期、断连、重启和影响人数不足。验证无重复写入及看板限额更新，记录 [A12–A15](../../docs/quality/acceptance.md#r4) 和 [A17](../../docs/quality/acceptance.md#r5)。

2026-12-17 核对[排队时限示例](../../docs/product/workflows/quota-adjustment.md#执行时限)和 A12–A13，[文档链接检查](../../apps/server/scripts/check_docs.py)通过。仅核对设计，执行器模拟测试与正式验收待实施。

## M3-03 企业联调

- [ ] 复验 [C4](../../docs/contracts/codebuddy-integration.md#企业联调记录) 的读取路径、空值语义和回查延迟。
- [ ] 完成模拟验证并获得明确授权后，仅针对指定测试成员执行 C5，记录原值、写入结果和恢复核实证据。未授权时保留待联调状态。

## M3-04 发布与恢复

- [ ] 验证调额证据和审计长期保留，清理过期会话和链接后仍可核对，记录 [A15](../../docs/quality/acceptance.md#r4) 证据。

- [ ] 核对文档、契约、生成类型和迁移约束，演练迁移失败保持停写，进程正常重启不重放已发送的调额请求。
- [ ] 按[故障手册](../../docs/operations/incident-runbook.md)演练部署端恢复，验证 P7 对接入状态和连接测试的限制，记录 [A18、A20](../../docs/quality/acceptance.md#r6)。
- [ ] 汇总各里程碑验收结果和未验证项，发布后更新[版本记录](../../docs/product/scope.md#版本记录)。

2026-12-17 已核对 [A19](../../docs/quality/acceptance.md#r6) 与[历史用量恢复检查](../../docs/operations/backup-restore.md#校验与记录)的要求，[文档链接检查](../../apps/server/scripts/check_docs.py)通过。后续范围调整将数据库备份、恢复演练与 A19 延至低优先级长期规划。
