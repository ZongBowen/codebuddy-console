---
title: 身份认证与会话
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-16"
source_of_truth: "../product/workflows/accounts.md"
---

# 身份认证与会话

账户资格来自成员目录。登录、激活和重置只使用[本地账户绑定的登录邮箱](../product/workflows/accounts.md#开通与邮箱)，遵循同一规范化规则。成员同步不参与邮箱绑定。

## 激活与重置

激活和重置令牌绑定账户、用途、目标邮箱及版本，服务端保存摘要。有效期见[运行参数](../operations/configuration.md#运行参数)。重发使旧链接失效，在同一事务内校验并消费有效令牌。换绑邮箱后按[开通与邮箱](../product/workflows/accounts.md#开通与邮箱)重新激活。

## 登录与会话

使用邮箱和密码登录，密码保存 Argon2id 哈希。失败提示统一，按账户与来源限流。登录轮换会话标识，浏览器只持有 `HttpOnly`、`Secure`、`SameSite=Lax` Cookie。服务端保存标识摘要、会话版本和空闲、绝对过期时间。登录、激活、重置及业务写入都校验同源信息和绑定会话的 CSRF 令牌。参见 [OWASP 密码存储建议](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)和[请求防护建议](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)。

`GET /auth/csrf` 建立短期匿名会话或返回当前会话绑定的 CSRF 令牌。登录后同步轮换 CSRF 令牌。退出时撤销会话。角色变更、改密、重置密码或停用账户时递增会话版本，使原会话失效。

每次业务请求检查账户状态、成员资格和当前角色。成员快照超过[资格有效期](../operations/configuration.md#运行参数)时先合并同步，失败则返回可重试的 `503`。依赖接入恢复时见[故障手册](../operations/incident-runbook.md)。业务对象范围由[授权检查](authorization.md)限制。

## 敏感数据

企业凭据由[部署环境或受控文件](../operations/configuration.md)注入。业务响应、日志、前端构建产物和审计排除密钥、密码、Cookie 和明文令牌。认证端点只按协议交付必要的会话 Cookie 与 CSRF 令牌。激活与重置链接通过[受控交付渠道](../product/workflows/accounts.md#初始化和人工交付)送达。

核对[A01–A04](../quality/acceptance.md#r1)与[A20](../quality/acceptance.md#r6)。

---

[返回文档首页](../README.md)
