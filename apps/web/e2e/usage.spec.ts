import { expect, test, type Page } from "@playwright/test";
import { button, login } from "./helpers";

test("A06、A07、A09 周期、自定义时间与调处后重开名单", async ({ page }) => {
  await page.goto(process.env.USAGE_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "用量查询").click();
  const period = page.getByLabel("统计时间");
  await expect(period.getByRole("option", { name: /当前周期/ })).toHaveCount(1);
  await button(page, "查询名单").click();
  await expect(
    page.getByRole("heading", { name: "查询 #1 · 纳入 5 人" }),
  ).toBeVisible();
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
  await button(page, "查询名单").click();
  await expect(page.getByText("无符合条件的成员")).toBeVisible();
  await expect(page.getByText(/实际区间 .*14:30 至 .*15:00/)).toBeVisible();
  await members.selectOption("3");
  await period.selectOption("day");
  await page.getByLabel("开始日期").fill("2026-12-01");
  await page.getByLabel("结束日期").fill("2026-12-05");
  await button(page, "查询名单").click();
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
  await button(page, "查询名单").click();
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
  await button(page, "查询名单").click();
  await expectSample(page, 3);
  expect(submitted).toEqual([2]);

  await period.selectOption("1");
  await page.clock.fastForward(60000);
  await expect(
    period.getByRole("option", { name: /当前周期.*08:02 至 .*08:03/ }),
  ).toHaveCount(1);
  await expect(period).toHaveValue("1");
  await expectSample(page, 3);
  await button(page, "查询名单").click();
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
  await button(page, "查询名单").click();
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
  await button(page, "查询名单").click();
  await expect(page.getByRole("status")).toContainText("当前周期边界异常");
  await expect(period.getByRole("option", { name: /当前周期/ })).toHaveCount(0);
  expect(submitted).toEqual([]);
  await page.clock.fastForward(60000);
  expect(observations()).toBe(2);
  await period.selectOption("1");
  await button(page, "查询名单").click();
  await expect.poll(() => submitted).toEqual([1]);
});
