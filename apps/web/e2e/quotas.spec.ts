import { expect, test } from "@playwright/test";
import { button, login } from "./helpers";

test("A11–A12 逐人预览、同值跳过、丢失确认响应后原键重试及按处选人冲突", async ({
  page,
}) => {
  test.setTimeout(60000);
  await page.goto(process.env.QUOTA_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "额度调整").click();
  const generate = button(page, "生成预览");
  await expect(generate).toBeDisabled();
  await page.getByLabel("搜索成员").fill("甲处主管");
  await page.getByRole("checkbox").press("Space");
  await page.getByLabel("每人目标限额").fill("10");
  await page.getByLabel("调整原因").fill("示例项目");
  await generate.click();
  const table = page.getByRole("table", { name: "逐人调额预览" });
  await expect(table).toContainText("同值跳过");
  await expect(button(page, "确认调额（0 人）")).toBeDisabled();
  await button(page, "返回编辑").click();
  await page.getByLabel("每人目标限额").fill("500");
  await page.getByLabel("搜索成员").fill("乙处同事");
  await page.getByRole("checkbox").check();
  await generate.click();
  await expect(
    page.getByRole("heading", { name: "调额预览 #2" }),
  ).toBeVisible();
  await expect(table.locator("tbody tr")).toHaveCount(2);
  await expect(table).toContainText("12.50");
  await expect(table).toContainText("+490");

  const keys: string[] = [];
  const bodies: unknown[] = [];
  await page.route("**/quota-operations", async (route) => {
    const key = route.request().headers()["idempotency-key"];
    if (!key) throw new Error("确认请求缺少幂等键");
    keys.push(key);
    bodies.push(route.request().postDataJSON());
    const upstream = await route.fetch();
    expect(upstream.status()).toBe(202);
    if (keys.length === 1) await route.abort("failed");
    else await route.fulfill({ response: upstream });
  });
  await expect(page.getByRole("status")).toContainText("向上游提交调额请求");
  await button(page, "确认调额（2 人）").click();
  await expect(page.getByRole("alert")).toContainText("请检查网络后重试");
  // CR-008 重放成功后，首次详情查询失败也须保留已经取得的回执。
  await page.route(
    "**/quota-operations/1",
    (route) =>
      route.fulfill({
        status: 503,
        json: {
          requestId: "detail-down",
          error: {
            code: "UNAVAILABLE",
            message: "暂时无法读取任务",
            retryable: true,
          },
        },
      }),
    { times: 1 },
  );
  await button(page, "重试确认").click();
  const receipt = page.getByRole("region", { name: "确认回执" });
  await expect(receipt).toContainText("调额任务 #1 已受理");
  await expect(receipt).toContainText(/确认入队 .+排队截止 .+/);
  await expect(receipt).toContainText("任务结果查询失败");
  await button(page, "刷新任务").click();
  await expect(page.getByRole("status")).toContainText("调额任务 #1");
  await expect(page.getByText("影响人数不符")).toBeVisible();
  await expect(page.getByRole("table", { name: "逐人调额结果" })).toContainText(
    "目标已核实",
  );
  expect(keys).toEqual([keys[0], keys[0]]);
  expect(bodies).toEqual([
    { previewId: 2, execute: true },
    { previewId: 2, execute: true },
  ]);
  await page.unroute("**/quota-operations");

  await button(page, "研发处").click();
  await button(page, "创建研发处").click();
  await page.getByLabel("研发处名称").fill("甲处");
  await button(page, "保存").click();
  await page
    .getByRole("row")
    .filter({ hasText: "甲处主管" })
    .getByRole("checkbox")
    .check();
  await button(page, "分配 / 调处").click();
  await page.getByLabel("目标研发处").selectOption({ label: "甲处" });
  await page.getByLabel("调处原因").fill("示例分工");
  await button(page, "确认调处").click();
  await expect(page.getByRole("status")).toContainText("已更新 1 人");
  await button(page, "额度调整").click();
  await button(page, "按研发处").click();
  await page.getByLabel("目标研发处").selectOption({ label: "甲处（1 人）" });
  await page.getByLabel("限额类型").selectOption("unlimited");
  await page.getByLabel("调整原因").fill("阶段调整");
  await generate.click();
  await expect(table).toContainText("不限量");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await button(page, "确认调额（1 人）").click();
  await expect(page.getByRole("alert")).toContainText("本次未入队");
  await expect(table).toContainText("已占用");

  await button(page, "任务与审计").click();
  await page.getByLabel("请求 ID").fill("mock-write");
  await button(page, "查询").click();
  await button(page, "任务 #1").click();
  await expect(page.getByRole("status")).toContainText("待复核", {
    timeout: 15000,
  });
  await expect(page.getByText(/仍为原值/).first()).toBeVisible();
  await button(page, "重新核实").click();
  await expect(page.getByText(/已回查 4 次/)).toBeVisible();
  await button(page, "人工结束").click();
  await page.getByLabel("核实证据").fill("第三方记录");
  await page.getByLabel("遗留风险").fill("可能延迟");
  await page.getByLabel("结束原因").fill("停止等待");
  await page.getByRole("checkbox").check();
  await button(page, "确认结束并释放占用").click();
  await expect(page.getByRole("status")).toContainText("部分目标已核实");
  await page.locator("summary").click();
  await expect(page.getByText(/核实证据 · 第三方记录/)).toBeVisible();
  await button(page, "成员目录").click();
  const search = page.getByLabel("姓名或 UUID");
  await search.fill("乙处");
  await button(page, "搜索").click();
  await expect(page.getByText("共 1 人", { exact: true })).toBeVisible();
  await button(page, "乙处同事").click();
  await expect(page.getByText("当前限额 · 500 Credits")).toBeVisible();
  await expect(page.getByText("成员调额历史")).toBeVisible();
  await button(page, "任务 #1").click();
  await expect(page.getByRole("status")).toContainText("部分目标已核实");
  // CR-009 返回后表单与实际筛选一致。
  await button(page, "返回成员目录").click();
  await expect(search).toHaveValue("乙处");
  await expect(page.getByText("共 1 人", { exact: true })).toBeVisible();
  await expect(button(page, "甲处主管")).toHaveCount(0);
});

