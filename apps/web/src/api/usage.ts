import { ApiError, request, type Schema } from "./accounts";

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

// 已有报表及其子资源用 404 隐藏越权。创建或刷新时的 404 也可能来自新筛选。
export function reportDenied(error: unknown): error is ApiError {
  return (
    error instanceof ApiError &&
    ["UNAUTHORIZED", "FORBIDDEN", "NOT_FOUND"].includes(error.code)
  );
}

// 日期控件提供包含末日的公历日期。按日期加一，再附北京时间偏移，不经过浏览器本地时区。
export function days(start: string, last: string) {
  const next = new Date(last + "T00:00:00Z");
  next.setUTCDate(next.getUTCDate() + 1);
  return {
    startAt: start + "T00:00:00+08:00",
    endExclusive: next.toISOString().slice(0, 10) + "T00:00:00+08:00",
  };
}

export const refresh = (id: number) =>
  request<Scope, Meta>(`usage/queries/${id}/refresh`, "POST");

export const comparison = (id: number) =>
  request<Schema["DepartmentUsage"][], Meta>(`usage/queries/${id}/departments`);

export const ranking = (id: number, page: number, group?: number | null) => {
  const params = new URLSearchParams({ page: String(page) });
  if (group === null) params.set("unassigned", "true");
  else if (group !== undefined) params.set("departmentId", String(group));
  return request<Schema["UsageRanking"], Meta>(
    `usage/queries/${id}/members?${params.toString()}`,
  );
};

export const detail = (id: number, member: number) =>
  request<Schema["MemberDetail"], Meta>(
    `usage/queries/${id}/members/${member}`,
  );
