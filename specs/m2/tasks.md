---
title: M2 用量和看板任务清单
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-17"
source_of_truth: "spec.md"
---

# M2 用量和看板任务清单

[规格索引](../README.md) · [规格](spec.md) · [技术设计](design.md) · 任务清单

依赖 [M0 只读接入](../m0/spec.md)和 [M1 账户与研发处](../m1/spec.md)。按[测试策略](../../docs/quality/test-strategy.md#夹具和恢复演练)准备跨页名单、时间边界和权限变化。

## M2-01 时间与人员范围

- [ ] 实现当前周期、已记录周期和自定义区间查询，覆盖无订阅、重名和无账户成员。验证从未同步的人员不进入目标或页面，已同步后离职的人员按查询区间纳入。
- [ ] 验证调处后重查与重开旧查询的差异，记录 [A07、A09](../../docs/quality/acceptance.md#r3) 和 [A06 联测](../../docs/quality/acceptance.md#r2)。

## M2-02 完整性与访问控制

- [ ] 按 [ADR-0009](../../docs/architecture/decisions/ADR-0009-usage-retention.md) 保留查询与逐人结果。用临时库验证跨年、清理和重启后旧 ID 仍可对账，撤权后拒绝读取。
- [ ] 按 [ADR-0011](../../docs/architecture/decisions/ADR-0011-usage-events.md) 实现[事件及覆盖表](../../docs/data/schema.md#m2-用量查询与历史明细)、迁移和按时间聚合。验证整月明细查任意一周、跨月、相邻覆盖、单人和当前处 30 人，旧查询仅用于重看报表。
- [ ] 适配 [C3 明细](../../docs/contracts/codebuddy-integration.md#c3-成员用量明细)，模拟 31 天分段、90 天边界、游标重复与中断、同秒多事件、重复读取、冲突、无效成员和空结果。企业授权后再验证时间精度、事件标识、空页及修订语义，单列对账结果。
- [ ] 用固定时钟验证连续两次当前周期查询均调用上游，失败不回退为旧成功状态。覆盖月中累计、历史未命中、主动刷新、只查过部分成员及本地读取后下钻，记录上游用量调用次数和 [A08、A10](../../docs/quality/acceptance.md#r3) 证据。

- [ ] 按 [ADR-0008](../../docs/architecture/decisions/ADR-0008-admin-transfer.md) 验证管理员调处后不能读取两处数据、复用缓存或继续轮询。超管重开原查询时仍按原归属展示。核对本处成员详情与导出的接口类型不泄露调额历史。

- [ ] 按 [ADR-0007](../../docs/architecture/decisions/ADR-0007-department-access.md) 验证管理员省略筛选、跨处选人、共享查询 ID、缓存和进行中撤权等场景。拒绝越界时不泄露姓名、人数、总量、任务进度或错误详情。

- [ ] 按 [ADR-0005](../../docs/architecture/decisions/ADR-0005-usage-query-results.md) 实现内存中分批读取、全量校验和单事务提交。仅完整历史读数可复用，重新查询从头读取。
- [ ] 用当前和历史区间分别验证 300 人分批成功、仅 290 人完整、明确零值、无效成员及重复事件、分页中断、提交回滚和进程重启。检查失败查询无用量明细、汇总和缓存，停用账户无法访问旧结果。记录 [A08、A10](../../docs/quality/acceptance.md#r3)。
- [ ] 在 280 人和 350 人两组目录中模拟两人在线且查询与同步重叠，按[容量验证计划](../../docs/product/scope.md#待验证的设计选择)分别按成员数与实际事件行数记录内存峰值、数据库体积、耗时、写锁等待和任务积压。

## M2-03 看板与下钻

- [ ] 按同一份四人样例对比企业和甲处视图。甲处管理员只能看到本处两人和本处合计，不显示企业比较、其他处排行或待分配人数。

- [ ] 用同一成功版本实现概览、研发处比较、排行、成员下钻和刷新。验证失败时无本次统计和补查入口，重新查询时读取全部目标。
- [ ] 覆盖刷新失败、权限变化和当前额度重读，记录 [A16–A17](../../docs/quality/acceptance.md#r5) 的浏览器结果，区分模拟调额与 M3 联测。

## 设计核对

2026-12-17 按 [ADR-0011](../../docs/architecture/decisions/ADR-0011-usage-events.md) 核对 [C3 公开定义](../../docs/contracts/codebuddy-integration.md#c3-成员用量明细)，文档链接检查通过。用临时 SQLite 执行[事件查询 SQL](../../docs/data/schema.md#历史用量事件)，300 人、1500 条有效事件，个人整月 12.83，11 月 5 日至 11 日为 0.40，同一周 30 人合计 12.00。同秒多条、重复采集、排他终点、跨企业隔离、覆盖缺口与回滚检查通过。仅核对设计与独立 SQL，M2 实现、企业明细联调和正式验收均待完成。

2026-12-17 旧方案按 [ADR-0010](../../docs/architecture/decisions/ADR-0010-usage-by-date.md) 核对按查询保存区间合计的设计（已被 ADR-0011 替代）。临时 SQLite 实验用 1 至 300 作为虚构成员的用量，甲处从 1–30 人换成 2–31 人，合计由 465.00 变为 495.00，原结果仍为 465.00，来源维持 300 行。跨企业隔离和缺行回滚检查通过。仅为独立 SQL 实验，尚无 M2 迁移、接口或正式验收结果。

2026-12-17 [文档检查](../../apps/server/scripts/check_docs.py)通过。已核对[保留策略](../../docs/data/retention.md#保留期限)、[本地复用条件](design.md#本地读取与复用)及 A06、A08、A10、A17 的引用和状态。用量接口调用次数、性能与跨年读取均待实现后验证。

2026-12-17 按[权限矩阵](../../docs/product/roles-and-permissions.md)核对甲处和企业的[四人样例](../../docs/product/workflows/usage.md#四人对账样例)，查询授权与页面隔离仍待验证。

2026-12-17 按 [R3、R5 确认记录](../../docs/product/scope.md#范围和需求)更新规格。[文档检查](../../apps/server/scripts/check_docs.py)通过，已核对[四人样例](../../docs/product/workflows/usage.md#四人对账样例)的合计、人均及[失败响应示例](../../docs/contracts/api-guidelines.md#用量查询示例)。本次仅核对文档，以上实现和验收任务均未验证。
