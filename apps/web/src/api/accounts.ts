import type { components } from "./schema";

export type Schema = components["schemas"];
export type Profile = Schema["Profile"];
export type Account = Schema["AccountInfo"];
export type Member = Schema["MemberInfo"];
export type Purpose = Schema["Preview"]["purpose"];
type Reply<T, M> = {
  data: T;
  meta?: M;
  requestId: string;
};

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public requestId: string,
    public memberIds: number[] = [],
    public integrationVersion?: string,
  ) {
    super(message);
  }
}

let csrf = "";
export async function request<
  T,
  M = T extends unknown[] ? Schema["ListMeta"] : Record<string, number>,
>(
  path: string,
  method = "GET",
  body?: object,
  options?: {
    headers?: Record<string, string>;
    status?: number;
    signal?: AbortSignal;
  },
): Promise<Reply<T, M>> {
  const timeout = AbortSignal.timeout(90000);
  const signal = options?.signal
    ? AbortSignal.any([options.signal, timeout])
    : timeout;
  const response = await fetch("/api/v1/" + path, {
    method,
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal,
    headers:
      method === "GET"
        ? {}
        : {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrf,
            ...options?.headers,
          },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (
    response.headers.get("content-type")?.split(";")[0] !== "application/json"
  )
    throw new Error("服务响应异常，请稍后重试。");
  const result = (await response.json()) as
    Reply<T, M> | Schema["Failure"] | Schema["ConnectionFailure"];
  // 响应体可能在取消时已经到达，旧页面的请求不得广播身份变化。
  signal.throwIfAborted();
  if ("error" in result) {
    if (
      result.error.code === "UNAUTHORIZED" &&
      path !== "me" &&
      path !== "auth/link"
    ) {
      window.dispatchEvent(new Event("session-invalid"));
    }
    if (result.error.code === "CSRF")
      window.dispatchEvent(new Event("session-changed"));
    throw new ApiError(
      result.error.code,
      result.error.message,
      result.requestId ?? "",
      result.error.memberIds ?? [],
      "integrationVersion" in result ? result.integrationVersion : undefined,
    );
  }
  if (
    response.status !== (options?.status ?? 200) ||
    !result.requestId ||
    !("data" in result)
  )
    throw new Error("服务响应异常，请稍后重试。");
  return result;
}

export async function prepare() {
  csrf = (await request<Schema["SessionInfo"]>("auth/csrf")).data.csrfToken;
}
export async function login(body: Schema["Login"]) {
  csrf = (await request<Schema["SessionInfo"]>("auth/login", "POST", body)).data
    .csrfToken;
}
export const me = () => request<Profile>("me");
export const logout = () => request<Schema["Notice"]>("auth/logout", "POST");
export const forgot = (body: Schema["Email"]) =>
  request<Schema["Notice"]>("auth/password-reset-requests", "POST", body);
export const changePassword = (body: Schema["ChangePassword"]) =>
  request<Schema["Notice"]>("me/change-password", "POST", body);
export const preview = (body: Schema["Preview"]) =>
  request<Schema["Email"]>("auth/link", "POST", body);
export const consume = (purpose: Purpose, body: Schema["SetPassword"]) =>
  request<Schema["Notice"]>(
    purpose === "activation" ? "auth/activate" : "auth/reset-password",
    "POST",
    body,
  );
export const sync = () => request<Schema["Identity"]>("members/sync", "POST");
export const members = (page: number, q: string) =>
  request<Member[]>(
    "members?" + new URLSearchParams({ page: String(page), q }).toString(),
  );
export const accounts = (page: number, email: string) =>
  request<Account[]>(
    "accounts?" + new URLSearchParams({ page: String(page), email }).toString(),
  );
export const open = (body: Schema["NewAccount"]) =>
  request<Schema["Identity"]>("accounts", "POST", body);
export const update = (
  id: number,
  body:
    | Schema["ChangeRole"]
    | Schema["ChangeState"]
    | Schema["Email"]
    | Schema["GrantAdmin"],
) => request<Schema["Notice"]>(`accounts/${id}`, "PATCH", body);
export const deliver = (account: Account, purpose: Purpose) => {
  const check: Schema["DeliveryCheck"] = {
    email: account.email,
    version: account.version,
  };
  return request<Schema["Delivery"]>(
    `accounts/${account.id}/${purpose}`,
    "POST",
    check,
  );
};
