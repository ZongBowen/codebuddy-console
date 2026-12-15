import type { paths } from "./schema";

export const healthPath = "/api/v1/health";
type HealthResponse =
  paths[typeof healthPath]["get"]["responses"][200]["content"]["application/json"];

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

export async function checkHealth(): Promise<HealthResponse> {
  const response = await fetch(healthPath, {
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(10_000),
  });
  if (response.status !== 200) throw new Error("本地服务未正常响应");

  const mediaType = response.headers
    .get("Content-Type")
    ?.split(";", 1)[0]
    ?.trim()
    .toLowerCase();
  if (mediaType !== "application/json") throw new Error("响应格式异常");

  const body: unknown = await response.json();
  if (
    !isObject(body) ||
    !isObject(body.data) ||
    body.data.status !== "ok" ||
    !isObject(body.meta) ||
    Object.keys(body.meta).length !== 0 ||
    typeof body.requestId !== "string" ||
    !uuid.test(body.requestId)
  ) {
    throw new Error("响应格式异常");
  }
  return {
    data: { status: body.data.status },
    meta: {},
    requestId: body.requestId,
  };
}
