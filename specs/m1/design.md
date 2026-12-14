---
title: M1 账户和研发处技术设计
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "spec.md"
---

# M1 账户和研发处技术设计

[规格索引](../README.md) · [规格](spec.md) · 技术设计 · [任务清单](tasks.md)

## 账户与会话

M1-01 依照[开通与邮箱](../../docs/product/workflows/accounts.md#开通与邮箱)将企业成员和本地账户分开保存。部署端通过完整目录初始化首位超管，之后在服务端检查 [P4](../../docs/product/roles-and-permissions.md#权限矩阵)。用数据库唯一约束处理并发开通和邮箱冲突。

M1-02 按[身份认证](../../docs/security/authentication.md)处理一次性链接、登录和会话撤销。用模拟目录中断与完整同步分别验证 A04。覆盖改密、停用、角色变化及最后一名可用超管的保护，按[服务端授权](../../docs/security/authorization.md)验证拒绝路径。

## 研发处与归属

M1-03 按[调处流程](../../docs/product/workflows/departments.md#调处与初始导入)核对成员版本，在同一短事务关闭旧归属、写入新归属和审计。用[唯一部分索引](../../docs/data/schema.md#唯一部分索引)限制每人至多一条开放记录。

用两个数据库连接重现冲突和整批回滚。A06 在本阶段用调处前后两份查询样例核对归属，M2 接入看板后再验证页面重开旧查询的结果。
