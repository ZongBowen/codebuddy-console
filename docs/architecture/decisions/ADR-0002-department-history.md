---
title: ADR-0002 用开放历史记录表达当前归属
status: proposed
owner: 项目维护者
last_reviewed: "2026-12-14"
source_of_truth: "../../product/workflows/departments.md"
---

# ADR-0002 用开放历史记录表达当前归属

## 背景

[R2](../../product/workflows/departments.md)要求唯一归属。保留归属变更记录便于复核调处。看板使用[查询创建时的归属快照](../../product/workflows/usage.md#时间和人员范围)。

## 候选方案

比较在成员表存当前值并同步维护历史，或从同一张历史表读取当前值和过去的归属。

## 决定

选用[归属区间](../../product/workflows/departments.md#组织与归属)，采用[部分唯一索引](../../data/schema.md#唯一部分索引)限制当前记录。调处用成员版本校验并在同一事务内关闭旧记录、写入新记录。

## 理由

只维护一个当前值。待分配和缺少历史证据可以分别表达。

## 代价

查询当前名单需要按开放区间筛选。索引只能限制开放记录的数量，历史导入还要在事务中检查区间相交。

## 复评条件

引入预约调处、历史纠正或大批量导入时，由产品和后端共同复核[时间和人员范围](../../product/workflows/usage.md#时间和人员范围)及 A05–A06。

## 替代关系

无。

---

[返回文档首页](../../README.md)
