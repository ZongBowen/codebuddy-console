---
title: 角色与权限矩阵
status: proposed
owner: 产品维护者
last_reviewed: "2026-12-14"
source_of_truth: "../req-original.md"
---

# 角色与权限矩阵

[原始需求](../req-original.md)规定只有超级管理员可调整限额。其余角色分工和数据范围按[首版假设](scope.md#首版假设)评审。P 编号供[控制台接口](../contracts/api-guidelines.md)、[服务端授权检查](../security/authorization.md)和[权限测试](../quality/test-strategy.md#权限回归)统一引用。

## 权限矩阵

| 能力 | 超级管理员 | 管理员 | 普通成员 |
| --- | --- | --- | --- |
| P1 本人资料、改密、退出 | 本人 | 本人 | 本人 |
| P2 看板、周期、查询与成员用量 | 企业 | 企业 | 本人 |
| P3 同步、成员目录、研发处管理 | 企业 | 企业 | 无 |
| P4 开通与停用账户、设置登录邮箱、重置链接、分配角色 | 企业 | 无 | 无 |
| P5 调额预览、确认、重新核实、结束待核实任务 | 企业 | 无 | 无 |
| P6 企业任务、调额结果与审计查询 | 企业 | 企业 | 无 |
| P7 查看接入状态、测试连接 | 企业 | 无 | 无 |

普通成员可以从个人资料看到所属研发处名称。前端根据 `GET /me` 返回的能力显示[工作入口](pages.md)。P2 的个人进度从用量查询读取，企业任务与审计查询使用 P6。

登录、激活和未登录时的重置申请见[身份认证](../security/authentication.md)。部署端的[初始开通](workflows/accounts.md#开通与邮箱)和[失去超管后的恢复](../operations/incident-runbook.md)单独记录。

---

[返回文档首页](../README.md)
