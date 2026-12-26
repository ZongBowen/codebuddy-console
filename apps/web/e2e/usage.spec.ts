import { expect, test, type Page, type Route } from "@playwright/test";
import { button, login } from "./helpers";

test("A06、A07、A09 周期、自定义时间与调处后重开名单", async ({ page }) => {
  await page.goto(process.env.USAGE_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "用量查询").click();
  const period = page.getByLabel("统计时间");
  await expect(period.getByRole("option", { name: /当前周期/ })).toHaveCount(1);
  await button(page, "发起查询").click();
  await expect(
    page.getByRole("heading", { name: "查询 #1 · 纳入 5 人" }),
  ).toBeVisible();
  await expect(page.getByText(/仅保存了查询范围，未采集用量/)).toBeVisible();
  await expect(page.getByText(/已截到创建时的完整分钟/)).toBeVisible();
  await expect(
    page.getByRole("row").filter({ hasText: "示例成员" }),
  ).toHaveCount(2);
  await expect(page.getByText("加入日期未知")).toHaveCount(5);
  await button(page, "成员目录").click();
  await button(page, "用量查询").click();
  await expect(page.getByRole("status")).toContainText("当前无有效订阅");
  await expect(period.getByRole("option", { name: /已记录周期/ })).toHaveCount(
    1,
  );
  await period.selectOption("minute");
  await page.getByLabel("开始时间").fill("2026-12-01T14:30");
  await page.getByLabel("结束时间").fill("2026-12-01T15:00");
  await page.getByLabel("成员范围").selectOption("some");
  const members = page.getByRole("listbox");
  await expect(members.getByRole("option")).toHaveCount(5);
  await button(page, "发起查询").click();
  await expect(page.getByText("无符合条件的成员")).toBeVisible();
  await expect(page.getByText(/实际区间 .*14:30 至 .*15:00/)).toBeVisible();
  await members.selectOption("3");
  await period.selectOption("day");
  await page.getByLabel("开始日期").fill("2026-12-01");
  await page.getByLabel("结束日期").fill("2026-12-05");
  await button(page, "发起查询").click();
  await expect(
    page.getByRole("heading", { name: "查询 #3 · 纳入 1 人" }),
  ).toBeVisible();
  await expect(page.getByRole("table")).toContainText(
    "00000000-0000-0000-0000-000000000003",
  );
  await expect(
    page.getByText(/实际区间 .*12\/1 00:00 至 .*12\/6 00:00/),
  ).toBeVisible();
  await button(page, "研发处").click();
  await button(page, "创建研发处").click();
  await page.getByLabel("研发处名称").fill("甲处");
  await button(page, "保存").click();
  await page
    .getByRole("row")
    .filter({ hasText: "00000000-0000-0000-0000-000000000003" })
    .getByRole("checkbox")
    .check();
  await button(page, "分配 / 调处").click();
  await page.getByLabel("目标研发处").selectOption({ label: "甲处" });
  await page.getByLabel("调处原因").fill("调整分工");
  await button(page, "确认调处").click();
  await expect(page.getByRole("status")).toContainText("已更新 1 人");
  await button(page, "用量查询").click();
  await period.selectOption("day");
  await page.getByLabel("开始日期").fill("2026-12-01");
  await page.getByLabel("结束日期").fill("2026-12-05");
  await page
    .getByRole("combobox", { name: "研发处" })
    .selectOption({ label: "甲处" });
  await button(page, "发起查询").click();
  await expect(
    page.getByRole("heading", { name: "查询 #4 · 纳入 1 人" }),
  ).toBeVisible();
  await expect(page.getByRole("table")).toContainText("甲处");
  await page.getByLabel("查询 ID").fill("3");
  await button(page, "重开查询").click();
  await expect(page.getByRole("table")).toContainText("待分配");
  await page.getByLabel("查询 ID").fill("1");
  await button(page, "重开查询").click();
  await expect(
    page.getByRole("heading", { name: "查询 #1 · 纳入 5 人" }),
  ).toBeVisible();
  await page.getByLabel("查询 ID").fill("999");
  await button(page, "重开查询").click();
  await expect(page.getByRole("alert")).toContainText("查询或所选范围不存在");
  await expect(page.getByRole("table")).toHaveCount(0);
});

const epoch = Date.parse("2030-01-01T00:00:00Z");
const instant = (minute: number) =>
  new Date(epoch + minute * 60000).toISOString();

