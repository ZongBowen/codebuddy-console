---
title: 身份认证与会话
status: proposed
owner: 后端维护者
last_reviewed: "2026-12-18"
source_of_truth: "../product/workflows/accounts.md"
---

# 身份认证与会话

账户资格来自成员目录。登录、激活和重置只使用[本地账户绑定的登录邮箱](../product/workflows/accounts.md#开通与邮箱)，遵循同一规范化规则。成员同步不参与邮箱绑定。

## 激活与重置

激活和重置令牌绑定账户、用途、目标邮箱及版本，服务端保存摘要。有效期见[运行参数](../operations/configuration.md#运行参数)。重发使旧链接失效，在同一事务内校验并消费有效令牌。[专用交付入口](../contracts/api-guidelines.md#账户接口)在写事务内复核交付时确认的登录邮箱和账户版本，发生变化时保留已有链接，要求重新核验。成功时一次返回带 URL 片段的链接，页面读取后立即移除片段，令牌仅在 POST 请求体中提交。先验证用途并只读显示绑定邮箱，提交新密码时在同一事务中复核绑定、版本与资格，再消费并撤销目标账户的会话和链接。若当前浏览器已登录其他账户，成功时一并撤销该浏览器的原登录会话并清除 Cookie，保留原账户在其他浏览器的会话。预览或提交失败不退出原账户。换绑邮箱后按[开通与邮箱](../product/workflows/accounts.md#开通与邮箱)重新激活。

[部署端重新设置超管](../product/workflows/accounts.md#重新设置超级管理员)直接设置凭据。每次隐藏输入成员 UUID、邮箱、新密码和确认密码，沿用下方密码校验和哈希规则。不得通过命令行参数、环境变量或文件传入密码。成功时撤销目标账户全部旧会话和未消费链接，换人时同时停用原账户并撤销其会话和链接。新凭据可直接登录，无需令牌。

## 登录与会话

部署命令、浏览器表单和服务端按 Unicode 码点计算密码长度。新密码为 12 至 256 个码点，登录和改密时输入的原密码上限为 256 个码点。浏览器保留完整输入并拒绝超长提交，避免按 UTF-16 码元截断密码。

使用邮箱和密码登录。服务端保存 Argon2id 哈希，在写事务外同时执行最多两项密码计算。失败提示统一，按账户与来源[限流](../operations/configuration.md#运行参数)。登录轮换会话标识，浏览器只持有 `HttpOnly`、`Secure`、`SameSite=Lax` Cookie。服务端保存标识摘要、会话版本和空闲、绝对过期时间。登录、激活、重置及业务写入都校验同源信息和绑定会话的 CSRF 令牌。参见 [OWASP 密码存储建议](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)和[请求防护建议](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)。

`GET /auth/csrf` 建立短期匿名会话或返回当前会话绑定的 CSRF 令牌。登录后同步轮换 CSRF 令牌。退出与人工重置申请只校验本地会话、Origin、CSRF 和限流，不触发成员同步。退出须持有登录会话，成功后撤销该会话并清除 Cookie。角色变更、改密、重置密码或停用账户时递增会话版本，使原会话失效。

当另一标签页轮换会话导致 `403 CSRF` 时，工作区清除旧数据，重新获取当前会话及本人身份，由用户核对后再次发起操作。只有退出成功才显示退出成功提示。目录检查失败时仍可退出。链接核验失败后重新检查，须等只读邮箱核验成功才展示密码表单。

每次业务请求检查账户状态、成员资格和当前角色。成员快照超过[资格有效期](../operations/configuration.md#运行参数)时先合并同步，失败则返回可重试的 `503`。依赖接入恢复时见[故障手册](../operations/incident-runbook.md)。业务对象范围由[授权检查](authorization.md)限制。

## 敏感数据

企业凭据由[部署环境或受控文件](../operations/configuration.md)注入。业务响应、日志、前端构建产物和审计排除密钥、密码、Cookie 和明文令牌。认证端点只按协议交付必要的会话 Cookie 与 CSRF 令牌。激活与重置链接通过[受控交付渠道](../product/workflows/accounts.md#初始化和人工交付)送达。

核对[A01–A04](../quality/acceptance.md#r1)与[A20](../quality/acceptance.md#r6)。

---

[返回文档首页](../README.md)
