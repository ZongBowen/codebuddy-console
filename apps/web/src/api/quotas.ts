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
