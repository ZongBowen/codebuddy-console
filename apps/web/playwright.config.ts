import { randomUUID } from "node:crypto";
import { defineConfig } from "@playwright/test";

// 主进程每轮生成，工作进程与测试服务共用，忽略外部传入的密码。
if (process.env.TEST_WORKER_INDEX === undefined)
  process.env.E2E_PASSWORD = randomUUID();
// Playwright 1.66 的失败上下文会采集密码框和交付弹窗的值。
process.env.PLAYWRIGHT_NO_COPY_PROMPT = "1";

// 各组浏览器分别使用独立的临时库和限流计数，避免并行运行时互相影响。
function server(stderr: RegExp, args = "") {
  return {
    command:
      "uv run --locked --directory ../server python -m scripts.serve_test" +
      args,
    wait: { stderr },
    gracefulShutdown: { signal: "SIGINT" as const, timeout: 10000 },
  };
}

export default defineConfig({
  testDir: "./e2e",
  use: {
    channel: "chrome",
    trace: "off",
    screenshot: "off",
    video: "off",
    launchOptions: { executablePath: process.env.CHROME_PATH },
  },
  webServer: [
    server(/测试服务地址 (?<console_url>http:\/\/127\.0\.0\.1:\d+)/),
    server(/测试服务地址 (?<integration_url>http:\/\/127\.0\.0\.1:\d+)/),
    server(/测试服务地址 (?<usage_url>http:\/\/127\.0\.0\.1:\d+)/),
    server(
      /测试服务地址 (?<dashboard_url>http:\/\/127\.0\.0\.1:\d+)/,
      " --dashboard",
    ),
    server(/测试服务地址 (?<department_url>http:\/\/127\.0\.0\.1:\d+)/),
    server(
      /测试服务地址 (?<quota_url>http:\/\/127\.0\.0\.1:\d+)/,
      " --dashboard",
    ),
  ],
});
