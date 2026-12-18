import { request, type Member, type Schema } from "./accounts";

export type Department = Schema["DepartmentInfo"];
export type Group = "all" | "unassigned" | number;

export function roster(group: Group, page: number, q: string) {
  const params = new URLSearchParams({
    presentOnly: "true",
    page: String(page),
    q,
  });
  if (group === "unassigned") params.set("unassigned", "true");
  if (typeof group === "number") params.set("departmentId", String(group));
  return request<Member[]>("members?" + params.toString());
}

// 下拉选项和冲突复核要覆盖所有页，成员表仍按页请求。
async function allPages<T, M extends Schema["ListMeta"]>(path: string) {
  const data: T[] = [];
  for (let page = 1; ; page++) {
    const result = await request<T[], M>(
      path + "?pageSize=100&page=" + String(page),
    );
    if (!result.meta) throw new Error("列表缺少分页信息");
    data.push(...result.data);
    if (data.length >= result.meta.total || !result.data.length)
      return { data, meta: result.meta };
  }
}

export const departments = () =>
  allPages<Department, Schema["DepartmentMeta"]>("departments");
export const directory = () => allPages<Member, Schema["ListMeta"]>("members");
export const create = (body: Schema["DepartmentName"]) =>
  request<Schema["Identity"]>("departments", "POST", body);
export const update = (
  id: number,
  body: Schema["DepartmentName"] | Schema["Archive"],
) => request<Schema["Identity"]>(`departments/${id}`, "PATCH", body);
export const assign = (body: Schema["Transfer"]) =>
  request<Schema["Changes"]>("department-assignments", "POST", body);
