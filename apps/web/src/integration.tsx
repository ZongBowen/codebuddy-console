import { useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Cable, RefreshCw } from "lucide-react";
import { ApiError, request, type Schema } from "./api/accounts";
import { Feedback } from "./feedback";

function localTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

export function Integration({ onSample }: { onSample: (at: string) => void }) {
  const observed = useRef({ version: "", generation: 0 });
  const activeProbe = useRef<AbortController | null>(null);
  useEffect(() => () => activeProbe.current?.abort(), []);
  const status = useQuery({
    queryKey: ["integration"],
    queryFn: async ({ signal }) => {
      const { data } = await request<Schema["IntegrationStatus"]>(
        "integration",
        "GET",
        undefined,
        { signal },
      );
      if (data.integrationVersion !== observed.current.version) {
        observed.current = {
          version: data.integrationVersion,
          generation: observed.current.generation + 1,
        };
      }
      return { ...data, generation: observed.current.generation };
    },
  });
  const info = status.data;
  const check = useMutation({
    onMutate: () => info,
    mutationFn: (signal: AbortSignal) =>
      request<Schema["ConnectionCheck"]>(
        "integration/test",
        "POST",
        undefined,
        { signal },
      ),
    retry: false,
    // 页面已卸载时，不得借用新会话再刷新旧状态。
    onSettled: (_data, _error, signal) =>
      signal.aborted ? undefined : status.refetch(),
  });
  function probe() {
    const controller = new AbortController();
    activeProbe.current = controller;
    check.mutate(controller.signal);
  }
  // 若部署在按下按钮前已轮换，探测可能先于状态读取到新版本。
  // 允许 A 页面收到实际探测 B 的结果并刷新到 B。经历 A → B → A 后原结果永久失效。
  const testedVersion = check.isSuccess
    ? check.data.data.integrationVersion
    : check.error instanceof ApiError &&
        check.error.code === "CONNECTION_FAILED"
      ? check.error.integrationVersion
      : check.context?.integrationVersion;
  const stale =
    (check.isSuccess || check.isError) &&
    (!info ||
      !check.context ||
      testedVersion !== info.integrationVersion ||
      info.generation > check.context.generation + 1);
  const resetCheck = check.reset;
  useEffect(() => {
    if (stale) resetCheck();
  }, [stale, resetCheck]);
  useEffect(() => {
    if (info) onSample(info.lastSyncAt);
  }, [info, onSample]);
  if (status.error)
    return (
      <>
        <Feedback error={status.error} />
        <button className="mt-3" onClick={() => void status.refetch()}>
          <RefreshCw />
          重新读取
        </button>
      </>
    );
  if (!info) return <p role="status">正在读取接入状态…</p>;

  return (
    <section className="panel max-w-2xl">
      <div className="toolbar">
        <h2>CodeBuddy 企业接入</h2>
        <span className={info.quotaWriteEnabled ? "badge active" : "badge"}>
          {info.quotaWriteEnabled ? "已开放调额写入" : "仅限读取"}
        </span>
      </div>
      <dl className="my-5 grid grid-cols-[auto_1fr] gap-x-6 gap-y-3 break-all">
        <dt className="text-slate-500">接入版本</dt>
        <dd>{info.integrationVersion}</dd>
        <dt className="text-slate-500">读取配置</dt>
        <dd>{info.readProfile}</dd>
        <dt className="text-slate-500">最近全量同步</dt>
        <dd>{localTime(info.lastSyncAt)}</dd>
      </dl>
      <div className="border-t border-slate-200 pt-5">
        <button className="primary" disabled={check.isPending} onClick={probe}>
          <Cable />
          {check.isPending ? "正在测试…" : "测试连接"}
        </button>
        <p>
          连接测试只读取成员首页，不会调整额度。成员资格过期时，系统会先同步全员。
        </p>
        {!stale && <Feedback error={check.error} />}
        {!stale && check.data && (
          <p className="info" role="status">
            成员接口连接成功 · {localTime(check.data.data.checkedAt)}
            <small>请求 ID {check.data.requestId}</small>
          </p>
        )}
      </div>
    </section>
  );
}
