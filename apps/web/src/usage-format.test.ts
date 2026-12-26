import { expect, test } from "vitest";
import { barWidth, credits } from "./usage-format";

test("Credits 按原值四舍五入，保留大数精度，区分零值与空分母", () => {
  expect(credits("12.50000000")).toBe("12.50");
  expect(credits("12345678901234567890.99500000")).toBe(
    "12,345,678,901,234,567,891.00",
  );
  expect(credits("-0.00500000")).toBe("-0.01");
  expect(credits("-0.00499999")).toBe("0.00");
  expect(credits("0.00")).toBe("0.00");
  expect(credits(null)).toBe("—");
});

test("研发处条形图对齐最大用量，保留全零分组", () => {
  expect(barWidth("0.00000000", "0.00000000")).toBe("0%");
  expect(barWidth("7.25000000", "12.50000000")).toBe("58%");
});
