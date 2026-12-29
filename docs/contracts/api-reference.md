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

P5。首次确认本人预览须传 execute=true 授权执行。原键与预览 ID 重放可省略声明，不续期。

响应状态码 202、401、403、404、409、422、429、503

## 读取可见成员资料和当前限额

`GET /api/v1/members/{id}` · `member_quota_api_v1_members__id__get`

P2。按当前研发处范围复核，始终排除操作人、上游操作时间和调额历史。

响应状态码 200、401、403、404、409、422、429、503

## 检索企业调额任务

`GET /api/v1/jobs` · `jobs_api_v1_jobs_get`

P6。按任务、目标成员或请求 ID 筛选，默认最新在前。

响应状态码 200、401、403、404、409、422、429、503

## 查看成员调额历史

`GET /api/v1/members/{id}/quota-history` · `member_history_api_v1_members__id__quota_history_get`

P6。仅返回该成员曾被占用的调额任务，逐人结果见任务详情。

响应状态码 200、401、403、404、409、422、429、503

## 查看调额逐人结果与审计

`GET /api/v1/quota-operations/{id}` · `quota_operation_api_v1_quota_operations__id__get`

P6。按企业读取。批次响应与逐人观测独立，目标已核实不代表写调用已确认。

响应状态码 200、401、403、404、409、422、429、503

## 查看企业调额任务详情

`GET /api/v1/jobs/{id}` · `quota_operation_api_v1_jobs__id__get`

P6。按企业读取。批次响应与逐人观测独立，目标已核实不代表写调用已确认。

响应状态码 200、401、403、404、409、422、429、503

## 查看调额发送批次

`GET /api/v1/quota-operations/{id}/batches` · `quota_batches_api_v1_quota_operations__id__batches_get`

P6。返回各批成员、发送意图、上游响应及回查进度。

响应状态码 200、401、403、404、409、422、429、503

## 检索调额审计

`GET /api/v1/audit-logs` · `quota_audit_api_v1_audit_logs_get`

P6。仅本企业调额审计。按任务、目标成员或请求 ID 筛选。

响应状态码 200、401、403、404、409、422、429、503

## 只读复核待核实的调额目标

`POST /api/v1/quota-operations/{id}/reconcile` · `reconcile_api_v1_quota_operations__id__reconcile_post`

P5。仅待复核任务可再次回查，已核实成员不参与，不重发调额请求。

响应状态码 200、401、403、404、409、422、429、503

## 人工结束待复核任务

`POST /api/v1/quota-operations/{id}/resolve` · `resolve_api_v1_quota_operations__id__resolve_post`

P5。确认执行已结束，记录证据、风险与原因并释放占用。后续调整需新预览。

响应状态码 200、401、403、404、409、422、429、503

## 查看企业接入状态

`GET /api/v1/integration` · `integration_status_api_v1_integration_get`

P7。仅返回接入版本、读取配置、调额写入开关及最近成功的全量同步时间。

响应状态码 200、401、403、422、429、503

## 测试企业只读连接

`POST /api/v1/integration/test` · `test_connection_api_v1_integration_test_post`

P7。仅读取成员首页。成功及探测失败均标明实际接入版本，不验证调额写入能力。

响应状态码 200、401、403、422、429、503
