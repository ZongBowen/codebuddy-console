import { useEffect, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  CalendarClock,
  Check,
  CircleMinus,
  Clock,
  RefreshCw,
} from "lucide-react";
import { ApiError, type Schema } from "./api/accounts";
import { departments, directory } from "./api/departments";
import { confirm, preview, type Preview, type Receipt } from "./api/quotas";
import { currentCycle } from "./api/usage";
import { useQuotaCycles } from "./use-quota-cycles";
import { Feedback, useAction, value } from "./feedback";
import { credits, time } from "./usage-format";

const states = {
  ready: "待调整",
  unchanged: "同值跳过",
  invalid: "成员无效",
  unknown: "原限额未知",
};

function limit(
  type: Schema["PreviewItem"]["oldLimitType"],
  amount: number | null,
) {
  if (type === "unlimited") return "不限量";
  return amount?.toLocaleString("zh-CN") ?? "未知";
}

function Review({ data, edit }: { data: Preview; edit: () => void }) {
  const action = useAction();
  // 一次预览始终使用同一个键。请求中断时只允许用户手动重试同一确认。
  const [key] = useState(() => crypto.randomUUID());
  const [receipt, setReceipt] = useState<Receipt>();
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(
      () => setExpired(true),
      Date.parse(data.expiresAt) - Date.now(),
    );
    return () => window.clearTimeout(timer);
  }, [data.expiresAt]);
  const error = action.error;
  const retry =
    !!error &&
    (!(error instanceof ApiError) ||
      [
        "UNAVAILABLE",
        "DIRECTORY_UNAVAILABLE",
        "CYCLE_UNAVAILABLE",
        "RATE_LIMIT",
      ].includes(error.code));
  const conflicts = error instanceof ApiError ? error.memberIds : [];
  const stale =
    expired ||
    (error instanceof ApiError &&
      [
        "MEMBER_CHANGED",
        "CONFIG_CHANGED",
        "CYCLE_CHANGED",
        "PREVIEW_EXPIRED",
        "PREVIEW_CONSUMED",
      ].includes(error.code));
  const disabled = !data.canConfirm || action.busy || (stale && !retry);
  return (
    <section className="panel" aria-label="确认预览">
      <div className="toolbar">
        <h2>调额预览 #{data.id}</h2>
        <span className="badge">
          共 {data.items.length} 人 · 待调整 {data.readyCount} 人
        </span>
      </div>
      <p>
        当前周期 {time(data.startAt)} 至 {time(data.endExclusive)}（不含）
      </p>
      <p className="break-all">调整原因 · {data.reason}</p>
      <div className="mt-5 max-h-96 overflow-auto rounded-lg border border-slate-200">
        <table aria-label="逐人调额预览" className="tabular-nums">
          <thead className="sticky top-0">
            <tr>
              <th>成员 / UUID</th>
              <th>原限额</th>
              <th>目标限额</th>
              <th>差额</th>
              <th>当前用量</th>
              <th>处理方式</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((row) => (
              <tr key={row.memberId}>
                <td>
                  {row.name}
                  <small>{row.userId}</small>
                </td>
                <td>{limit(row.oldLimitType, row.oldLimit)}</td>
                <td>{limit(row.limitType, row.newLimit)}</td>
                <td>
                  {row.difference?.toLocaleString("zh-CN", {
                    signDisplay: "exceptZero",
                  }) ?? "—"}
                </td>
                <td>
                  {row.totalUsed === null ? "未知" : credits(row.totalUsed)}
                </td>
                <td>
                  {conflicts.includes(row.memberId) ? (
                    <span className="badge pending_activation">已占用</span>
                  ) : (
                    <span
                      className={
                        row.status === "ready" ? "badge active" : "badge"
                      }
                    >
                      {row.status === "ready" ? <Check /> : <CircleMinus />}
                      {states[row.status]}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        单位为 Credits。当前用量取上游周期累计，仅供参考。表中时间为北京时间。
      </small>
      {receipt ? (
        <p className="info" role="status">
          调额任务 #{receipt.operationId}
          {receipt.status === "expired" ? (
            " 排队超时，任务已失效，未发送调额请求。"
          ) : (
            <>
              {" "}
              已入队，最晚开始时间为 {time(receipt.queueDeadline, true)}
              。当前版本仅保存任务，尚未发送调额请求。
            </>
          )}
        </p>
      ) : (
        <>
          <p role="status" className="flex items-center gap-2">
            <Clock />
            {!data.readyCount ? (
              "没有需要调整的有效成员。"
            ) : retry ? (
              "尚未取得确认结果。重试将沿用原预览和幂等键。"
            ) : stale ? (
              "预览已失效，请重新预览。"
            ) : (
              <>
                请在 {time(data.expiresAt, true)}{" "}
                前确认。当前版本仅入队，暂不执行远端调额。
              </>
            )}
          </p>
          <Feedback error={error} />
        </>
      )}
      <div className="actions mt-4 justify-end">
        <button disabled={action.busy} onClick={edit}>
          {receipt ? "再次调整" : "返回编辑"}
        </button>
        {!receipt && (
          <button
            className="primary"
            disabled={disabled}
            onClick={() =>
              action.run(async () => {
                const result = await confirm({ previewId: data.id }, key);
                setReceipt(result.data);
              })
            }
          >
            {action.busy
              ? "正在确认…"
              : retry
                ? "重试确认"
                : `确认调额（${data.readyCount} 人）`}
          </button>
        )}
      </div>
    </section>
  );
}

export function Quotas({ onSample }: { onSample: (sample?: string) => void }) {
  const [review, setReview] = useState<Preview>();
  const [byGroup, setByGroup] = useState(false);
  const [selected, setSelected] = useState<number[]>([]);
  const [search, setSearch] = useState("");
  const [unlimited, setUnlimited] = useState(false);
  const action = useAction();
  const period = useQuotaCycles(!review);
  const groups = useQuery({
    queryKey: ["quota-groups"],
    queryFn: departments,
    enabled: !review && byGroup,
  });
  const people = useQuery({
    queryKey: ["quota-members"],
    queryFn: directory,
    enabled: !review && !byGroup,
  });
  const source = byGroup ? groups : people;
  useEffect(() => {
    onSample(source.data?.meta.sampledAt);
    onSample(period.data?.meta?.sampledAt);
  }, [source.data, period.data, onSample]);
  const candidate = currentCycle(period.data?.data);
  const current =
    period.isSuccess &&
    period.fetchStatus === "idle" &&
    candidate &&
    Date.parse(candidate.startAt) <= Date.now() &&
    Date.now() < Date.parse(candidate.endExclusive)
      ? candidate
      : undefined;
  const term = search.trim().toLowerCase();
  const available =
    people.data?.data.filter(
      (m) =>
        m.present &&
        (m.name.toLowerCase().includes(term) || m.userId.includes(term)),
    ) ?? [];

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current) return;
    // 标签页恢复时，周期定时器可能尚未触发。先刷新，让操作者核对新周期。
    if (Date.parse(current.endExclusive) <= Date.now()) {
      void period.refetch({ cancelRefetch: false });
      return;
    }
    const fields = new FormData(event.currentTarget);
    const input = {
      ...(byGroup
        ? { departmentId: Number(value(fields, "departmentId")) }
        : { memberIds: selected }),
      reason: value(fields, "reason"),
    };
    action.run(async () => {
      const result = await preview(
        unlimited
          ? { ...input, limitType: "unlimited" }
          : {
              ...input,
              limitType: "limited",
              newLimit: Number(value(fields, "newLimit")),
            },
      );
      setReview(result.data);
    });
  }

  return (
    <>
      {review && <Review data={review} edit={() => setReview(undefined)} />}
      <div hidden={!!review}>
        <div className="toolbar mt-4">
          <span className="actions text-slate-600">
            <CalendarClock />
            {current
              ? `当前周期 ${time(current.startAt)} 至 ${time(current.endExclusive)}（不含）`
              : period.isPending || period.isFetching
                ? "正在读取当前周期…"
                : "当前无可用周期，暂时不能调额。"}
          </span>
          <button
            disabled={period.isFetching || source.isFetching || action.busy}
            onClick={() => {
              void period.refetch();
              void source.refetch();
            }}
          >
            <RefreshCw />
            刷新周期和名单
          </button>
        </div>
        <Feedback error={period.error || source.error} />
        <form onSubmit={submit} className="!mt-0">
          <fieldset
            disabled={action.busy}
            className="grid gap-x-5 lg:grid-cols-[minmax(0,3fr)_minmax(18rem,2fr)]"
          >
            <section className="panel min-w-0">
              <div className="toolbar">
                <h2>1 · 选择对象</h2>
                <div className="actions">
                  {["按成员", "按研发处"].map((label, i) => (
                    <button
                      key={label}
                      type="button"
                      aria-pressed={byGroup === !!i}
                      className="aria-pressed:!bg-blue-50 aria-pressed:!text-brand"
                      onClick={() => setByGroup(!!i)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              {byGroup ? (
                <>
                  <label className="mt-4">
                    目标研发处
                    <select required name="departmentId" defaultValue="">
                      <option value="">选择研发处</option>
                      {groups.data?.data.map((group) => (
                        <option key={group.id} value={group.id}>
                          {group.name}（{group.memberCount} 人）
                        </option>
                      ))}
                    </select>
                  </label>
                  <p>预览将列出该处所有在册成员，逐人核对后再确认。</p>
                </>
              ) : (
                <>
                  <input
                    className="mt-4"
                    type="search"
                    aria-label="搜索成员"
                    placeholder="搜索姓名或 UUID"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  <div className="mt-3 max-h-72 divide-y divide-slate-100 overflow-auto">
                    {available.map((m) => (
                      <label
                        key={m.id}
                        className="grid-cols-[auto_1fr] items-center rounded-lg p-2 hover:bg-blue-50"
                      >
                        <input
                          type="checkbox"
                          checked={selected.includes(m.id)}
                          onChange={(e) =>
                            setSelected(
                              e.target.checked
                                ? [...selected, m.id]
                                : selected.filter((id) => id !== m.id),
                            )
                          }
                        />
                        <span>
                          {m.name} · {m.departmentName ?? "待分配"}
                          {!m.enabled && " · 已禁用"}
                          <small>{m.userId}</small>
                        </span>
                      </label>
                    ))}
                    {people.isPending ? (
                      <p>正在读取名单…</p>
                    ) : (
                      !available.length &&
                      !people.error && <p>无符合条件的成员</p>
                    )}
                  </div>
                  <div className="toolbar mt-3">
                    <span>已选 {selected.length} 人</span>
                    <button
                      type="button"
                      className="plain"
                      disabled={!selected.length}
                      onClick={() => setSelected([])}
                    >
                      清空选择
                    </button>
                  </div>
                </>
              )}
            </section>
            <section className="panel min-w-0">
              <h2>2 · 设置目标限额</h2>
              <label className="mt-5">
                限额类型
                <select
                  value={unlimited ? "unlimited" : "limited"}
                  onChange={(e) => setUnlimited(e.target.value === "unlimited")}
                >
                  <option value="limited">有限额度</option>
                  <option value="unlimited">不限量</option>
                </select>
              </label>
              {!unlimited && (
                <label className="mt-4">
                  每人目标限额（Credits）
                  <input
                    name="newLimit"
                    type="number"
                    min="1"
                    max="999999999"
                    step="1"
                    required
                    placeholder="输入 1 至 999999999 的整数"
                  />
                </label>
              )}
              <label className="mt-4">
                调整原因
                <textarea
                  name="reason"
                  className="!my-0 !font-sans"
                  maxLength={500}
                  required
                  placeholder="说明调整依据，供审计核对"
                />
              </label>
              <Feedback error={action.error} />
              <button
                className="primary mt-5 w-full"
                disabled={
                  !current ||
                  !source.data ||
                  !!source.error ||
                  (!byGroup && !selected.length)
                }
              >
                {action.busy ? "正在核对限额…" : "生成预览"}
              </button>
            </section>
          </fieldset>
        </form>
      </div>
    </>
  );
}
