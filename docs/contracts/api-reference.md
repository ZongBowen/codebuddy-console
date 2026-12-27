<!-- 由 apps/server/app/main.py 的 FastAPI 路由和模型生成，请勿手改。 -->

# CodeBuddy 内部控制台接口参考

版本 `0.1.0` · [OpenAPI 定义](openapi.yaml) · [调用约定](api-guidelines.md)

## 检查本地服务响应

`GET /api/v1/health` · `getHealth`

公开只读，仅确认本地接口可以响应。不查询数据库或企业服务。

响应状态码 200

## 建立匿名会话或获取当前 CSRF 令牌

`GET /api/v1/auth/csrf` · `prepare_api_v1_auth_csrf_get`



响应状态码 200、401、403、404、422、429、503

## 登录并轮换会话

`POST /api/v1/auth/login` · `login_api_v1_auth_login_post`



响应状态码 200、401、403、404、422、429、503

## 查看人工重置方式

`POST /api/v1/auth/password-reset-requests` · `request_reset_api_v1_auth_password_reset_requests_post`

统一反馈，不查找邮箱，不签发链接。

响应状态码 200、401、403、404、422、429、503

## 验证用途并查看绑定邮箱

`POST /api/v1/auth/link` · `preview_api_v1_auth_link_post`



响应状态码 200、401、403、404、422、429、503

## 消费激活链接并设置密码

`POST /api/v1/auth/activate` · `activate_api_v1_auth_activate_post`



响应状态码 200、401、403、404、422、429、503

## 消费重置链接并设置密码

`POST /api/v1/auth/reset-password` · `reset_api_v1_auth_reset_password_post`



响应状态码 200、401、403、404、422、429、503

## 查看本人资料与能力

`GET /api/v1/me` · `me_api_v1_me_get`

P1。返回企业、本处或无业务范围及组织写权限。未分配的管理员仅有 P1。

响应状态码 200、401、403、404、422、429、503

## 修改本人密码并撤销全部会话

`POST /api/v1/me/change-password` · `change_password_api_v1_me_change_password_post`



响应状态码 200、401、403、404、422、429、503

## 退出当前会话

`POST /api/v1/auth/logout` · `logout_api_v1_auth_logout_post`



响应状态码 200、401、403、404、422、429、503

## 按姓名或 UUID 查找企业成员

`GET /api/v1/members` · `members_api_v1_members_get`

P3 读取。管理员仅可查本处，越界返回 404。仅超管返回调处预览所需的管理员标记。

响应状态码 200、401、403、404、422、429、503

## 手动同步成员目录

`POST /api/v1/members/sync` · `sync_api_v1_members_sync_post`

P3 写入。仅超管可手动同步，等待完整发布后返回同步轮次 ID。

响应状态码 200、401、403、404、422、429、503

## 按登录邮箱查询管理账户

`GET /api/v1/accounts` · `accounts_api_v1_accounts_get`

P4。按邮箱检索。返回账户版本、成员版本和当前归属，供重新授权时核对。

响应状态码 200、401、403、404、422、429、503

## 为有效企业成员开通管理账户

`POST /api/v1/accounts` · `create_api_v1_accounts_post`

P4。需要手填登录邮箱，成功后另行交付激活链接。

响应状态码 200、401、403、404、422、429、503

## 换绑邮箱、变更角色、停用、恢复或重新授权

`PATCH /api/v1/accounts/{id}` · `modify_api_v1_accounts__id__patch`

P4。调处撤权后提交 grant_admin、version 和 memberVersion 重新授权，须重新激活。

响应状态码 200、401、403、404、422、429、503、409

## 交付一次性激活链接

`POST /api/v1/accounts/{id}/activation` · `activation_api_v1_accounts__id__activation_post`

P4。仅待激活账户可用，重发会撤销之前的链接。

响应状态码 200、401、403、404、422、429、503、409

## 交付一次性重置链接

`POST /api/v1/accounts/{id}/reset` · `reset_link_api_v1_accounts__id__reset_post`

P4。仅已激活账户可用，重发会撤销之前的链接。