async function expectSample(page: Page, minute: number) {
  const display = await page.evaluate(
    (value) => new Date(value).toLocaleString("zh-CN", { hour12: false }),
    instant(minute),
  );
  await expect(page.getByRole("banner")).toContainText(display);
}

async function cyclePage(page: Page, stale = false) {
  await page.clock.install({ time: new Date(epoch + 30000) });
  await page.goto(process.env.USAGE_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);

  let observations = 0;
  const submitted: number[] = [];
  await page.route("**/api/v1/quota-cycles", async (route) => {
    observations++;
    const currentId = stale ? 1 : observations;
    const cycles = Array.from({ length: currentId }, (_, i) => ({
      id: i + 1,
      startAt: instant(i),
      endExclusive: instant(i + 1),
      mode: "default",
      cycleType: "monthly",
      observedAt: instant(i),
    }));
    await route.fulfill({
      json: {
        data: { currentId, status: "available", cycles },
        meta: { sampledAt: instant(observations - 1) },
        requestId: "cycles",
      },
    });
  });
  await page.route("**/api/v1/usage/queries**", async (route) => {
    const create = route.request().method() === "POST";
    if (create) {
      const body = route.request().postDataJSON() as { cycleId: number };
      submitted.push(body.cycleId);
    }
    const cycleId = submitted.at(-1) ?? 1;
    await route.fulfill({
      json: {
        data: {
          id: 42,
          cycleId,
          startAt: instant(cycleId - 1),
          endExclusive: instant(cycleId),
          actualEndExclusive: instant(cycleId),
          createdAt: instant(3),
          timeZone: "Asia/Shanghai",
          confirmationTime: null,
          total: 0,
          status: "complete",
          targets: [],
        },
        meta: { sampledAt: instant(create ? 3 : 4) },
        requestId: "scope",
      },
    });
  });
  await button(page, "用量查询").click();
  const period = page.getByLabel("统计时间");
  await expect(period.getByRole("option", { name: /当前周期/ })).toHaveCount(1);
  return { period, submitted, observations: () => observations };
}

test("A07 到期换用新周期，保留明确选择的历史周期，顶部使用最新目录采样", async ({
  page,
}) => {
  const { period, submitted } = await cyclePage(page);
  await expectSample(page, 0);
  await page.getByLabel("成员范围").selectOption("some");
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.clock.fastForward(30000);
  await expect(
    period.getByRole("option", { name: /当前周期.*08:01 至 .*08:02/ }),
  ).toHaveCount(1);
  await expectSample(page, 1);
  await button(page, "发起查询").click();
  await expectSample(page, 3);
  expect(submitted).toEqual([2]);

  await period.selectOption("1");
  await page.clock.fastForward(60000);
  await expect(
    period.getByRole("option", { name: /当前周期.*08:02 至 .*08:03/ }),
  ).toHaveCount(1);
  await expect(period).toHaveValue("1");
  await expectSample(page, 3);
  await button(page, "发起查询").click();
  await expect.poll(() => submitted).toEqual([2, 1]);
  await page.getByLabel("查询 ID").fill("42");
  await button(page, "重开查询").click();
  await expectSample(page, 4);
  await button(page, "个人设置").click();
  await expectSample(page, 4);
});

test("A07 提交时补读新周期，自定义时间跨期不变", async ({ page }) => {
  const { period, submitted } = await cyclePage(page);
  await page.clock.setSystemTime(new Date(epoch + 60000));
  await button(page, "发起查询").click();
  await expect.poll(() => submitted).toEqual([2]);
  await period.selectOption("minute");
  await page.getByLabel("开始时间").fill("2026-12-01T14:30");
  await page.clock.fastForward(60000);
  await expect(
    period.getByRole("option", { name: /当前周期.*08:02 至 .*08:03/ }),
  ).toHaveCount(1);
  await expect(page.getByLabel("开始时间")).toHaveValue("2026-12-01T14:30");
});

test("A07 定时器延迟且上游仍返回过期周期时禁止按当前周期提交", async ({
  page,
}) => {
  const { period, submitted, observations } = await cyclePage(page, true);
  // 直接跳过边界，不先触发定时器，验证提交路径也会重读。
  await page.clock.setSystemTime(new Date(epoch + 60000));
  await button(page, "发起查询").click();
  await expect(page.getByRole("status")).toContainText("当前周期边界异常");
  await expect(period.getByRole("option", { name: /当前周期/ })).toHaveCount(0);
  expect(submitted).toEqual([]);
  await page.clock.fastForward(60000);
  expect(observations()).toBe(2);
  await period.selectOption("1");
  await button(page, "发起查询").click();
  await expect.poll(() => submitted).toEqual([1]);
});

