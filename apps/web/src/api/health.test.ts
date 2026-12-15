import { afterEach, expect, it, vi } from "vitest";
import { checkHealth } from "./health";

const valid = {
  data: { status: "ok" },
  meta: {},
  requestId: "28b6bfef-9a28-4c92-86cf-707b92387121",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

it("同源读取本地状态和请求 ID，跳过缓存并拒绝重定向", async () => {
  const request = vi.fn().mockResolvedValue(Response.json(valid));
  vi.stubGlobal("fetch", request);
  await expect(checkHealth()).resolves.toEqual(valid);
  expect(request).toHaveBeenCalledWith(
    "/api/v1/health",
    expect.objectContaining({
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    }),
  );
});

it("接受带字符集参数的 JSON 媒体类型，忽略大小写", async () => {
  const response = Response.json(valid, {
    headers: { "Content-Type": "Application/JSON; charset=utf-8" },
  });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  await expect(checkHealth()).resolves.toEqual(valid);
});

it.each(["text/plain", "application/jsonp", null])(
  "拒绝媒体类型错误或缺失的有效 JSON（%s）",
  async (contentType) => {
    const response = Response.json(valid);
    if (contentType) response.headers.set("Content-Type", contentType);
    else response.headers.delete("Content-Type");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
    await expect(checkHealth()).rejects.toThrow("响应格式异常");
  },
);

it.each([
  null,
  { ...valid, data: { status: "unknown" } },
  { ...valid, meta: [] },
  { ...valid, requestId: "invalid" },
  { data: valid.data, requestId: valid.requestId },
])("拒绝不符合契约的响应 %#", async (body) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(body)));
  await expect(checkHealth()).rejects.toThrow("响应格式异常");
});

it("HTTP 错误即使携带正常内容也不报告成功", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json(valid, { status: 503 })),
  );
  await expect(checkHealth()).rejects.toThrow("本地服务未正常响应");
});