for (const delayed of [false, true]) {
  test(`CR-005 ${delayed ? "定时器延迟时提交" : "表单到期"}复核周期，等待时禁用预览`, async ({
    page,
  }) => {
    const start = Date.parse("2026-12-01T00:00:00Z");
    const minute = (i: number) => new Date(start + i * 60000).toISOString();
    await page.clock.install({ time: new Date(start + 30000) });
    await page.goto(process.env.QUOTA_URL! + "/login");
    await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
    let observations = 0,
      previews = 0;
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/v1/quota-cycles", async (route) => {
      const attempt = ++observations;
      if (attempt === 2) await pending;
      const id = attempt === 1 || delayed ? 1 : 2;
      await route.fulfill({
        json: {
          data: {
            status: "available",
            currentId: id,
            cycles: [
              {
                id,
                startAt: minute(id - 1),
                endExclusive: minute(id),
                mode: "default",
                cycleType: "monthly",
                observedAt: minute(id - 1),
              },
            ],
          },
          meta: { sampledAt: minute(attempt - 1) },
          requestId: "cycles",
        },
      });
    });
    await page.route("**/api/v1/quota-previews", async (route) => {
      previews++;
      await route.abort();
    });
    await button(page, "额度调整").click();
    await page.getByRole("checkbox").first().check();
    await page.getByLabel("每人目标限额").fill("100");
    await page.getByLabel("调整原因").fill("示例项目");
    const generate = button(page, "生成预览");
    await expect(generate).toBeEnabled();
    const stale = page.getByText(/当前周期 .*08:00 至 .*08:01/);
    await expect(stale).toBeVisible();
    try {
      if (delayed) {
        await page.clock.setSystemTime(new Date(minute(1)));
        await generate.click();
      } else {
        await page.clock.fastForward(30000);
      }
      await expect.poll(() => observations).toBe(2);
      await expect(generate).toBeDisabled();
      await expect(stale).toHaveCount(0);
    } finally {
      release();
    }
    if (delayed) {
      await expect(page.getByText(/当前无可用周期/)).toBeVisible();
      await expect(generate).toBeDisabled();
    } else {
      await expect(page.getByText(/当前周期 .*08:01 至 .*08:02/)).toBeVisible();
      await expect(generate).toBeEnabled();
    }
    expect(previews).toBe(0);
  });
}

test("CR-001、CR-006 周期或研发处名单变更后必须重新预览", async ({ page }) => {
  await page.goto(process.env.QUOTA_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await button(page, "额度调整").click();
  await page.getByRole("checkbox").last().check();
  await page.getByLabel("每人目标限额").fill("500");
  await page.getByLabel("调整原因").fill("临时调整");
  for (const code of ["CYCLE_CHANGED", "MEMBER_CHANGED"]) {
    await page.route(
      "**/api/v1/quota-operations",
      (route) =>
        route.fulfill({
          status: 409,
          json: {
            error: { code, message: "请重新预览", retryable: false },
            requestId: "conflict",
          },
        }),
      { times: 1 },
    );
    await button(page, "生成预览").click();
    const confirm = button(page, "确认调额（1 人）");
    await confirm.click();
    await expect(page.getByRole("status")).toContainText("预览已失效");
    await expect(confirm).toBeDisabled();
    await button(page, "返回编辑").click();
  }
});

test("CR-001 只读预览不能确认写入", async ({ page }) => {
  await page.goto(process.env.QUOTA_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await page.route("**/quota-previews", async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as { data: Record<string, unknown> };
    await route.fulfill({
      response,
      json: {
        ...body,
        data: { ...body.data, canConfirm: false, writeEnabled: false },
      },
    });
  });
  await button(page, "额度调整").click();
  await page.getByRole("checkbox").last().check();
  await page.getByLabel("每人目标限额").fill("123");
  await page.getByLabel("调整原因").fill("只读检查");
  await button(page, "生成预览").click();
  await expect(page.getByRole("status")).toContainText("当前预览仅供查看");
  await expect(button(page, "确认调额（1 人）")).toBeDisabled();
});
