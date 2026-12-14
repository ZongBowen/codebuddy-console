---
title: 架构决策记录模板
status: accepted
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "../system-overview.md"
---

# 架构决策记录模板

在 `docs/architecture/decisions/` 新建 `ADR-NNNN-主题.md`，按顺序分配编号。复制下列模板，替换标题、角色、日期和依据路径。新决定获接受后，在原记录注明替代关系和适用版本。

```markdown
---
title: ADR-NNNN 决策标题
status: proposed
owner: 负责评审的团队或角色
last_reviewed: "YYYY-MM-DD"
source_of_truth: "../../product/scope.md"
---

# ADR-NNNN 决策标题

## 背景

列出需求编号、约束、影响模块和需要作出决定的阶段。

## 候选方案

用相同的评估条件比较备选项。

## 决定

说明采用的方案及适用范围。

## 理由

链接支持决定的需求、联调或测量结果。

## 代价

写明限制、迁移成本和需要验证的风险。

## 复评条件

写明触发事件、责任角色和验证方式。

## 替代关系

列出替代或被替代的 ADR 与适用版本，无则填“无”。
```

状态定义见[维护约定](../../README.md#维护约定)。[ADR-0002](ADR-0002-department-history.md)展示如何把业务要求与实现选择分开记录。

---

[返回文档首页](../../README.md)
