import { randomUUID } from "node:crypto";
import { expect, test, type Page, type Route } from "@playwright/test";
import { button, handoff, login, setPassword } from "./helpers";
import type { Schema } from "../src/api/accounts";
import type { Scope } from "../src/api/usage";

async function assign(page: Page, name: string, ...people: string[]) {
  for (const person of people)
    await page
      .getByRole("row")
      .filter({ hasText: person })
      .getByRole("checkbox")
      .check();
  await button(page, "分配 / 调处").click();
  await page.getByLabel("目标研发处").selectOption({ label: name });
  await page.getByLabel("调处原因").fill("测试分工");
  await button(page, "确认调处").click();
  await expect(page.getByRole("status")).toContainText(
    `已更新 ${people.length} 人`,
  );
}

async function checkGroup(page: Page) {
  const metrics = page.locator(".usage-metrics dd");
  await expect(metrics).toHaveText([
    "12.50 Credits",
    "2 人",
    "1 人",
    "6.25 Credits",
  ]);
  const rows = page
    .getByRole("table", { name: "成员用量排行" })
    .locator("tbody tr");
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("甲处主管");
  await expect(rows.last()).toContainText("0.00");
}

async function start(page: Page) {
  await button(page, "用量查询").click();
  await expect(page.getByRole("option", { name: /当前周期/ })).toHaveCount(1);
  await button(page, "发起查询").click();
  await expect(page.getByText(/用量查询已完成/)).toBeVisible({
    timeout: 15000,
  });
}

