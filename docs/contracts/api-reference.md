<!-- 由 apps/server/app/main.py 的 FastAPI 路由和模型生成，请勿手改。 -->

# CodeBuddy 内部控制台接口参考

版本 `0.1.0` · [OpenAPI 定义](openapi.yaml) · [调用约定](api-guidelines.md)

## 检查本地服务响应

`GET /api/v1/health` · `getHealth`

公开只读，仅确认本地接口可以响应。不查询数据库或企业服务。

响应状态码 200
