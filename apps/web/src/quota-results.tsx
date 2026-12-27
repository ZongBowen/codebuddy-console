import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, RefreshCw, Search } from "lucide-react";
import type { Schema } from "./api/accounts";
import * as api from "./api/quotas";
import { Feedback, useAction, value } from "./feedback";
import { time } from "./usage-format";

const statuses = {
  queued: "排队中",
  expired: "任务已失效，未发送调额请求",
  running: "执行中",
  verifying: "回查中",
  needs_review: "待复核",
  succeeded: "全部目标已核实",
  partial: "部分目标已核实",
  failed: "无目标核实成功",
};
const outcomes = {
  ...statuses,
  unchanged: "同值跳过",
  invalid: "成员无效",
  unknown: "原限额未知",
  not_sent: "未发送",
  conflict: "原值冲突",
  verified: "目标已核实",
  resolved: "人工结束",
};
const differences = {
  target: "与目标一致",
  original: "仍为原值",
  other: "可能有外部变更",
  invalid: "成员资格未核实",
  missing: "未返回成员",
  unknown: "限额未知",
  error: "读取失败",
};
const actions: Record<string, string> = {
  preview: "生成预览",
  confirm: "确认入队",
  expired: "排队失效",
  reconfirm_required: "旧版仅确认入队，需重新预览并确认",
  start: "开始执行",
  precheck: "写前复核",
  intent: "登记发送意图",
  response: "写请求返回",
  verify: "只读回查",
  stop: "停止后续写入",
  recover: "恢复执行",
  reconcile: "申请重新核实",
  resolve: "人工结束",
};

export function limit(
  kind: Schema["CurrentQuota"]["limitKind"],
  amount: number | null,
) {
  if (kind === "departed") return "已离开";
  if (kind === "unlimited") return "不限量";
  return amount?.toLocaleString("zh-CN") ?? "未知";
}

function ReviewActions({ id }: { id: number }) {
  const [ending, setEnding] = useState(false);
  const queryClient = useQueryClient();
  const action = useAction();
  function submit(body?: Schema["Resolution"]) {
    action.run(async () => {
      const updated = await api.review(id, body);
      await queryClient.cancelQueries({ queryKey: ["quota-job", id] });
      queryClient.setQueryData(["quota-job", id], updated);
    });
  }
  return (
    <section className="panel" aria-label="处理待复核任务">
      <h2>待复核成员仍被占用</h2>
      <p>
        重新核实只读取实际限额。人工结束将释放占用，之后如需调整，请重新预览。
      </p>
      {!ending ? (
        <div className="actions mt-4">
          <button
            className="primary"
            disabled={action.busy}
            onClick={() => submit()}
          >
            <RefreshCw />
            重新核实
          </button>
          <button
            className="danger"
            disabled={action.busy}
            onClick={() => setEnding(true)}
          >
            人工结束
          </button>
        </div>
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const fields = new FormData(event.currentTarget);
            submit({
              executionStopped: fields.has("stopped"),
              evidence: value(fields, "evidence"),
              risk: value(fields, "risk"),
              reason: value(fields, "reason"),
            });
          }}
        >
          <label>
            核实证据
            <input name="evidence" required maxLength={500} />
          </label>
          <label>
            遗留风险
            <input name="risk" required maxLength={500} />
          </label>
          <label>
            结束原因
            <input name="reason" required maxLength={500} />
          </label>
          <label className="!flex items-center">
            <input type="checkbox" name="stopped" required />
            我已确认本地执行结束，了解远端仍可能延迟生效
          </label>
          <div className="actions">
            <button
              type="button"
              disabled={action.busy}
              onClick={() => setEnding(false)}
            >
              取消
            </button>
            <button className="danger" disabled={action.busy}>
              确认结束并释放占用
            </button>
          </div>
        </form>
      )}
      <Feedback error={action.error} />
    </section>
  );
}

