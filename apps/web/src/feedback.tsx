import { useState } from "react";
import { CircleAlert } from "lucide-react";
import * as api from "./api/accounts";

export function Feedback({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="warning">
      <CircleAlert size={17} />
      <span>
        {error instanceof api.ApiError
          ? error.message
          : "请求未完成，请检查网络后重试。"}
        {error instanceof api.ApiError && (
          <small>请求 ID {error.requestId}</small>
        )}
      </span>
    </p>
  );
}

export function useAction() {
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  function run(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    void fn()
      .catch((e: unknown) => setError(e))
      .finally(() => setBusy(false));
  }
  return { busy, run, error };
}

export function value(data: FormData, name: string) {
  const v = data.get(name);
  return typeof v === "string" ? v : "";
}
