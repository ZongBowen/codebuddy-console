import { useEffect, useState } from "react";
import { skipToken, useQuery } from "@tanstack/react-query";
import {
  CalendarClock,
  History,
  Users,
  RefreshCw,
  CircleCheck,
  CircleAlert,
  LoaderCircle,
} from "lucide-react";
import type { ApiError, Profile } from "./api/accounts";
import { departments, directory } from "./api/departments";
import * as api from "./api/usage";
import { Dashboard } from "./dashboard";
import { time } from "./usage-format";
import { Feedback, useAction, value } from "./feedback";

const cycleMessages = {
  available: "",
  no_subscription: "当前无有效订阅，可选已记录周期或自定义时间。",
  invalid: "当前周期边界异常，可选已记录周期或自定义时间。",
  unavailable: "暂时无法读取当前周期，可选已记录周期或自定义时间。",
};

type ScopeReply = Awaited<ReturnType<typeof api.create>>;
type QueryView = {
  loaded?: ScopeReply;
  page?: number;
  previousId?: number;
  denied?: ApiError;
};

function CollectionStatus({ scope }: { scope: api.Scope }) {
  if (!scope.total) return null;
  switch (scope.status) {
    case "scope_only":
      return <p role="status">仅保存了查询范围，未采集用量。</p>;
    case "queued":
    case "running":
      return (
        <p role="status" className="flex items-center gap-2">
          <LoaderCircle className="animate-spin" />
          {scope.status === "queued" ? "正在排队" : "正在采集用量"}
          ，可稍后按查询 ID 重开。
        </p>
      );
    case "failed":
      return (
        <p role="alert" className="warning">
          <CircleAlert />
          采集失败，{scope.failureReason || "请重新查询"}。本次没有用量结果。
        </p>
      );
    case "complete":
      return (
        <p role="status" className="flex items-center gap-2">
          <CircleCheck className="text-emerald-600" />
          用量查询已完成
          {scope.collectedStart && scope.collectedEnd && (
            <>
              {" "}
              · 采集时间 {time(scope.collectedStart, true)} 至{" "}
              {time(scope.collectedEnd, true)}
            </>
          )}
        </p>
      );
  }
}

