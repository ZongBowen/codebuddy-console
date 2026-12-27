import { request, type Schema } from "./accounts";

export type Preview = Schema["QuotaPreviewInfo"];
export type Receipt = Schema["QuotaReceipt"];

export const preview = (
  body: Schema["LimitedPreview"] | Schema["UnlimitedPreview"],
) => request<Preview>("quota-previews", "POST", body);

export const confirm = (body: Schema["ConfirmQuota"], key: string) =>
  request<Receipt>("quota-operations", "POST", body, {
    headers: { "Idempotency-Key": key },
    status: 202,
  });

export type Job = Schema["QuotaJob"];
export type Detail = Schema["QuotaDetail"];

export const currentQuota = (id: number) =>
  request<Schema["CurrentQuota"]>(`members/${id}`);
export const jobs = (filters: URLSearchParams, memberId?: number) =>
  request<Job[]>(
    (memberId ? `members/${memberId}/quota-history` : "jobs") +
      "?" +
      filters.toString(),
  );
export const detail = (id: number) => request<Detail>(`quota-operations/${id}`);
export const review = (id: number, resolution?: Schema["Resolution"]) =>
  request<Detail>(
    `quota-operations/${id}/${resolution ? "resolve" : "reconcile"}`,
    "POST",
    resolution,
  );
