import { randomBytes, randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import {
  button,
  url,
  login,
  handoff,
  setPassword,
  fillPassword,
  openLink,
} from "./helpers";

const admin = "admin@example.com";

test("A20 登录框允许 256 个 Unicode 码点，超长时拒绝提交且不截断", async ({
  page,
}) => {
  await page.goto(url());
  const input = page.getByLabel("密码", { exact: true });
  await fillPassword(
    input,
    randomBytes(192).toString("base64url").slice(0, 255),
  );
  // setRangeText 会绕过 maxLength，最后一个码点用浏览器实际插入。
  await page.keyboard.insertText("🔐");
  const state = () =>
    input.evaluate((el: HTMLInputElement) => ({
      length: Array.from(el.value).length,
      valid: el.validity.valid,
    }));
  expect(await state()).toEqual({ length: 256, valid: true });
  await page.keyboard.insertText("🔐");
  expect(await state()).toEqual({ length: 257, valid: false });
});

test("A02–A04 两种角色、交付、换绑、重置、停用与目录撤权", async ({
  page,
  browser,
}) => {
  test.setTimeout(60000);
  page.setDefaultTimeout(6000);
  await page.goto(url());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await page
    .getByLabel("姓名或 UUID")
    .fill("00000000-0000-0000-0000-000000000002");
  await button(page, "搜索").click();
  await expect(button(page, "开通账户")).toHaveCount(1);
  await button(page, "开通账户").click();
  await page.getByLabel("登录邮箱").fill(admin);
  await button(page, "确认开通").click();
  const guest = await browser.newPage();
  const first = randomUUID().slice(0, 11) + "🔐";
  const firstLink = await handoff(page, admin);
  await setPassword(guest, firstLink, admin, first);
  await openLink(guest, firstLink);
  await expect(guest.getByRole("alert")).toContainText("链接无效");
  await guest.getByText("返回登录").click();
  await login(guest, admin, first, "个人设置");
  await expect(button(guest, "账户管理")).toHaveCount(0);
  await expect(guest.getByText(/尚未分配研发处/)).toBeVisible();
  await expect(button(guest, "成员目录")).toHaveCount(0);
  await expect(button(guest, "同步成员")).toHaveCount(0);
  await expect(button(guest, "开通账户")).toHaveCount(0);
  const accountRow = page.getByRole("row").filter({ hasText: admin });
  await accountRow.getByText("管理", { exact: true }).click();
  await page.getByLabel("新登录邮箱").fill("OWNER@example.com");
  await button(page, "换绑邮箱").click();
  await expect(page.getByRole("alert")).toContainText("已被占用");
  const newEmail = "new@example.com";
  await page.getByLabel("新登录邮箱").fill(newEmail);
  await button(page, "换绑邮箱").click();
  await expect(page.getByRole("cell", { name: newEmail })).toBeVisible();
  await guest.reload();
  await expect(button(guest, "登录")).toBeVisible();

  await setPassword(guest, await handoff(page, newEmail), newEmail, first);
  await login(guest, newEmail, first, "个人设置");
  await page.getByLabel("登录邮箱").fill(newEmail);
  await button(page, "搜索").click();
  await expect(page.getByText("共 1 人")).toBeVisible();
  const receiver = await browser.newPage();
  const next = randomBytes(192).toString("base64url").slice(0, 255) + "🔐";
  await setPassword(
    receiver,
    await handoff(page, newEmail, true),
    newEmail,
    next,
  );
  await guest.reload();
  await button(guest, "忘记密码").click();
  await guest.getByLabel("登录邮箱").fill(newEmail);
  await button(guest, "查看重置方式").click();
  await expect(guest.getByRole("status")).toContainText("请联系超级管理员");
  await login(receiver, newEmail, next, "个人设置");
  await button(receiver, "个人设置").click();
  await fillPassword(receiver.getByLabel("当前密码"), next);
  const newPassword = receiver.getByLabel("新密码");
  await fillPassword(newPassword, first.slice(1));
  expect(
    await newPassword.evaluate((el: HTMLInputElement) => el.validity.valid),
  ).toBe(false);
  await fillPassword(newPassword, first);
  await button(receiver, "修改密码").click();
  await login(receiver, newEmail, first, "个人设置");
  const updated = page.getByRole("row").filter({ hasText: newEmail });
  await updated.getByText("管理", { exact: true }).click();
  await button(page, "停用账户").click();
  await expect(updated).toContainText("已停用");
  await receiver.reload();
  await expect(button(receiver, "登录")).toBeVisible();
  await updated.getByText("管理", { exact: true }).click();
  await button(page, "复核并恢复").click();

  await setPassword(receiver, await handoff(page, newEmail), newEmail, next);
  await login(receiver, newEmail, next, "个人设置");
  await button(page, "成员目录").click();
  await button(page, "同步成员").click();
  await expect(page.getByRole("alert")).toContainText("成员同步未完成");
  await receiver.reload();
  await expect(button(receiver, "个人设置")).toBeVisible();
  await button(page, "同步成员").click();
  await expect(page.getByText("已离开")).toBeVisible();
  await receiver.reload();
  await expect(button(receiver, "登录")).toBeVisible();
  await button(page, "退出登录").click();
  await expect(button(page, "登录")).toBeVisible();
  await receiver.close();
  await guest.close();
});

test("交付弹窗保留核验时的邮箱与版本，跨账户激活后原会话失效", async ({
  page,
  browser,
}) => {
  const operator = await browser.newPage();
  const original = "handoff@example.com";
  const changed = "rebound@example.com";
  await page.goto(url());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await page
    .getByLabel("姓名或 UUID")
    .fill("00000000-0000-0000-0000-000000000003");
  await button(page, "搜索").click();
  await expect(button(page, "开通账户")).toHaveCount(1);
  await button(page, "开通账户").click();
  await page.getByLabel("登录邮箱").fill(original);
  await button(page, "确认开通").click();
  const row = page.getByRole("row").filter({ hasText: original });
  await row.getByText("交付激活链接").click();
  await operator.goto(url());
  await login(operator, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(operator, "账户管理").click();
  await operator
    .getByRole("row")
    .filter({ hasText: original })
    .getByText("管理", { exact: true })
    .click();
  await operator.getByLabel("新登录邮箱").fill(changed);
  await button(operator, "换绑邮箱").click();
  await expect(operator.getByRole("cell", { name: changed })).toBeVisible();
  await button(page, "生成一次性链接").click();
  await expect(page.getByRole("alert")).toContainText("重新核验");
  await expect(button(page, "生成一次性链接")).toBeDisabled();
  await expect(page.getByLabel("一次性链接", { exact: true })).toHaveCount(0);
  await button(page, "关闭").click();
  const link = await handoff(page, changed);
  await setPassword(operator, link, changed, randomUUID());
  await operator.reload();
  await expect(button(operator, "登录")).toBeVisible();
  await page.reload();
  await expect(button(page, "账户管理")).toBeVisible();
  await operator.close();
});

test("搜索后顶部时间跟随列表采样时间", async ({ page }) => {
  await page.goto(url());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  const sampledAt = "2030-08-09T12:34:56Z";
  await page.route("**/api/v1/members?**", async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as { meta: { sampledAt: string } };
    body.meta.sampledAt = sampledAt;
    await route.fulfill({ response, json: body });
  });
  await page.getByLabel("姓名或 UUID").fill("示例主管");
  await button(page, "搜索").click();
  await expect(page.getByText("共 1 人")).toBeVisible();
  const display = await page.evaluate(
    (value) => new Date(value).toLocaleString("zh-CN", { hour12: false }),
    sampledAt,
  );
  await expect(page.getByRole("banner")).toContainText(display);
});

test("另一标签页重新登录后，先核验新会话，再实际退出", async ({
  page,
  context,
}) => {
  await page.goto(url());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  const other = await context.newPage();
  await other.goto(url());
  await button(other, "退出登录").click();
  await login(other, "owner@example.com", process.env.E2E_PASSWORD!);

  const failure = page.waitForResponse("**/api/v1/auth/logout");
  await button(page, "退出登录").click();
  expect((await failure).status()).toBe(403);
  await expect(page.getByRole("status")).toContainText("会话已变化");
  await expect(button(page, "登录")).toHaveCount(0);
  const success = page.waitForResponse("**/api/v1/auth/logout");
  await button(page, "退出登录").click();
  expect((await success).status()).toBe(200);
  await expect(button(page, "登录")).toBeVisible();
  await other.reload();
  await expect(button(other, "登录")).toBeVisible();
});

const unavailable = {
  status: 503,
  json: {
    requestId: "simulated",
    error: {
      code: "DIRECTORY_UNAVAILABLE",
      message: "成员同步未完成",
      retryable: true,
    },
  },
};

test("目录检查中断时可以退出并撤销本地会话", async ({ page }) => {
  await page.goto(url());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await page.route("**/api/v1/me", (route) => route.fulfill(unavailable));
  await page.reload();
  await expect(page.getByRole("alert")).toContainText("成员同步未完成");
  const logout = page.waitForResponse("**/api/v1/auth/logout");
  await button(page, "退出登录").click();
  expect((await logout).status()).toBe(200);
  await expect(page.getByRole("status")).toContainText("已退出登录");
  await page.unroute("**/api/v1/me");
  await page.reload();
  await expect(button(page, "登录")).toBeVisible();
});

for (const purpose of ["activation", "reset"]) {
  test(purpose + " 链接重试须先核对绑定邮箱", async ({ page }) => {
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    let attempts = 0;
    await page.route("**/api/v1/auth/csrf", (route) =>
      route.fulfill({
        json: { data: { csrfToken: "simulated" }, requestId: "simulated" },
      }),
    );
    await page.route("**/api/v1/auth/link", async (route) => {
      if (++attempts === 1) return route.fulfill(unavailable);
      await pending;
      await route.fulfill({
        json: {
          data: { email: "verified@example.com" },
          requestId: "simulated",
        },
      });
    });
    await openLink(page, url() + "#" + purpose + "=" + randomUUID());
    await expect(page.getByRole("alert")).toContainText("成员同步未完成");
    const retry = page.waitForRequest("**/api/v1/auth/link");
    await button(page, "重新检查").click();
    await retry;
    await expect(page.getByText("正在检查会话…")).toBeVisible();
    await expect(button(page, "设置密码")).toHaveCount(0);
    await expect(page.getByLabel("新密码")).toHaveCount(0);
    release();
    await expect(page.getByLabel("登录邮箱")).toHaveValue(
      "verified@example.com",
    );
    await expect(page.getByLabel("登录邮箱")).not.toBeEditable();
    await expect(button(page, "设置密码")).toBeVisible();
  });
}
