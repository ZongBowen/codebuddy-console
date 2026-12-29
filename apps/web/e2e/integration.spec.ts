import { expect, test } from "@playwright/test";
import { button, login } from "./helpers";

test("A20 超管主动测试只读连接，失败后可重试", async ({ page }) => {
  await page.goto(process.env.INTEGRATION_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  let attempts = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/v1/integration/test")) {
      attempts++;
      expect(request.method()).toBe("POST");
      expect(request.postData()).toBeNull();
    }
  });
  await button(page, "接入状态").click();
  await expect(page.getByText("default")).toBeVisible();
  await expect(page.getByText("仅限读取")).toBeVisible();
  expect(attempts).toBe(0);
  // 测试服务在初始化和激活交付后，第三次成员读取固定返回 403。
  const probe = button(page, "测试连接");
  await probe.press("Enter");
  await expect(page.getByRole("alert")).toContainText("成员接口读取失败");
  await expect(page.getByRole("alert")).toContainText("请求 ID");
  await probe.click();
  await expect(page.getByRole("status")).toContainText("成员接口连接成功");
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(attempts).toBe(2);
});

test("CR-001 恢复可见或探测结束时只显示当前接入版本的结果", async ({
  page,
}) => {
  let version = "release-A";
  let probed = version;
  let failed = false;
  let tests = 0;
  await page.route("**/api/v1/integration", (route) =>
    route.fulfill({
      json: {
        data: {
          integrationVersion: version,
          readProfile: "default",
          quotaWriteEnabled: false,
          lastSyncAt: "2026-12-29T01:00:00Z",
        },
        requestId: "status",
      },
    }),
  );
  await page.route("**/api/v1/integration/test", (route) => {
    tests++;
    return route.fulfill({
      status: failed ? 503 : 200,
      json: failed
        ? {
            integrationVersion: probed,
            error: {
              code: "CONNECTION_FAILED",
              message: "成员接口读取失败",
              retryable: true,
            },
            requestId: "failed-" + probed,
          }
        : {
            data: {
              checkedAt: "2026-12-29T01:02:00Z",
              integrationVersion: probed,
            },
            requestId: "ok-" + probed,
          },
    });
  });
  await page.goto(process.env.INTEGRATION_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "接入状态").click();
  const probe = button(page, "测试连接");
  await probe.click();
  await expect(page.getByRole("status")).toContainText("ok-release-A");
  async function rotate(next: string) {
    version = next;
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    await expect(page.getByText(version, { exact: true })).toBeVisible();
    await expect(page.getByText(/请求 ID/)).toHaveCount(0);
  }
  await rotate("release-B");
  await rotate("release-A");
  // 页面仍显示 A，实际处理测试的服务已轮换到 B。失败后也需重新读状态。
  version = probed = "release-B";
  failed = true;
  await probe.click();
  await expect(page.getByText(version, { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("failed-release-B");
  await rotate("release-C");
  // A 的返回晚于版本切换，不能当成当前版本的反馈。
  probed = "release-A";
  for (failed of [false, true]) {
    const refreshed = page.waitForResponse("**/api/v1/integration");
    await probe.click();
    await refreshed;
    await expect(probe).toBeEnabled();
    await expect(
      page.getByText(/请求 ID|成员接口连接成功|成员接口读取失败/),
    ).toHaveCount(0);
  }
  expect(tests).toBe(4);
});

test("复审 CR-002 在途探测跨过 A、B、A 后不能重新显示", async ({ page }) => {
  let version = "A";
  let attempts = 0;
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/v1/integration", (route) =>
    route.fulfill({
      json: {
        data: {
          integrationVersion: version,
          readProfile: "default",
          quotaWriteEnabled: false,
          lastSyncAt: "2026-12-29T01:00:00Z",
        },
        requestId: "status",
      },
    }),
  );
  await page.route("**/api/v1/integration/test", async (route) => {
    if (++attempts === 1) await waiting;
    await route.fulfill({
      json: {
        data: { checkedAt: "2026-12-29T01:02:00Z", integrationVersion: "A" },
        requestId: "probe-" + attempts,
      },
    });
  });
  await page.goto(process.env.INTEGRATION_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "接入状态").click();
  const probe = button(page, "测试连接");
  await probe.click();
  await expect.poll(() => attempts).toBe(1);
  for (const next of ["B", "A"]) {
    version = next;
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    await expect(page.locator("dd").first()).toHaveText(next);
  }
  release();
  await expect(probe).toBeEnabled();
  await expect(page.getByText(/probe-1|成员接口连接成功/)).toHaveCount(0);
  await probe.click();
  await expect(page.getByRole("status")).toContainText("probe-2");
});

for (const pending of ["探测", "状态刷新"]) {
  test(`复审 CR-003 旧${pending}的 401 不清除新工作区或触发额外刷新`, async ({
    page,
  }) => {
    await page.goto(process.env.INTEGRATION_URL! + "/login");
    const enter = () =>
      login(page, "owner@example.com", process.env.E2E_PASSWORD!);
    await enter();
    await button(page, "接入状态").click();
    await expect(button(page, "测试连接")).toBeVisible();
    // 模拟已到达的响应不再受 fetch 取消控制，验证广播全局身份事件前的二次检查。
    await page.evaluate(
      (path) => {
        const original = window.fetch.bind(window);
        window.fetch = async (url, init) => {
          if (url !== path) return original(url, init);
          window.fetch = original;
          document.documentElement.dataset.waiting = "true";
          await new Promise<void>((resolve) =>
            window.addEventListener("release-probe", () => resolve(), {
              once: true,
            }),
          );
          document.documentElement.dataset.canceled = String(
            init?.signal?.aborted,
          );
          return Response.json(
            {
              error: { code: "UNAUTHORIZED", message: "旧会话失效" },
              requestId: "old-probe",
            },
            { status: 401 },
          );
        };
      },
      pending === "探测" ? "/api/v1/integration/test" : "/api/v1/integration",
    );
    await button(page, "测试连接").click();
    await expect(page.locator("html")).toHaveAttribute("data-waiting", "true");
    let reads = 0;
    page.on("request", (request) => {
      if (request.url().endsWith("/api/v1/integration")) reads++;
    });
    await button(page, "退出登录").click();
    await enter();
    await page.evaluate(() => window.dispatchEvent(new Event("release-probe")));
    await expect(page.locator("html")).toHaveAttribute("data-canceled", "true");
    await expect(button(page, "退出登录")).toBeVisible();
    await button(page, "个人设置").click();
    await expect(page.getByRole("heading", { name: "个人设置" })).toBeVisible();
    expect(reads).toBe(0);
  });
}
