import { Console } from "./console";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  CircleAlert,
  CircleCheck,
  CodeXml,
  LoaderCircle,
  RefreshCw,
} from "lucide-react";
import { checkHealth, healthPath } from "./api/health";
import "./style.css";

const states = {
  pending: {
    label: "正在检查本地服务",
    icon: LoaderCircle,
    style: "bg-blue-50 text-brand motion-safe:animate-spin",
  },
  ok: {
    label: "本地服务响应正常",
    icon: CircleCheck,
    style: "bg-emerald-50 text-emerald-700",
  },
  failed: {
    label: "检查失败，请重试",
    icon: CircleAlert,
    style: "bg-red-50 text-red-700",
  },
};

function App() {
  const [status, setStatus] = useState<keyof typeof states>("pending");
  const [last, setLast] = useState<{ requestId: string; time: string }>();
  const { label, icon: Icon, style } = states[status];
  const pending = status === "pending";

  async function refresh() {
    setStatus("pending");
    try {
      const { data, requestId } = await checkHealth();
      setLast({
        requestId,
        time: new Date().toLocaleString("zh-CN", { hour12: false }),
      });
      setStatus(data.status);
    } catch {
      setStatus("failed");
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  return (
    <>
      <header className="flex h-16 items-center gap-3 border-b border-slate-200 bg-white px-5 sm:px-10">
        <CodeXml
          aria-hidden
          className="size-8 rounded-lg bg-brand p-1 text-white"
        />
        <span className="text-lg font-semibold tracking-tight">CodeBuddy</span>
        <span className="border-l border-slate-200 pl-3 text-sm text-slate-600">
          内部控制台
        </span>
      </header>
      <main className="mx-auto max-w-2xl px-5 pt-16 sm:pt-24">
        <div className="mb-6 flex items-center justify-between">
          <h1 className="text-2xl font-semibold">服务状态</h1>
          <button
            type="button"
            aria-disabled={pending}
            onClick={pending ? undefined : () => void refresh()}
            className="flex cursor-pointer items-center gap-2 rounded-lg bg-brand px-4 py-2.5 text-sm text-white hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand aria-disabled:cursor-wait aria-disabled:opacity-60"
          >
            <RefreshCw size={16} aria-hidden />
            重新检查
          </button>
        </div>
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
          <div role="status" className="flex items-center gap-4">
            <Icon
              aria-hidden
              className={`size-12 shrink-0 rounded-full p-2.5 ${style}`}
            />
            <div>
              <h2 className="text-lg font-semibold">{label}</h2>
              <p className="mt-1 text-sm leading-6 text-slate-600">
                仅检查控制台接口，不访问企业服务。
              </p>
            </div>
          </div>
          <dl className="mt-6 grid gap-4 border-t border-slate-100 pt-6 text-sm sm:grid-cols-[7rem_1fr] sm:gap-y-5">
            <dt className="text-slate-500">检查接口</dt>
            <dd className="font-mono">
              <span className="mr-2 rounded bg-blue-50 px-1.5 py-0.5 text-xs font-semibold text-brand">
                GET
              </span>
              {healthPath}
            </dd>
            <dt className="text-slate-500">最近成功时间</dt>
            <dd className="tabular-nums">{last?.time ?? "—"}</dd>
            <dt className="text-slate-500">成功请求 ID</dt>
            <dd className="font-mono break-all">{last?.requestId ?? "—"}</dd>
          </dl>
        </section>
        <a
          className="mt-6 inline-block text-sm text-brand hover:underline"
          href="/login"
        >
          登录控制台 →
        </a>
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  location.pathname === "/login" ? <Console /> : <App />,
);
