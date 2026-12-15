import { expect, test, type Route } from "@playwright/test";

test("生产页面、脚本、样式与本地服务来自同一来源", async ({ page }) => {
  const origin = process.env.CONSOLE_URL!;
  const assets: string[] = [];
  const origins = new Set<string>();
  page.on("request", (request) => origins.add(new URL(request.url()).origin));
  page.on("response", (response) => {
    const path = new URL(response.url()).pathname;
    if (path.startsWith("/assets/") && response.ok()) assets.push(path);
  });

  const first = page.waitForResponse(origin + "/api/v1/health");
  await page.goto(origin);
  const response = await first;
  expect(response.status()).toBe(200);
  expect(response.request().method()).toBe("GET");
  const { requestId } = (await response.json()) as { requestId: string };
  await expect(page.getByRole("status")).toContainText("本地服务响应正常");
  await expect(page.getByText(requestId)).toBeVisible();
  expect(origins).toEqual(new Set([origin]));
  expect(assets.some((path) => path.endsWith(".js"))).toBe(true);
  expect(assets.some((path) => path.endsWith(".css"))).toBe(true);
  await expect(page.getByRole("banner")).toHaveCSS("display", "flex");
});

test("同源 302 不跟随跳转，也不覆盖上次成功记录", async ({ page }) => {
  const origin = process.env.CONSOLE_URL!;
  await page.goto(origin);
  const status = page.getByRole("status");
  await expect(status).toContainText("本地服务响应正常");
  const previous = await page.locator("dd").allTextContents();

  // 跳转目标仍是实际健康接口，跟随跳转会得到结构正确的 200 响应。
  const target = origin + "/api/v1/health?redirected=1";
  const requests: string[] = [];
  page.on("request", (request) => requests.push(request.url()));
  await page.route("**/api/v1/health", (route) =>
    route.fulfill({ status: 302, headers: { Location: target } }),
  );
  await page.getByRole("button", { name: "重新检查" }).click();
  await expect(status).toContainText("检查失败，请重试");
  expect(requests).not.toContain(target);
  await expect(page.locator("dd")).toHaveText(previous);
});

test("503 后保持键盘焦点，直接再次按 Enter 即可重试", async ({ page }) => {
  const origin = process.env.CONSOLE_URL!;
  await page.goto(origin);
  const status = page.getByRole("status");
  await expect(status).toContainText("本地服务响应正常");
  const id = page.locator("dd").last();
  const previous = await id.innerText();
  const refresh = page.getByRole("button", { name: "重新检查" });

  await page.route(
    "**/api/v1/health",
    (route) => route.fulfill({ status: 503 }),
    { times: 1 },
  );
  await page.keyboard.press("Tab");
  await expect(refresh).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(status).toContainText("检查失败，请重试");
  await expect(id).toHaveText(previous);
  await expect(refresh).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(status).toContainText("本地服务响应正常");
  await expect(id).not.toHaveText(previous);
  await expect(refresh).toBeFocused();
});

test("检查进行中保留焦点，连续按键不重复发送请求", async ({ page }) => {
  const pending: Route[] = [];
  await page.route("**/api/v1/health", (route) => {
    pending.push(route);
  });
  await page.goto(process.env.CONSOLE_URL!);
  await expect.poll(() => pending.length).toBe(1);
  const refresh = page.getByRole("button", { name: "重新检查" });
  await expect(refresh).toBeDisabled();
  await page.keyboard.press("Tab");
  await expect(refresh).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Space");
  await pending[0]!.continue();
  await expect(page.getByRole("status")).toContainText("本地服务响应正常");
  await expect(refresh).toBeFocused();
  expect(pending).toHaveLength(1);
});
