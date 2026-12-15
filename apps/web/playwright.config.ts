import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  use: {
    channel: "chrome",
    launchOptions: { executablePath: process.env.CHROME_PATH },
  },
  webServer: {
    command:
      "uv run --locked --directory ../server python -m scripts.serve_test",
    wait: {
      stderr: /Uvicorn running on (?<console_url>http:\/\/127\.0\.0\.1:\d+)/,
    },
    gracefulShutdown: { signal: "SIGINT", timeout: 10_000 },
  },
});
