import { expect, type Locator, type Page } from "@playwright/test";
export const button = (p: Page, name: string) =>
  p.getByRole("button", { name, exact: true });
export const url = () => process.env.CONSOLE_URL! + "/login";

export async function fillPassword(input: Locator, password: string) {
  // 由浏览器输入，避免 fill 失败时把参数写入 Playwright 的调用记录。
  await expect(input).toBeEditable();
  await input.evaluate((element: HTMLInputElement, value) => {
    element.focus();
    element.setRangeText(value, 0, element.value.length, "end");
    element.dispatchEvent(new Event("input", { bubbles: true }));
  }, password);
}

export async function openLink(page: Page, link: string) {
  // 导航和后续定位器的失败记录均可能包含目标地址。只在页面启动前注入片段。
  if (!URL.canParse(link)) throw new Error("一次性链接格式错误");
  const { origin, pathname, hash } = new URL(link);
  const target = origin + pathname;
  if (
    ![
      url(),
      process.env.DEPARTMENT_URL! + "/login",
      process.env.DASHBOARD_URL! + "/login",
    ].includes(target) ||
    !hash
  )
    throw new Error("一次性链接目标错误");
  const script = await page.addInitScript(
    ({ target, hash }) => {
      if (window === top && location.href === target)
        history.replaceState(null, "", hash);
    },
    { target, hash },
  );
  try {
    await page.goto(target);
    await page.waitForFunction(() => !location.hash, undefined, {
      timeout: 5000,
    });
  } catch {
    throw new Error("无法打开一次性链接或清除地址片段");
  } finally {
    await script.dispose();
  }
}

export async function login(
  page: Page,
  email: string,
  password: string,
  heading = "成员目录",
) {
  await page.getByLabel("登录邮箱").fill(email);
  await fillPassword(page.getByLabel("密码", { exact: true }), password);
  await button(page, "登录").click();
  await expect(page.getByRole("heading", { name: heading })).toBeVisible();
}

export async function handoff(page: Page, email: string, reset = false) {
  const row = page.getByRole("row").filter({ hasText: email });
  await row.getByText(reset ? "交付重置链接" : "交付激活链接").click();
  await button(page, "生成一次性链接").click();
  const link = await page
    .getByLabel("一次性链接", { exact: true })
    .inputValue();
  await button(page, "关闭").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  return link;
}

export async function setPassword(
  page: Page,
  link: string,
  email: string,
  password: string,
) {
  await openLink(page, link);
  const input = page.getByLabel("登录邮箱");
  await expect(input).toHaveValue(email);
  await expect(input).not.toBeEditable();
  expect(new URL(page.url()).hash.length).toBe(0);
  await fillPassword(page.getByLabel("新密码"), password);
  await button(page, "设置密码").click();
  await expect(page.getByRole("heading", { name: "登录控制台" })).toBeVisible();
}
