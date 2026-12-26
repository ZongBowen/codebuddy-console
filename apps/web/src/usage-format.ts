export function time(iso: string, seconds = false) {
  return new Date(iso).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    dateStyle: "short",
    timeStyle: seconds ? "medium" : "short",
    hour12: false,
  });
}

// 接口只传定点十进制文本。先按千分位四舍五入，避免大额读数经 Number 丢位。
export function credits(value: string | null) {
  if (value === null) return "—";
  const [whole, fraction = ""] = value.replace(/^-/, "").split(".");
  const mills = BigInt(whole + fraction.padEnd(3, "0").slice(0, 3));
  const cents = (mills + 5n) / 10n;
  const sign = value.startsWith("-") && cents > 0n ? "-" : "";
  return (
    sign +
    (cents / 100n).toLocaleString("zh-CN") +
    "." +
    (cents % 100n).toString().padStart(2, "0")
  );
}

// 宽度只用于配图，不参与排序、合计或显示值计算。
export function barWidth(value: string, peak: string) {
  const max = BigInt(peak.replace(".", ""));
  if (!max) return "0%";
  const used = BigInt(value.replace(".", ""));
  return `${Number((used * 10000n) / max) / 100}%`;
}