function Results({ data }: { data: api.Detail }) {
  const observations = new Map<number, Schema["Observation"]>();
  const checked = new Set<number>();
  const batches = new Map<number, number>();
  const notSent = new Set(
    data.items
      .filter((row) => row.status === "not_sent")
      .map((row) => row.memberId),
  );
  for (const batch of data.batches)
    for (const mid of batch.memberIds) batches.set(mid, batch.id);
  for (const entry of data.audit)
    for (const row of entry.evidence?.observations ?? []) {
      observations.set(row.memberId, row);
      if (entry.action === "verify") checked.add(row.memberId);
    }
  return (
    <>
      <section className="panel directory">
        <h2 className="px-5 py-4">逐人结果 · Credits</h2>
        <div className="max-h-96 overflow-auto">
          <table aria-label="逐人调额结果">
            <thead className="sticky top-0">
              <tr>
                <th>成员 / UUID</th>
                <th>预览原值</th>
                <th>目标</th>
                <th>最近观测</th>
                <th>结果 / 批次</th>
                <th>上游最近操作人</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((row) => {
                const obs = observations.get(row.memberId);
                const batch = batches.get(row.memberId);
                return (
                  <tr key={row.memberId}>
                    <td>
                      {row.name}
                      <small>{row.userId}</small>
                    </td>
                    <td>{limit(row.oldLimitType, row.oldLimit)}</td>
                    <td>{limit(data.limitType, data.newLimit)}</td>
                    <td>
                      {obs ? (
                        <>
                          {limit(obs.limitType, obs.limit)} ·{" "}
                          {differences[obs.difference]}
                          <small>
                            {checked.has(row.memberId) ? "回查" : "写前"}{" "}
                            {time(obs.observedAt, true)}
                          </small>
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <span
                        className={
                          row.status === "verified"
                            ? "badge active"
                            : row.status === "needs_review" ||
                                row.status === "conflict"
                              ? "badge pending_activation"
                              : "badge"
                        }
                      >
                        {outcomes[row.status]}
                        {batch && ` · #${batch}`}
                      </span>
                      {row.note && <small>{row.note}</small>}
                    </td>
                    <td>
                      {obs?.operator || obs?.operatorId || "—"}
                      <small>{obs?.operatedAt}</small>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      {!!data.batches.length && (
        <section className="panel">
          <h2>发送批次</h2>
          <p>回查只说明观测时的限额。实际值达到目标，仍可能由其他操作导致。</p>
          {data.batches.map((b) => (
            <div key={b.id} className="mt-3 border-t border-slate-100 pt-3">
              <b>
                批次 #{b.id} · {b.memberIds.length} 人
              </b>
              <span className="ml-3">
                {b.memberIds.every((mid) => notSent.has(mid))
                  ? (b.error ?? "未发送")
                  : b.affectedCount === null
                    ? `未取得成功响应${b.error ? " · " + b.error : ""}`
                    : `上游调用已确认 · 影响 ${b.affectedCount} 人`}
              </span>
              {b.affectedCount !== null &&
                b.affectedCount !== b.memberIds.length && (
                  <span className="badge pending_activation ml-2">
                    影响人数不符
                  </span>
                )}
              <small>
                意图 {time(b.intentAt, true)} · 返回{" "}
                {b.finishedAt ? time(b.finishedAt, true) : "未知"} · 上游请求 ID{" "}
                {b.upstreamId ?? "未知"}
              </small>
              <small>
                已回查 {b.attempts} 次
                {b.nextCheckAt && ` · 下次回查 ${time(b.nextCheckAt, true)}`}
              </small>
            </div>
          ))}
        </section>
      )}
      <section className="panel">
        <details>
          <summary className="cursor-pointer text-base font-semibold">
            调额审计（{data.audit.length}）
          </summary>
          {data.audit.map((log) => {
            const resolution = log.evidence?.resolution;
            const ids = [
              log.cycleRequestId,
              ...(log.evidence?.upstreamIds ?? []),
            ].filter(Boolean);
            return (
              <div className="mt-3 border-t border-slate-100 pt-3" key={log.id}>
                <b>{actions[log.action] ?? log.action}</b>{" "}
                {log.evidence?.batchId && ` · 批次 #${log.evidence.batchId}`} ·{" "}
                {log.actorId ? `超管 #${log.actorId}` : "系统"} ·{" "}
                {time(log.recordedAt, true)}
                <small>本地请求 ID {log.requestId}</small>
                {!!ids.length && <small>上游请求 ID {ids.join("、")}</small>}
                {log.evidence?.message && <p>{log.evidence.message}</p>}
                {resolution && (
                  <p>
                    核实证据 · {resolution.evidence}
                    <br />
                    遗留风险 · {resolution.risk}
                    <br />
                    结束原因 · {resolution.reason}
                  </p>
                )}
                {log.evidence?.observations?.map((o) => (
                  <small key={o.memberId}>
                    成员 #{o.memberId} · {limit(o.limitType, o.limit)} ·{" "}
                    {differences[o.difference]} · {time(o.observedAt, true)}
                  </small>
                ))}
              </div>
            );
          })}
        </details>
      </section>
    </>
  );
}

function ongoing(status?: api.Job["status"]) {
  return status === "queued" || status === "running" || status === "verifying";
}

export function JobDetail({
  id,
  back,
  backLabel,
  receipt,
}: {
  id: number;
  receipt?: api.Receipt;
  back: () => void;
  backLabel: string;
}) {
  const result = useQuery({
    queryKey: ["quota-job", id],
    queryFn: () => api.detail(id),
    refetchInterval: (q) =>
      !q.state.error && ongoing(q.state.data?.data.status) ? 1000 : false,
  });
  const data = result.isSuccess ? result.data.data : undefined;
  return (
    <>
      <div className="toolbar mt-4">
        <button onClick={back}>
          <ArrowLeft />
          {backLabel}
        </button>
        <button
          disabled={result.isFetching}
          onClick={() => void result.refetch()}
        >
          <RefreshCw />
          刷新任务
        </button>
      </div>
      {receipt && !data && (
        <section className="panel" aria-label="确认回执">
          <h2 role="status">
            调额任务 #{receipt.operationId} 已受理 · 回执状态{" "}
            {statuses[receipt.status]}
          </h2>
          <p>
            确认入队 {time(receipt.confirmedAt, true)} · 排队截止{" "}
            {time(receipt.queueDeadline, true)}（北京时间）
          </p>
          <p>
            {result.isError
              ? "任务结果查询失败，请刷新任务查看进度，无需再次提交。"
              : "正在读取任务结果…"}
          </p>
        </section>
      )}
      <Feedback error={result.error} />
      {!receipt && result.isPending && (
        <p role="status">正在读取调额任务 #{id}…</p>
      )}
      {data && (
        <>
          <section className="panel">
            <div className="toolbar">
              <h2 role="status">
                调额任务 #{id} ·{" "}
                {data.status === "expired" &&
                  data.audit.some((log) => log.action === "expired") &&
                  "排队超时，"}
                {statuses[data.status]}
              </h2>
              <span className="badge">
                预览 #{data.previewId} · {data.items.length} 人
              </span>
            </div>
            <p>
              {data.actorName}（超管 #{data.actorId}） · {data.reason}
            </p>
            <small>
              确认入队 {time(data.confirmedAt, true)} ·{" "}
              {data.startedAt
                ? "开始执行 " + time(data.startedAt, true)
                : "最晚开始 " + time(data.queueDeadline, true)}
            </small>
            <small>
              周期 {time(data.startAt)} 至 {time(data.endExclusive)}（不含） ·
              北京时间
            </small>
          </section>
          <Results data={data} />
          {data.status === "needs_review" && <ReviewActions id={id} />}
        </>
      )}
    </>
  );
}

export function QuotaJobs({ memberId }: { memberId?: number }) {
  const [id, setId] = useState<number>();
  const [page, setPage] = useState(1);
  const [requestId, setRequestId] = useState("");
  const params = new URLSearchParams({ page: String(page) });
  if (requestId) params.set("requestId", requestId);
  const list = useQuery({
    queryKey: ["quota-jobs", memberId, params.toString()],
    queryFn: () => api.jobs(params, memberId),
    enabled: !id,
    refetchInterval: (q) =>
      !id && !q.state.error && q.state.data?.data.some((j) => ongoing(j.status))
        ? 2000
        : false,
  });
  if (id)
    return (
      <JobDetail
        id={id}
        back={() => setId(undefined)}
        backLabel="返回任务列表"
      />
    );
  const total = list.data?.meta?.total ?? 0;
  return (
    <section className="panel directory">
      <form
        className="filter"
        onSubmit={(e) => {
          e.preventDefault();
          const rid = value(new FormData(e.currentTarget), "rid").trim();
          if (page === 1 && rid === requestId) void list.refetch();
          setRequestId(rid);
          setPage(1);
        }}
      >
        <h2>{memberId ? "成员调额历史" : "调额任务"}</h2>
        <input
          name="rid"
          defaultValue={requestId}
          aria-label="请求 ID"
          placeholder="本地或上游请求 ID"
          maxLength={128}
          type="search"
        />
        <button>
          <Search />
          查询
        </button>
        <span>共 {total} 项</span>
      </form>
      <Feedback error={list.error} />
      {list.isPending ? (
        <p>正在读取任务…</p>
      ) : (
        list.isSuccess &&
        (!total ? (
          <p>暂无调额记录</p>
        ) : (
          <div className="overflow-x-auto">
            <table aria-label="调额任务">
              <thead>
                <tr>
                  <th>任务 / 确认时间</th>
                  <th>发起人</th>
                  <th>调整原因</th>
                  <th>目标限额</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {list.data.data.map((j) => (
                  <tr key={j.operationId}>
                    <td>
                      <button onClick={() => setId(j.operationId)}>
                        任务 #{j.operationId}
                      </button>
                      <small>{time(j.confirmedAt, true)}</small>
                    </td>
                    <td>{j.actorName}</td>
                    <td className="max-w-64 !whitespace-normal break-all">
                      {j.reason}
                    </td>
                    <td>{limit(j.limitType, j.newLimit)}</td>
                    <td>
                      <span
                        className={
                          j.status === "needs_review"
                            ? "badge pending_activation"
                            : "badge"
                        }
                      >
                        {statuses[j.status]}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))
      )}
      <footer>
        <button disabled={page === 1} onClick={() => setPage(page - 1)}>
          上一页
        </button>
        第 {page} 页
        <button disabled={page * 20 >= total} onClick={() => setPage(page + 1)}>
          下一页
        </button>
      </footer>
    </section>
  );
}

export function MemberQuota({
  id,
  history,
  back,
}: {
  id: number;
  history: boolean;
  back: () => void;
}) {
  const query = useQuery({
    queryKey: ["member-quota", id],
    queryFn: () => api.currentQuota(id),
  });
  const data = query.isSuccess ? query.data.data : undefined;
  return (
    <>
      <div className="toolbar mt-4">
        <button onClick={back}>
          <ArrowLeft />
          返回成员目录
        </button>
        <button
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshCw />
          重读当前限额
        </button>
      </div>
      <Feedback error={query.error} />
      {data && (
        <section className="panel">
          <h2>
            {data.name} · {data.departmentName ?? "待分配"}
          </h2>
          <small>{data.userId}</small>
          <p>
            当前限额 · {limit(data.limitKind, data.currentLimit)}
            {data.currentLimit && " Credits"}
          </p>
          {data.observedAt && (
            <small>
              限额观测时间 {time(data.observedAt, true)}（北京时间）
            </small>
          )}
        </section>
      )}
      {history && <QuotaJobs memberId={id} />}
    </>
  );
}