test("A16–A17 四人对账、按组下钻、刷新失败、限额重读与调处撤权", async ({
  page,
  browser,
}) => {
  test.setTimeout(90000);
  const url = process.env.DASHBOARD_URL! + "/login";
  await page.goto(url);
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "研发处").click();
  for (const group of ["甲处", "乙处"]) {
    await button(page, "创建研发处").click();
    await page.getByLabel("研发处名称").fill(group);
    await button(page, "保存").click();
    await expect(
      page
        .getByRole("complementary")
        .getByRole("button")
        .filter({ hasText: group }),
    ).toBeVisible();
  }
  await assign(page, "甲处", "甲处主管", "甲处同事");
  await assign(page, "乙处", "乙处同事");

  const reader = await browser.newPage();
  const email = "reader@example.com";
  const password = randomUUID();
  await button(page, "成员目录").click();
  await page
    .getByRole("row")
    .filter({ hasText: "甲处同事" })
    .getByText("开通账户")
    .click();
  await page.getByLabel("登录邮箱").fill(email);
  await button(page, "确认开通").click();
  await setPassword(reader, await handoff(page, email), email, password);
  await login(reader, email, password);
  await expect(button(reader, "额度调整")).toHaveCount(0);
  await expect(button(reader, "接入状态")).toHaveCount(0);

  await start(page);
  await expect(page.locator(".usage-metrics dd")).toHaveText([
    "20.00 Credits",
    "4 人",
    "3 人",
    "5.00 Credits",
  ]);
  const groups = page.getByRole("table", { name: "研发处比较" });
  await expect(groups.locator("tbody tr")).toHaveCount(3);
  await expect(
    groups.getByRole("row").filter({ hasText: "待分配" }),
  ).toContainText("0.25");
  await expect(
    groups.getByRole("row").filter({ hasText: "乙处" }),
  ).toContainText("7.25");
  await groups.getByRole("button", { name: "甲处" }).press("Enter");
  await checkGroup(page);
  await button(page, "甲处主管").click();
  const detail = page.getByRole("dialog");
  await expect(detail).toContainText("查询 #1 用量");
  await expect(detail).toContainText("125.00%");
  await expect(detail).toContainText("-2.50 Credits");
  await expect(detail).toContainText("限额观测时间");
  // 另一个标签页完成调额。原查询保留用量，详情只刷新限额。
  const adjust = await page.context().newPage();
  await adjust.goto(url);
  await button(adjust, "额度调整").click();
  await adjust.getByLabel("搜索成员").fill("甲处主管");
  await adjust.getByRole("checkbox").check();
  await adjust.getByLabel("每人目标限额").fill("20");
  await adjust.getByLabel("调整原因").fill("看板联测");
  await button(adjust, "生成预览").click();
  await button(adjust, "确认调额（1 人）").click();
  await expect(adjust.getByRole("status")).toContainText("全部目标已核实");
  await adjust.close();
  await button(page, "重读当前限额").click();
  await expect(detail).toContainText("12.50 Credits");
  await expect(detail).toContainText("62.50%");
  await expect(detail).toContainText("7.50 Credits");
  await page.keyboard.press("Escape");
  await button(page, "返回全部分组").click();
  await expect(groups).toBeVisible();
  // 修改未提交的表单后刷新，仍沿用原查询，不能缩小到甲处。
  await page
    .getByRole("combobox", { name: "研发处" })
    .selectOption({ label: "甲处" });
  await button(page, "刷新").click();
  await expect(
    page.getByRole("heading", { name: "查询 #2 · 纳入 4 人" }),
  ).toBeVisible();
  await expect(groups).toBeVisible({ timeout: 15000 });
  const snapshot = await page.request.get(
    process.env.DASHBOARD_URL! + "/api/v1/usage/queries/2?page=1",
  );
  const { data: original } = (await snapshot.json()) as { data: Scope };
  expect(original.status).toBe("complete");
  // 模拟后台采集失败，旧结果和下钻仍须由真实本地接口再次授权。
  await page.route("**/usage/queries/2/refresh", (route) =>
    route.fulfill({
      json: {
        requestId: "failed",
        data: {
          ...original,
          id: 999,
          status: "failed",
          failureReason: "无法核实零用量",
          report: null,
          collectedStart: null,
          collectedEnd: null,
        },
      },
    }),
  );
  const recheck = page.waitForResponse((r) =>
    r.url().endsWith("/queries/2?page=1"),
  );
  await button(page, "刷新").click();
  await expect(page.getByRole("alert")).toContainText("本次没有用量结果");
  const previous = page.getByRole("region", { name: "上次成功结果" });
  await expect(previous).toContainText("上次成功结果 · 查询 #2");
  await expect(previous).toContainText("原采集时间");
  await expect(
    previous.getByRole("table", { name: "成员用量排行" }),
  ).toBeVisible();
  expect((await recheck).status()).toBe(200);

  // 旧报表的详情临时不可用时，本次失败任务仍要能够整次重查。
  await page.route("**/usage/queries/2/members/1", unavailable, { times: 1 });
  await button(page, "甲处主管").click();
  await expect(detail.getByRole("alert")).toContainText("读取暂时失败");
  await button(page, "重试读取详情").click();
  await expect(detail).toContainText("查询 #2 用量");
  await button(page, "关闭").click();
  await expect(button(page, "重新查询")).toBeEnabled();
  await expect(previous).toContainText("原采集时间");

  await expect(button(reader, "任务与审计")).toHaveCount(0);
  await button(reader, "甲处主管").click();
  await expect(reader.getByText("当前限额 · 20 Credits")).toBeVisible();
  await expect(reader.getByText(/调额|看板联测|上游示例操作人/)).toHaveCount(0);
  for (const path of [
    "members/1/quota-history",
    "integration",
    "jobs",
    "jobs/1",
    "audit-logs",
    "quota-operations/1",
    "quota-operations/1/batches",
  ]) {
    expect(
      (
        await reader.request.get(process.env.DASHBOARD_URL! + "/api/v1/" + path)
      ).status(),
    ).toBe(403);
  }
  await start(reader);
  await checkGroup(reader);
  await expect(
    reader.getByText(/研发处比较|全企业|乙处|新成员|待分配|调额/),
  ).toHaveCount(0);
  await button(reader, "甲处主管").click();
  await expect(reader.getByRole("dialog")).toContainText("20 Credits");
  await button(reader, "关闭").click();
  await reader.getByLabel("查询 ID").fill("1");
  await button(reader, "重开查询").click();
  await expect(reader.getByRole("alert")).toContainText("查询或所选范围不存在");
  await expect(reader.getByRole("table")).toHaveCount(0);
  await reader.getByLabel("查询 ID").fill("3");
  await button(reader, "重开查询").click();
  await checkGroup(reader);
  await button(page, "研发处").click();
  await assign(page, "乙处", "甲处同事");
  await button(reader, "刷新").click();
  await expect(button(reader, "登录")).toBeVisible();
  await expect(reader.getByText(/甲处主管|12.50/)).toHaveCount(0);
  await reader.close();
});

const dashboardUrl = () => process.env.DASHBOARD_URL! + "/login";
const memberPath = "**/usage/queries/*/members/1";
const missing = {
  status: 404,
  json: {
    requestId: "not-found",
    error: { code: "NOT_FOUND", message: "查询或所选范围不存在" },
  },
};
const unavailable = (route: Route) =>
  route.fulfill({
    status: 503,
    json: {
      requestId: "unavailable",
      error: { code: "UNAVAILABLE", message: "读取暂时失败", retryable: true },
    },
  });

async function openReport(page: Page) {
  await page.goto(dashboardUrl());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await start(page);
  await expect(button(page, "甲处主管")).toBeVisible();
}