test("A08、A17 按 ID 轮询并显示失败原因，重新查询完成后停止轮询", async ({
  page,
}) => {
  await cyclePage(page);
  let id = 40;
  let polls = 0;
  await page.route("**/api/v1/usage/queries**", async (route) => {
    const create = route.request().method() === "POST";
    if (create) id++;
    else {
      expect(route.request().url()).toContain(`/usage/queries/${id}?page=1`);
      polls++;
    }
    const status = create
      ? "queued"
      : id === 42
        ? "complete"
        : polls === 1
          ? "running"
          : "failed";
    await route.fulfill({
      json: {
        data: {
          id,
          status,
          cycleId: 1,
          startAt: instant(0),
          endExclusive: instant(1),
          actualEndExclusive: instant(1),
          createdAt: instant(2),
          timeZone: "Asia/Shanghai",
          confirmationTime: "00:00",
          total: 1,
          targets: [
            { memberId: 1, userId: "demo", name: "样例成员", present: true },
          ],
          failureReason: status === "failed" ? "用量精度异常" : null,
          collectedStart: status === "complete" ? instant(2) : null,
          collectedEnd: status === "complete" ? instant(3) : null,
        },
        meta: { sampledAt: instant(polls) },
        requestId: "scope",
      },
    });
  });
  await button(page, "发起查询").click();
  await expect(page.getByText(/正在排队/)).toBeVisible();
  await page.clock.fastForward(2100);
  await expect(page.getByText(/正在采集用量/)).toBeVisible();
  await page.clock.fastForward(4100);
  await expect(page.getByRole("alert")).toContainText("用量精度异常");
  await expect(page.getByRole("alert")).toContainText("本次没有用量结果");
  await page.clock.fastForward(5000);
  expect(polls).toBe(2);
  await button(page, "重新查询").click();
  await expect(page.getByRole("heading", { name: /查询 #42/ })).toBeVisible();
  await page.clock.fastForward(2100);
  await expect(page.getByRole("status")).toContainText(
    /用量查询已完成.*08:02:00.*08:03:00/,
  );
  await expectSample(page, 3);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.clock.fastForward(5000);
  expect(polls).toBe(3);
});

const unavailable = (route: Route) =>
  route.fulfill({
    status: 503,
    json: {
      requestId: "unavailable",
      error: { code: "UNAVAILABLE", message: "服务暂时不可用" },
    },
  });

test("复审 CR-003 刷新任务翻页失败时按新 ID 重试并继续跟踪采集", async ({
  page,
}) => {
  await cyclePage(page);
  await button(page, "发起查询").click();
  const targets = Array.from({ length: 21 }, (_, i) => ({
    memberId: i + 1,
    name: `样例成员${i + 1}`,
    userId: `demo-${i + 1}`,
    present: true,
  }));
  const task = {
    id: 43,
    cycleId: 1,
    startAt: instant(0),
    endExclusive: instant(1),
    actualEndExclusive: instant(1),
    createdAt: instant(2),
    total: targets.length,
  };
  let rechecks = 0;
  await page.route("**/usage/queries/42?page=1", (route) => {
    rechecks++;
    return route.fallback();
  });
  await page.route("**/usage/queries/42/departments", (route) =>
    route.fulfill({ json: { requestId: "groups", data: [] } }),
  );
  await page.route("**/usage/queries/42/members?*", (route) =>
    route.fulfill({
      json: {
        requestId: "ranking",
        data: {
          summary: {
            totalUsed: "0",
            memberCount: 0,
            activeCount: 0,
            averageUsed: null,
          },
          members: [],
        },
      },
    }),
  );
  await page.route("**/usage/queries/42/refresh", (route) =>
    route.fulfill({
      json: {
        requestId: "queued",
        data: { ...task, status: "queued", targets: targets.slice(0, 20) },
      },
    }),
  );
  let reads = 0;
  await page.route("**/usage/queries/43?page=2", (route) => {
    if (++reads === 1) return unavailable(route);
    const status = reads === 2 ? "running" : "failed";
    return route.fulfill({
      json: {
        requestId: status,
        data: {
          ...task,
          status,
          failureReason: status === "failed" ? "用量精度异常" : null,
          targets: targets.slice(20),
        },
      },
    });
  });
  await button(page, "刷新").click();
  await expect(page.getByText(/正在排队/)).toBeVisible();
  await button(page, "下一页").click();
  await expect(page.getByRole("alert")).toContainText("服务暂时不可用");
  await expect(page.getByText(/刷新失败/)).toHaveCount(0);
  const retry = button(page, "重试读取查询 #43 第 2 页");
  await expect(retry).toBeVisible();
  await retry.click();
  await expect(page.getByText("样例成员21")).toBeVisible();
  await expect(page.getByText(/正在采集用量/)).toBeVisible();
  expect(rechecks).toBe(0);
  // 只有新任务确实采集失败后，才允许复核并展示上次成功的 ID。
  await page.clock.fastForward(5000);
  await expect(page.getByRole("alert")).toContainText("用量精度异常");
  await expect(page.getByRole("heading", { name: /查询 #43/ })).toBeVisible();
  await expect(
    page.getByRole("region", { name: "上次成功结果" }),
  ).toContainText("上次成功结果 · 查询 #42");
  expect(reads).toBe(3);
  expect(rechecks).toBe(1);
});

test("复审 CR-004 重查遇到 503 或断网保留失败任务，拒绝访问时清除", async ({
  page,
}) => {
  await cyclePage(page);
  await page.route("**/usage/queries", (route) =>
    route.fulfill({
      json: {
        requestId: "failed",
        data: {
          id: 41,
          status: "failed",
          failureReason: "无法核实零用量",
          startAt: instant(0),
          endExclusive: instant(1),
          actualEndExclusive: instant(1),
          createdAt: instant(2),
          total: 1,
          targets: [
            { memberId: 1, name: "样例成员", userId: "demo", present: true },
          ],
        },
      },
    }),
  );
  let posts = 0;
  await page.route("**/usage/queries/41/refresh", (route) => {
    expect(route.request().method()).toBe("POST");
    if (++posts === 1) return unavailable(route);
    if (posts === 2) return route.abort("failed");
    return route.fulfill({
      status: 404,
      json: {
        requestId: "missing",
        error: { code: "NOT_FOUND", message: "查询或所选范围不存在" },
      },
    });
  });
  await button(page, "发起查询").click();
  const retry = button(page, "重新查询");
  const header = page.getByRole("heading", { name: /查询 #41/ });
  for (const message of [/服务暂时不可用/, /请检查网络后重试/]) {
    await retry.click();
    await expect(page.getByText(message)).toBeVisible();
    await expect(header).toBeVisible();
    await expect(page.getByText(/无法核实零用量/)).toBeVisible();
    await expect(retry).toBeEnabled();
  }
  await retry.click();
  await expect(page.getByRole("alert")).toContainText("查询或所选范围不存在");
  await expect(header).toHaveCount(0);
  await expect(page.getByText(/样例成员|无法核实零用量/)).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  expect(posts).toBe(3);
});

test("P2 重开正在采集的查询，轮询时撤权清除名单并返回登录页", async ({
  page,
}) => {
  await cyclePage(page);
  let reads = 0;
  await page.route("**/api/v1/usage/queries/7?*", async (route) => {
    reads++;
    if (reads > 1) {
      await route.fulfill({
        status: 401,
        json: {
          error: { code: "UNAUTHORIZED", message: "会话已失效" },
          requestId: "expired",
        },
      });
      return;
    }
    await route.fulfill({
      json: {
        data: {
          id: 7,
          status: "running",
          total: 1,
          targets: [
            { memberId: 1, userId: "demo", name: "样例成员", present: true },
          ],
          startAt: instant(0),
          endExclusive: instant(1),
          actualEndExclusive: instant(1),
          createdAt: instant(2),
        },
        requestId: "pending",
      },
    });
  });
  await page.getByLabel("查询 ID").fill("7");
  await button(page, "重开查询").click();
  await expect(page.getByText("样例成员")).toBeVisible();
  await page.clock.fastForward(2100);
  await expect(button(page, "登录")).toBeVisible();
  await expect(page.getByText("样例成员")).toHaveCount(0);
  await page.clock.fastForward(5000);
  expect(reads).toBe(2);
});
