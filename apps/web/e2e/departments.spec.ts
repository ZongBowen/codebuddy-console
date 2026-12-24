import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { button, login, handoff, setPassword } from "./helpers";

const group = (page: Page, name: string) =>
  page.getByRole("complementary").getByRole("button").filter({ hasText: name });
const pick = (page: Page, name: string) =>
  page.getByRole("row").filter({ hasText: name }).getByRole("checkbox").check();

async function preview(page: Page, name: string) {
  await button(page, "分配 / 调处").click();
  await page.getByLabel("目标研发处").selectOption({ label: name });
  await page.getByLabel("调处原因").fill("项目分工");
}

test("A05–A06 双超管冲突复核、管理员只读、调处降权与重新授权", async ({
  page,
  browser,
}) => {
  test.setTimeout(60000);
  const supervisor = await browser.newPage();
  const password = randomUUID();
  const email = "organization@example.com";
  await page.goto(process.env.DEPARTMENT_URL! + "/login");
  await login(page, "owner@example.com", process.env.E2E_PASSWORD!);
  await page
    .getByRole("row")
    .filter({ hasText: "组织管理员" })
    .getByText("开通账户")
    .click();
  await page.getByLabel("登录邮箱").fill(email);
  await page.getByLabel("管理角色").selectOption("super_admin");
  await button(page, "确认开通").click();
  await setPassword(supervisor, await handoff(page, email), email, password);
  await login(supervisor, email, password);
  await button(supervisor, "研发处").click();
  for (const name of ["甲处", "乙处"]) {
    await button(supervisor, "创建研发处").click();
    await supervisor.getByLabel("研发处名称").fill(name);
    await button(supervisor, "保存").click();
    await expect(group(supervisor, name)).toBeVisible();
  }
  await group(supervisor, "甲处").click();
  await button(supervisor, "重命名").click();
  await supervisor.getByLabel("研发处名称").fill("平台处");
  await button(supervisor, "保存").click();
  await expect(group(supervisor, "平台处")).toBeVisible();
  await group(supervisor, "待分配").click();
  await pick(supervisor, "研发成员");
  await pick(supervisor, "组织管理员");
  await preview(supervisor, "乙处");
  const dialog = supervisor.getByRole("dialog");
  await expect(dialog).toContainText("将变更 2 人");

  await button(page, "研发处").click();
  await pick(page, "研发成员");
  await preview(page, "平台处");
  await button(page, "确认调处").click();
  await expect(page.getByRole("status")).toContainText("已更新 1 人");
  await group(page, "平台处").click();
  await button(page, "归档").click();
  await button(page, "确认归档").click();
  await expect(page.getByRole("alert")).toContainText("仍有在册成员");
  await button(page, "关闭").click();

  await button(supervisor, "确认调处").click();
  await expect(dialog).toContainText("整批未保存");
  await expect(dialog).toContainText("已选 2 人");
  await expect(
    dialog.getByRole("listitem").filter({ hasText: "研发成员" }),
  ).toContainText("有冲突");
  await expect(button(supervisor, "确认调处")).toBeDisabled();
  await button(supervisor, "刷新并复核").click();
  await expect(dialog).toContainText("研发成员 · 平台处");
  await expect(supervisor.getByLabel("调处原因")).toHaveValue("项目分工");
  await button(supervisor, "确认调处").click();
  await expect(supervisor.getByRole("status")).toContainText("已更新 2 人");
  await group(supervisor, "乙处").click();
  // 先按普通成员预览移出，另一名超管随后为此人开通管理员账户。
  await pick(supervisor, "研发成员");
  await preview(supervisor, "移出，转为待分配");
  await expect(dialog).not.toContainText("将撤销管理员权限");
  // 在乙处开通一名管理员。只能读取本处两人，不能维护组织。
  const reader = await browser.newPage();
  const address = "reader@example.com";
  const secret = randomUUID();
  await button(page, "成员目录").click();
  await page
    .getByRole("row")
    .filter({ hasText: "研发成员" })
    .getByText("开通账户")
    .click();
  await page.getByLabel("登录邮箱").fill(address);
  await button(page, "确认开通").click();
  await setPassword(reader, await handoff(page, address), address, secret);
  await login(reader, address, secret);
  await expect(reader.getByRole("banner")).toContainText("乙处");
  await expect(reader.getByText("共 2 人")).toBeVisible();
  await expect(reader.getByText("组织管理员")).toBeVisible();
  await expect(reader.getByText("示例主管")).toHaveCount(0);
  for (const name of [
    "同步成员",
    "研发处",
    "账户管理",
    "开通账户",
    "分配 / 调处",
  ]) {
    await expect(button(reader, name)).toHaveCount(0);
  }
  await button(reader, "用量查询").click();
  await expect(reader.getByRole("option", { name: /当前周期/ })).toHaveCount(1);
  await button(reader, "查询名单").click();
  await expect(
    reader.getByRole("heading", { name: /纳入 2 人/ }),
  ).toBeVisible();
  await expect(reader.getByRole("table")).toContainText("组织管理员");
  await expect(reader.getByText(/待分配|全企业|示例主管/)).toHaveCount(0);
  await button(reader, "成员目录").click();
  await reader.getByLabel("姓名或 UUID").fill("示例主管");
  await button(reader, "搜索").click();
  await expect(reader.getByText("共 0 人")).toBeVisible();

  await button(supervisor, "确认调处").click();
  await expect(dialog).toContainText("管理员身份已变化，整批未保存");
  await expect(button(supervisor, "确认调处")).toBeDisabled();
  await button(supervisor, "刷新并复核").click();
  await expect(
    dialog.getByRole("listitem").filter({ hasText: "研发成员" }),
  ).toContainText("将撤销管理员权限");
  await expect(supervisor.getByLabel("调处原因")).toHaveValue("项目分工");
  await button(supervisor, "确认调处").click();
  await expect(supervisor.getByRole("status")).toContainText("已更新 1 人");
  await reader.getByLabel("姓名或 UUID").fill("");
  await button(reader, "搜索").click();
  await expect(button(reader, "登录")).toBeVisible();
  await expect(reader.getByText("组织管理员")).toHaveCount(0);

  await group(supervisor, "平台处").click();
  await button(supervisor, "归档").click();
  await button(supervisor, "确认归档").click();
  await expect(group(supervisor, "平台处")).toHaveCount(0);
  await button(supervisor, "成员目录").click();
  await expect(
    supervisor.getByRole("row").filter({ hasText: "组织管理员" }),
  ).toContainText("乙处");
  await expect(
    supervisor.getByRole("row").filter({ hasText: "研发成员" }),
  ).toContainText("待分配");
  await page.reload();
  await button(page, "账户管理").click();
  const account = page.getByRole("row").filter({ hasText: address });
  await expect(account).toContainText("普通成员（已撤权）");
  await account.getByText("管理", { exact: true }).click();
  await expect(button(page, "复核并恢复")).toHaveCount(0);
  const grant = page.getByRole("dialog");
  await expect(grant).toContainText("当前归属：待分配");

  // 仅成员版本发生变化，原授权弹窗必须失效。
  await button(supervisor, "研发处").click();
  await pick(supervisor, "研发成员");
  await preview(supervisor, "乙处");
  await expect(dialog).not.toContainText("将撤销管理员权限");
  await button(supervisor, "确认调处").click();
  await expect(supervisor.getByRole("status")).toContainText("已更新 1 人");
  const refresh = page.waitForResponse("**/api/v1/accounts?**");
  await button(page, "重新授予管理员").click();
  await expect(grant).toContainText("账户或成员归属已变化");
  await expect(button(page, "重新授予管理员")).toBeDisabled();
  await refresh;
  await button(page, "关闭").click();
  await account.getByText("管理", { exact: true }).click();
  await expect(grant).toContainText("当前归属：乙处");
  await button(page, "重新授予管理员").click();
  await expect(account).toContainText("待激活");
  const replacement = randomUUID();
  await setPassword(reader, await handoff(page, address), address, replacement);
  await login(reader, address, replacement);
  await expect(reader.getByRole("banner")).toContainText("乙处");
  await expect(reader.getByText("共 2 人")).toBeVisible();
  await reader.close();
  await supervisor.close();
});