function holdResponse() {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { held, release };
}

// 先确认请求已到达，再关闭详情。由各用例决定响应内容及到达次序。
async function closeWhileReading(
  page: Page,
  reply: (route: Route, first: boolean) => Promise<void>,
) {
  const { held, release } = holdResponse();
  let calls = 0;
  await page.route(memberPath, async (route) => {
    const first = ++calls === 1;
    if (first) await held;
    await reply(route, first);
  });
  await button(page, "甲处主管").click();
  await expect.poll(() => calls).toBe(1);
  await button(page, "关闭").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  return async () => {
    const done = page.waitForEvent("requestfinished", (r) =>
      r.url().endsWith("/members/1"),
    );
    release();
    await done;
  };
}

test("CR-001 详情关闭后收到越权响应仍清除当前报表", async ({ page }) => {
  await openReport(page);
  const respond = await closeWhileReading(page, (route) =>
    route.fulfill(missing),
  );
  await respond();
  await expect(page.getByRole("alert")).toContainText("查询或所选范围不存在");
  await expect(page.getByRole("region", { name: "用量看板" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /纳入/ })).toHaveCount(0);
  await expect(
    page.getByRole("main").getByText("甲处主管", { exact: true }),
  ).toHaveCount(0);
});

test("CR-001 上一份报表的延迟拒绝不清除新查询", async ({ page }) => {
  await openReport(page);
  const respond = await closeWhileReading(page, (route) =>
    route.fulfill(missing),
  );
  const refreshed = page.waitForResponse((r) => r.url().endsWith("/refresh"));
  await button(page, "刷新").click();
  const {
    data: { id },
  } = (await (await refreshed).json()) as { data: Scope };
  await expect(button(page, "甲处主管")).toBeVisible({ timeout: 15000 });
  await respond();
  await button(page, "乙处同事").click();
  await expect(page.getByRole("dialog")).toContainText(`查询 #${id} 用量`);
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("复审 CR-001 旧 ID 自动复核并重新显示后，仍处理复核前发出的详情请求", async ({
  page,
}) => {
  await openReport(page);
  await page.route("**/usage/queries/*/refresh", unavailable);
  await button(page, "刷新").click();
  const previous = page.getByRole("region", { name: "上次成功结果" });
  await expect(previous).toContainText("原采集时间");
  const respond = await closeWhileReading(page, (route) =>
    route.fulfill(missing),
  );

  // 模拟标签页恢复可见。暂停旧 ID 复核，确保看板确实卸载过。
  const recheck = holdResponse();
  await page.route("**/usage/queries/*?page=1", async (route) => {
    await recheck.held;
    await route.continue();
  });
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(previous).toHaveCount(0);
  recheck.release();
  await expect(
    previous.getByRole("table", { name: "成员用量排行" }),
  ).toBeVisible();
  await respond();
  await expect(page.getByRole("alert")).toContainText("查询或所选范围不存在");
  await expect(previous).toHaveCount(0);
  await expect(page.getByRole("region", { name: "用量看板" })).toHaveCount(0);
});

test("复审 CR-002 详情跨过周期终点后只保留用量和限额观测", async ({ page }) => {
  await page.clock.install();
  const cycles = page.waitForResponse((r) => r.url().endsWith("/quota-cycles"));
  await openReport(page);
  const { data } = (await (await cycles).json()) as {
    data: Schema["CycleOptions"];
  };
  const current = data.cycles.find((c) => c.id === data.currentId)!;
  const end = Date.parse(current.endExclusive);
  const next = {
    ...current,
    id: current.id + 1,
    startAt: current.endExclusive,
    endExclusive: new Date(end + 86400000).toISOString(),
  };
  const refresh = holdResponse();
  await page.route("**/quota-cycles", async (route) => {
    await refresh.held;
    await route.fulfill({
      json: {
        requestId: "next-cycle",
        data: { ...data, cycles: [next, current], currentId: next.id },
      },
    });
  });
  await button(page, "甲处主管").click();
  const detail = page.getByRole("dialog");
  await expect(detail).toContainText("利用率");
  await expect(detail).toContainText("剩余量");
  const pending = page.waitForRequest((r) => r.url().endsWith("/quota-cycles"));
  await page.clock.fastForward(
    end - (await page.evaluate(() => Date.now())) + 1,
  );
  await pending;
  await expect(detail).not.toContainText(/利用率|剩余量/);
  refresh.release();
  await expect(page.getByRole("option", { name: /已记录周期/ })).toHaveCount(1);
  await expect(detail).toContainText("12.50 Credits");
  await expect(detail).toContainText("限额观测时间");
  await expect(detail).not.toContainText(/利用率|剩余量/);
});

test("CR-002 关闭后重开同一成员发出新请求，晚到的旧限额不会覆盖新值", async ({
  page,
}) => {
  await openReport(page);
  const respond = await closeWhileReading(page, async (route, first) => {
    const snapshot = await route.fetch();
    const body = (await snapshot.json()) as { data: Record<string, unknown> };
    await route.fulfill({
      json: { ...body, data: { ...body.data, currentLimit: first ? 10 : 20 } },
    });
  });
  await button(page, "甲处主管").click();
  const detail = page.getByRole("dialog");
  await expect(detail).toContainText("20 Credits");
  await respond();
  await expect(detail).toContainText("20 Credits");
});

test("CR-003 待分配成员调入研发处后刷新返回 404，独立复核旧 ID", async ({
  page,
}) => {
  await page.goto(dashboardUrl());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "用量查询").click();
  await expect(page.getByRole("option", { name: /当前周期/ })).toHaveCount(1);
  await page
    .getByRole("combobox", { name: "研发处" })
    .selectOption("unassigned");
  await page.getByLabel("成员范围").selectOption("some");
  await page.getByRole("listbox").selectOption("4");
  const created = page.waitForResponse((r) =>
    r.url().endsWith("/usage/queries"),
  );
  await button(page, "发起查询").click();
  await expect(button(page, "新成员")).toBeVisible({ timeout: 15000 });
  const {
    data: { id },
  } = (await (await created).json()) as { data: Scope };
  const org = await page.context().newPage();
  await org.goto(dashboardUrl());
  await button(org, "研发处").click();
  await button(org, "创建研发处").click();
  await org.getByLabel("研发处名称").fill("验证处");
  await button(org, "保存").click();
  await expect(org.getByRole("complementary")).toContainText("验证处");
  await assign(org, "验证处", "新成员");
  await org.close();
  const refresh = page.waitForResponse((r) =>
    r.url().endsWith(`/queries/${id}/refresh`),
  );
  await button(page, "刷新").click();
  expect((await refresh).status()).toBe(404);
  const previous = page.getByRole("region", { name: "上次成功结果" });
  await expect(previous).toContainText(`上次成功结果 · 查询 #${id}`);
  await expect(previous).toContainText("原采集时间");
  await expect(
    previous.getByRole("table", { name: "成员用量排行" }),
  ).toContainText("待分配");

  await page.getByLabel("查询 ID").fill(String(id));
  await button(page, "重开查询").click();
  await expect(button(page, "刷新")).toBeVisible();
  const oldQuery = `**/usage/queries/${id}?page=1`;
  await page.route(oldQuery, (route) => route.fulfill(missing));
  await page.route(oldQuery, unavailable, { times: 1 });
  await button(page, "刷新").click();
  const retry = button(page, `重试读取上次查询 #${id}`);
  await expect(retry).toBeVisible();
  await expect(previous).toHaveCount(0);
  const checked = page.waitForResponse((r) =>
    r.url().endsWith(`/queries/${id}?page=1`),
  );
  await retry.click();
  expect((await checked).status()).toBe(404);
  await expect(page.getByRole("alert")).toContainText("查询或所选范围不存在");
  await expect(retry).toHaveCount(0);
  await expect(previous).toHaveCount(0);
  await expect(page.getByRole("region", { name: "用量看板" })).toHaveCount(0);
});

test("CR-004 排行 503、详情断网后可按原 ID 重试，不重新采集", async ({
  page,
}) => {
  await page.route("**/usage/queries/*/members?*", unavailable, { times: 1 });
  await page.goto(dashboardUrl());
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  const created = page.waitForResponse((r) =>
    r.url().endsWith("/usage/queries"),
  );
  await start(page);
  const {
    data: { id },
  } = (await (await created).json()) as { data: Scope };
  await expect(page.getByRole("alert")).toContainText("读取暂时失败");
  const header = page.getByRole("heading", { name: `查询 #${id} · 纳入 4 人` });
  await expect(header).toBeVisible();
  await button(page, "重试读取看板").click();
  await expect(button(page, "甲处主管")).toBeVisible();
  await expect(header).toBeVisible();
  await page.route(memberPath, (route) => route.abort("failed"), { times: 1 });
  await button(page, "甲处主管").click();
  const detail = page.getByRole("dialog");
  await expect(detail.getByRole("alert")).toContainText("请检查网络后重试");
  await button(page, "重试读取详情").click();
  await expect(detail).toContainText(`查询 #${id} 用量`);
  await button(page, "关闭").click();
  await expect(header).toBeVisible();
});
