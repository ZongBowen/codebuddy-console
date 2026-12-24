import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CalendarClock, History, Users } from "lucide-react";
import type { Profile } from "./api/accounts";
import { departments, directory } from "./api/departments";
import * as api from "./api/usage";
import { Feedback, useAction, value } from "./feedback";

const cycleMessages = {
  available: "",
  no_subscription: "当前无有效订阅，可选已记录周期或自定义时间。",
  invalid: "当前周期边界异常，可选已记录周期或自定义时间。",
  unavailable: "暂时无法读取当前周期，可选已记录周期或自定义时间。",
};

function time(iso: string, seconds = false) {
  return new Date(iso).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    dateStyle: "short",
    timeStyle: seconds ? "medium" : "short",
    hour12: false,
  });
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
  const [scope, setScope] = useState<api.Scope>();
  const [page, setPage] = useState(1);
  const action = useAction();
  const options = cycles.data?.data;
  const current = cycles.isError ? undefined : api.currentCycle(options);
  const endExclusive = current?.endExclusive;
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
  useEffect(() => {
    onSample(cycleSample);
    onSample(groupSample);
    onSample(peopleSample);
  }, [onSample, cycleSample, groupSample, peopleSample]);

  const selected = choice ?? (current ? "current" : "minute");
  const day = selected === "day";
  const members = people.data?.data.filter(
    (m) => !group || String(m.departmentId ?? "unassigned") === group,
  );

  function load(
    result: () => Promise<Awaited<ReturnType<typeof api.create>> | undefined>,
    nextPage = 1,
  ) {
    setScope(undefined);
    action.run(async () => {
      const reply = await result();
      if (!reply) return;
      onSample(reply.meta?.sampledAt);
      setScope(reply.data);
      setPage(nextPage);
    });
  }
  return (
    <>
      <section className="panel">
        <div className="toolbar">
          <h2 className="flex items-center gap-2">
            <CalendarClock />
            统计范围
          </h2>
          <span className="badge">北京时间 · 仅统计完整分钟</span>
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
          <div className="grid items-end gap-4 lg:grid-cols-3">
            <label>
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
            {(day || selected === "minute") && (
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
          </div>
          <div className="grid items-end gap-4 lg:grid-cols-3">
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
              查询名单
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
        </form>
      </section>
      <form
        className="filter"
        onSubmit={(e) => {
          e.preventDefault();
          const id = Number(value(new FormData(e.currentTarget), "id"));
          load(() => api.reopen(id, 1));
        }}
      >
        <input
          aria-label="查询 ID"
          className="max-w-48!"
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
        <span>仅核对统计区间和人员归属，尚未采集用量。</span>
      </form>
      <Feedback error={action.error} />
      {action.busy && <p role="status">正在读取查询范围…</p>}
      {scope && (
        <section className="panel directory">
          <div className="px-5 py-4">
            <div className="toolbar">
              <h2>
                查询 #{scope.id} · 纳入 {scope.total} 人
              </h2>
              <span>按查询时归属汇总 · {time(scope.createdAt, true)}</span>
            </div>
            <p>
              实际区间 {time(scope.startAt)} 至 {time(scope.actualEndExclusive)}
              （不含）
            </p>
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
          )}
          {scope.total > 20 && (
            <footer>
              <button
                disabled={page === 1}
                onClick={() =>
                  load(() => api.reopen(scope.id, page - 1), page - 1)
                }
              >
                上一页
              </button>
              第 {page} 页
              <button
                disabled={page * 20 >= scope.total}
                onClick={() =>
                  load(() => api.reopen(scope.id, page + 1), page + 1)
                }
              >
                下一页
              </button>
            </footer>
          )}
        </section>
      )}
    </>
  );
}