响应状态码 200、401、403、404、422、429、503、409

## 查看研发处和在册人数

`GET /api/v1/departments` · `departments_api_v1_departments_get`

P3 读取。管理员仅见本人所在处和本处人数。仅超管返回 meta.unassignedCount。

响应状态码 200、401、403、404、409、422、429、503

## 创建研发处

`POST /api/v1/departments` · `create_api_v1_departments_post`

仅超管可执行 P3 写入。名称规范化后在本企业内唯一，包括已归档的研发处。

响应状态码 200、401、403、404、409、422、429、503

## 重命名或归档研发处

`PATCH /api/v1/departments/{id}` · `modify_api_v1_departments__id__patch`

仅超管可执行 P3 写入。提交 name 或 action=archive。有在册成员时不能归档。

响应状态码 200、401、403、404、409、422、429、503

## 批量分配、调处或移出成员

`POST /api/v1/department-assignments` · `assign_api_v1_department_assignments_post`

仅超管。目标为空表示移出。管理员离开原处即降权。版本或降权名单冲突整批回滚。

响应状态码 200、401、403、404、409、422、429、503

## 读取当前周期与本企业已记录周期

`GET /api/v1/quota-cycles` · `quota_cycles_api_v1_quota_cycles_get`

P2。当前周期不可用时仍返回已记录的有效周期，可继续自定义查询。

响应状态码 200、401、403、404、422、429、503

## 创建用量查询并保存时间与人员范围

`POST /api/v1/usage/queries` · `create_query_api_v1_usage_queries_post`

P2。冻结时间与名单。需采集时先返回排队中的查询 ID，按 ID 读取进度和结果。

响应状态码 200、401、403、404、422、429、503

## 按原条件刷新或重新查询

`POST /api/v1/usage/queries/{id}/refresh` · `refresh_query_api_v1_usage_queries__id__refresh_post`

P2。复核原 ID，按原周期或自定义范围和原始筛选新建查询，重新确定实际截点和归属。

响应状态码 200、401、403、404、422、429、503

## 重新打开用量查询并读取采集状态

`GET /api/v1/usage/queries/{id}` · `read_query_api_v1_usage_queries__id__get`

P2。整份复核后返回原名单、归属及状态，仅完成时提供报表。

响应状态码 200、401、403、404、422、429、503

## 比较研发处用量

`GET /api/v1/usage/queries/{id}/departments` · `department_usage_api_v1_usage_queries__id__departments_get`

企业范围 P2。按成功快照的研发处归属分组，待分配单列。

响应状态码 200、401、403、404、422、429、503

## 读取用量概览与成员排行

`GET /api/v1/usage/queries/{id}/members` · `member_ranking_api_v1_usage_queries__id__members_get`

P2。复核整份成功报表后按原归属筛选，汇总所选范围，按用量降序分页。

响应状态码 200、401、403、404、422、429、503

## 读取成员用量与当前限额

`GET /api/v1/usage/queries/{id}/members/{memberId}` · `member_usage_api_v1_usage_queries__id__members__memberId__get`

P2。读取当前限额前后均核对权限。仅确认同一当前周期时提供利用率与剩余量。

响应状态码 200、401、403、404、422、429、503

## 生成调额预览

`POST /api/v1/quota-previews` · `create_quota_preview_api_v1_quota_previews_post`

P5。按成员或研发处固定逐人原值、绝对目标和当前周期。仅 ready 项参与确认。

响应状态码 200、401、403、404、409、422、429、503

## 读取本人调额预览

`GET /api/v1/quota-previews/{id}` · `read_quota_preview_api_v1_quota_previews__id__get`

P5。仅本人可重开已保存的预览，不重新采样或延长有效期。

响应状态码 200、401、403、404、409、422、429、503

## 确认调额并入队

`POST /api/v1/quota-operations` · `confirm_quota_api_v1_quota_operations_post`

P5。只接受本人预览 ID 和唯一幂等键。同键同请求返回原任务，不延长排队时限。

响应状态码 202、401、403、404、409、422、429、503