export function Usage({
  profile,
  onSample,
}: {
  profile: Profile;
  onSample: (time?: string) => void;
}) {
  const enterprise = profile.scope === "enterprise";
  const cycles = useQuery({
    queryKey: ["quota-cycles"],
    queryFn: api.cycles,
    refetchOnWindowFocus: false,
  });
  const groups = useQuery({
    queryKey: ["usage-groups"],
    queryFn: departments,
    enabled: enterprise,
  });
  const [choice, setChoice] = useState<string>();
  const [group, setGroup] = useState("");
  const [specific, setSpecific] = useState(false);
  const people = useQuery({
    queryKey: ["usage-people"],
    queryFn: directory,
    enabled: specific,
  });
  const [view, setView] = useState<QueryView>({});
  const { loaded, previousId, page = 1 } = view;
  function hideResult(id: number, error: ApiError) {
    setView((current) => {
      if (current.loaded?.data.id === id) return { denied: error };
      if (current.previousId === id)
        return { ...current, previousId: undefined, denied: error };
      return current;
    });
  }
  async function readPage(id: number, page: number) {
    try {
      return await api.reopen(id, page);
    } catch (error) {
      if (api.reportDenied(error)) hideResult(id, error);
      throw error;
    }
  }
  const progress = useQuery({
    queryKey: ["usage-query", loaded?.data.id, view.page, loaded?.requestId],
    queryFn: loaded ? () => readPage(loaded.data.id, page) : skipToken,
    // 只有刚创建或重开时使用随响应返回的首屏。翻回第一页也须重新鉴权。
    initialData: view.page === undefined ? loaded : undefined,
    staleTime: Infinity,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchInterval: ({ state }) => {
      const status = state.data?.data.status;
      if (state.error || (status !== "queued" && status !== "running"))
        return false;
      return Math.min(2000 * 2 ** state.dataUpdateCount, 10000);
    },
  });
  const reply = progress.data;
  const scope = progress.isError ? undefined : reply?.data;
  const action = useAction();
  // 已创建的任务只有明确采集失败才回退。翻页和轮询失败时继续按新 ID 读取。
  const fallback = !action.busy && (!loaded || scope?.status === "failed");
  const recheck = previousId !== undefined && fallback;
  const previous = useQuery({
    queryKey: ["usage-previous", previousId, loaded?.data.id],
    queryFn:
      previousId === undefined ? skipToken : () => readPage(previousId, 1),
    enabled: recheck,
  });
  const last =
    recheck && previous.isSuccess && previous.fetchStatus === "idle"
      ? previous.data.data
      : undefined;
  const recheckError = fallback ? view.denied || previous.error : null;
  const options = cycles.data?.data;
  const current = cycles.isError ? undefined : api.currentCycle(options);
  const endExclusive = current?.endExclusive;
  // 到期复核尚未返回时，旧详情中的利用率和剩余量已经失效。
  const currentCycleId =
    cycles.fetchStatus === "idle" &&
    current &&
    Date.parse(current.endExclusive) > Date.now()
      ? current.id
      : undefined;
  const { refetch } = cycles;
  useEffect(() => {
    if (!endExclusive) return;
    const end = Date.parse(endExclusive);
    let timer: number;
    function check() {
      window.clearTimeout(timer);
      const remaining = end - Date.now();
      if (remaining <= 0) {
        void refetch({ cancelRefetch: false });
      } else {
        // 月周期可能超过浏览器单次定时器的上限。
        timer = window.setTimeout(check, Math.min(remaining, 2_147_483_647));
      }
    }
    check();
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [endExclusive, refetch]);

  const cycleSample = cycles.data?.meta?.sampledAt;
  const groupSample = groups.data?.meta.sampledAt;
  const peopleSample = people.data?.meta.sampledAt;
  const querySample = reply?.meta?.sampledAt;
  const previousSample = previous.data?.meta?.sampledAt;
  useEffect(() => {
    onSample(cycleSample);
    onSample(groupSample);
    onSample(peopleSample);
    onSample(querySample);
    onSample(previousSample);
  }, [
    onSample,
    cycleSample,
    groupSample,
    peopleSample,
    querySample,
    previousSample,
  ]);

  const selected = choice ?? (current ? "current" : "minute");
  const day = selected === "day";
  const custom = day || selected === "minute";
  const members = people.data?.data.filter(
    (m) => !group || String(m.departmentId ?? "unassigned") === group,
  );

  function load(
    result: () => Promise<ScopeReply | undefined>,
    source?: api.Scope,
  ) {
    action.run(async () => {
      // 重查成功前保留失败任务的 ID、失败原因和原条件重试入口。
      if (source?.status !== "failed") setView({ previousId: source?.id });
      try {
        const loaded = await result();
        if (loaded) setView(({ previousId }) => ({ loaded, previousId }));
      } catch (error) {
        if (api.reportDenied(error)) {
          // 刷新 404 也可能来自新名单，只允许按旧成功 ID 独立复核。
          setView(({ previousId }) =>
            error.code === "NOT_FOUND" ? { previousId } : {},
          );
        }
        throw error;
      }
    });
  }
  return (
    <>
      <section className="panel p-5!">
        <div className="toolbar">
          <div className="flex items-center gap-3">
            <h2 className="flex items-center gap-2">
              <CalendarClock />
              统计范围
            </h2>
            <span className="badge">北京时间 · 仅统计完整分钟</span>
          </div>
          <form
            className="filter mt-0!"
            onSubmit={(e) => {
              e.preventDefault();
              const id = Number(value(new FormData(e.currentTarget), "id"));
              load(() => api.reopen(id, 1));
            }}
          >
            <input
              aria-label="查询 ID"
              className="max-w-36!"
              name="id"
              type="number"
              min="1"
              required
              placeholder="输入查询 ID"
            />
            <button disabled={action.busy}>
              <History />
              重开查询
            </button>
          </form>
        </div>
        <Feedback
          error={cycles.error || groups.error || (specific && people.error)}
        />
        {options && options.status !== "available" && (
          <p role="status">{cycleMessages[options.status]}</p>
        )}
        <form
          onInput={(e) => {
            if (!choice && e.target instanceof HTMLInputElement)
              setChoice(selected);
          }}
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            const start = value(form, "start"),
              end = value(form, "end");
            const filters = {
              unassigned: group === "unassigned",
              departmentId:
                group && group !== "unassigned" ? Number(group) : undefined,
              ...(specific
                ? { memberIds: form.getAll("members").map(Number) }
                : {}),
            };
            load(async () => {
              if (selected === "current") {
                let active = current;
                // 后台标签页的定时器可能延迟，提交前必须再次核对排他终点。
                if (!active || Date.parse(active.endExclusive) <= Date.now()) {
                  const fresh = await refetch({ cancelRefetch: false });
                  if (!fresh.isSuccess) return;
                  active = api.currentCycle(fresh.data.data);
                  if (!active) return;
                }
                return api.create({ ...filters, cycleId: active.id });
              }
              const range = day
                ? api.days(start, end)
                : selected === "minute"
                  ? { startAt: start + "+08:00", endExclusive: end + "+08:00" }
                  : { cycleId: Number(selected) };
              return api.create({ ...filters, ...range });
            });
          }}
        >
          <div
            className={
              custom
                ? "grid items-end gap-4 lg:grid-cols-3"
                : "grid items-end gap-4 lg:grid-cols-3 xl:grid-cols-[minmax(26rem,2.5fr)_1fr_1fr_auto]"
            }
          >
            <label
              className={custom ? undefined : "lg:col-span-3 xl:col-span-1"}
            >
              统计时间
              <select
                value={selected}
                onChange={(e) =>
                  setChoice(
                    e.target.value === "current" ? undefined : e.target.value,
                  )
                }
              >
                {options?.cycles.map((c) => (
                  <option
                    key={c.id}
                    value={c.id === current?.id ? "current" : c.id}
                  >
                    {c.id === current?.id ? "当前周期" : "已记录周期"} ·{" "}
                    {time(c.startAt)} 至 {time(c.endExclusive)}（不含）
                  </option>
                ))}
                <option value="minute">自定义时间</option>
                <option value="day">按整日选择</option>
              </select>
            </label>
            {custom && (
              <>
                <label>
                  {day ? "开始日期" : "开始时间"}
                  <input
                    key={selected + "start"}
                    name="start"
                    required
                    type={day ? "date" : "datetime-local"}
                  />
                </label>
                <label>
                  {day ? "结束日期（含）" : "结束时间（不含）"}
                  <input
                    key={selected + "end"}
                    name="end"
                    required
                    type={day ? "date" : "datetime-local"}
                  />
                </label>
              </>
            )}
            {enterprise ? (
              <label>
                研发处
                <select
                  value={group}
                  onChange={(e) => setGroup(e.target.value)}
                >
                  <option value="">全企业</option>
                  {groups.data?.data.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name}
                    </option>
                  ))}
                  <option value="unassigned">待分配</option>
                </select>
              </label>
            ) : (
              <span className="py-3">研发处 · {profile.departmentName}</span>
            )}
            <label>
              成员范围
              <select
                value={specific ? "some" : "all"}
                onChange={(e) => setSpecific(e.target.value === "some")}
              >
                <option value="all">范围内全部成员</option>
                <option value="some">指定成员</option>
              </select>
            </label>
            <button
              className="primary"
              disabled={action.busy || (specific && !members)}
            >
              <Users />
              发起查询
            </button>
          </div>
          {specific && (
            <label>
              选择成员（可多选，未选择时名单为空）
              <select multiple key={group} name="members" size={5}>
                {members?.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name} · {m.userId}
                    {!m.present && " · 已离开"}
                  </option>
                ))}
              </select>
            </label>
          )}
          {!scope && (
            <small>启用用量采集后，已确认的历史明细会长期保存。</small>
          )}
        </form>
      </section>
      <Feedback error={recheckError || action.error} />
      {recheckError && !api.reportDenied(recheckError) && (
        <button onClick={() => void previous.refetch()}>
          <RefreshCw />
          重试读取上次查询 #{previousId}
        </button>
      )}
      {loaded && progress.isError && (
        <>
          <Feedback error={progress.error} />
          {!api.reportDenied(progress.error) && (
            <button
              disabled={progress.isFetching}
              onClick={() => void progress.refetch()}
            >
              <RefreshCw />
              重试读取查询 #{loaded.data.id} 第 {page} 页
            </button>
          )}
        </>
      )}
      {(action.busy || (loaded && progress.isPending)) && (
        <p role="status">正在读取查询范围…</p>
      )}
      {scope && (
        <section className="panel directory">
          <div className="px-5 py-4">
            <div className="toolbar">
              <h2>
                查询 #{scope.id} · 纳入 {scope.total} 人
              </h2>
              {scope.status === "complete" && scope.report && (
                <span className="badge mr-auto">用量看板</span>
              )}
              {(scope.status === "complete" || scope.status === "failed") && (
                <button
                  disabled={action.busy}
                  onClick={() => load(() => api.refresh(scope.id), scope)}
                >
                  <RefreshCw />
                  {scope.status === "failed" ? "重新查询" : "刷新"}
                </button>
              )}
            </div>
            <CollectionStatus scope={scope} />
            <div className="toolbar mt-2 text-slate-600">
              <span>
                实际区间 {time(scope.startAt)} 至{" "}
                {time(scope.actualEndExclusive)}（不含）
              </span>
              <span>按查询时归属汇总 · {time(scope.createdAt, true)}</span>
            </div>
            {scope.endExclusive !== scope.actualEndExclusive && (
              <small>
                所选终点 {time(scope.endExclusive)}
                （不含），已截到创建时的完整分钟。
              </small>
            )}
          </div>
          {!scope.total ? (
            <p className="pb-5" role="status">
              无符合条件的成员
            </p>
          ) : (
            scope.status !== "complete" && (
              <div className="overflow-x-auto">
                <table>
                  <thead>
                    <tr>
                      <th>成员 / UUID</th>
                      <th>查询时研发处</th>
                      <th>查询时状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {scope.targets.map((t) => (
                      <tr key={t.memberId}>
                        <td>
                          {t.name}
                          <small>{t.userId}</small>
                        </td>
                        <td>{t.departmentName ?? "待分配"}</td>
                        <td>
                          {t.present ? "在册" : "已离开"}
                          {t.unknownJoinedAt && (
                            <span className="badge ml-2">加入日期未知</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}
          {scope.status !== "complete" && scope.total > 20 && (
            <footer>
              <button
                disabled={action.busy || page === 1}
                onClick={() =>
                  setView((current) => ({ ...current, page: page - 1 }))
                }
              >
                上一页
              </button>
              第 {page} 页
              <button
                disabled={action.busy || page * 20 >= scope.total}
                onClick={() =>
                  setView((current) => ({ ...current, page: page + 1 }))
                }
              >
                下一页
              </button>
            </footer>
          )}
        </section>
      )}
      {scope?.status === "complete" && scope.report && (
        <Dashboard
          key={scope.id}
          id={scope.id}
          isCurrentCycle={scope.cycleId === currentCycleId}
          enterprise={enterprise}
          onSample={onSample}
          onDenied={hideResult}
        />
      )}
      {last?.status === "complete" && (
        <section aria-label="上次成功结果">
          <div className="panel border-amber-200! bg-amber-50!" role="status">
            <h2>刷新失败，以下为上次成功结果 · 查询 #{last.id}</h2>
            <p>
              {last.collectedStart && last.collectedEnd ? (
                <>
                  原采集时间 {time(last.collectedStart, true)} 至{" "}
                  {time(last.collectedEnd, true)}
                </>
              ) : (
                "无符合条件的成员"
              )}{" "}
              · 按查询时归属汇总 · {time(last.createdAt, true)}
            </p>
            <p>
              实际区间 {time(last.startAt)} 至 {time(last.actualEndExclusive)}
              （不含）
            </p>
          </div>
          <Dashboard
            key={last.id}
            id={last.id}
            isCurrentCycle={last.cycleId === currentCycleId}
            enterprise={enterprise}
            onSample={onSample}
            onDenied={hideResult}
          />
        </section>
      )}
    </>
  );
}
