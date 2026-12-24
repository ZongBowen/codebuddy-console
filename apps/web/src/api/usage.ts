import { request, type Schema } from "./accounts";

export type Scope = Schema["QueryScope"];
type Meta = Schema["UsageMeta"];
export function currentCycle(options?: Schema["CycleOptions"]) {
  return options?.cycles.find((cycle) => cycle.id === options.currentId);
}

export async function cycles() {
  const reply = await request<Schema["CycleOptions"], Meta>("quota-cycles");
  const current = currentCycle(reply.data);
  // 上游在切换时仍可能返回上一期。保留历史选项，避免把它继续作为当前周期。
  if (current && Date.parse(current.endExclusive) <= Date.now()) {
    reply.data.currentId = null;
    reply.data.status = "invalid";
  }
  return reply;
}
export const create = (body: Schema["CycleQuery"] | Schema["CustomQuery"]) =>
  request<Scope, Meta>("usage/queries", "POST", body);
export const reopen = (id: number, page: number) =>
  request<Scope, Meta>(`usage/queries/${id}?page=${page}`);

// 日期控件提供包含末日的公历日期。按日期加一，再附北京时间偏移，不经过浏览器本地时区。
export function days(start: string, last: string) {
  const next = new Date(last + "T00:00:00Z");
  next.setUTCDate(next.getUTCDate() + 1);
  return {
    startAt: start + "T00:00:00+08:00",
    endExclusive: next.toISOString().slice(0, 10) + "T00:00:00+08:00",
  };
}
