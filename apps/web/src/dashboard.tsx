import { useEffect, useId, useRef, useState } from "react";
import { skipToken, useQuery } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowUpRight,
  BarChart3,
  ChevronRight,
  CircleGauge,
  RefreshCw,
  Trophy,
  UserRoundCheck,
  Users,
  X,
  Zap,
} from "lucide-react";
import type { ApiError, Schema } from "./api/accounts";
import * as api from "./api/usage";
import { Feedback } from "./feedback";
import { barWidth, credits, time } from "./usage-format";

function Metrics({ summary }: { summary: Schema["UsageSummary"] }) {
  const metrics = [
    {
      label: "总用量",
      value: credits(summary.totalUsed),
      icon: Zap,
      unit: "Credits",
    },
    { label: "纳入人数", value: summary.memberCount, icon: Users, unit: "人" },
    {
      label: "有消耗人数",
      value: summary.activeCount,
      icon: UserRoundCheck,
      unit: "人",
    },
    {
      label: "人均用量",
      value: credits(summary.averageUsed),
      icon: CircleGauge,
      unit: "Credits",
    },
  ];
  return (
    <dl className="usage-metrics">
      {metrics.map(({ label, value, icon: Icon, unit }) => (
        <div key={label}>
          <dt>
            <Icon />
            {label}
          </dt>
          <dd>
            {value} <span>{unit}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Comparison({
  groups,
  select,
}: {
  groups: Schema["DepartmentUsage"][];
  select: (group: Schema["DepartmentUsage"]) => void;
}) {
  return (
    <section className="panel directory">
      <h2 className="flex items-center gap-2 px-5 py-4">
        <BarChart3 />
        研发处比较
      </h2>
      <div className="overflow-x-auto">
        <table aria-label="研发处比较">
          <thead>
            <tr>
              <th>研发处</th>
              <th>总用量（Credits）</th>
              <th>纳入人数</th>
              <th>有消耗人数</th>
              <th>人均用量</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.departmentId ?? "unassigned"}>
                <td>
                  <button onClick={() => select(g)}>
                    {g.departmentName ?? "待分配"}
                    <ChevronRight />
                  </button>
                </td>
                <td>
                  <div className="flex items-center gap-3 tabular-nums">
                    <div
                      className="h-2 w-32 rounded-full bg-slate-100 lg:w-44"
                      aria-hidden
                    >
                      <div
                        className="h-full rounded-full bg-brand"
                        style={{
                          width: barWidth(g.totalUsed, groups[0]!.totalUsed),
                        }}
                      />
                    </div>
                    {credits(g.totalUsed)}
                  </div>
                </td>
                <td>{g.memberCount}</td>
                <td>{g.activeCount}</td>
                <td>{credits(g.averageUsed)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function DetailDialog({
  detail,
  isCurrentCycle,
  error,
  onClose,
  reload,
  id,
}: {
  detail?: Schema["MemberDetail"];
  isCurrentCycle: boolean;
  error: unknown;
  onClose: () => void;
  reload: () => void;
  id: number;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} aria-label="成员用量详情" onCancel={onClose}>
      <div className="toolbar">
        <h2>成员用量详情</h2>
        <button aria-label="关闭" onClick={onClose}>
          <X />
        </button>
      </div>
      {error ? (
        <>
          <Feedback error={error} />
          <button className="mt-4" onClick={reload}>
            <RefreshCw />
            重试读取详情
          </button>
        </>
      ) : !detail ? (
        <p role="status">正在读取成员用量和当前限额…</p>
      ) : (
        <>
          <p>
            <strong>{detail.member.name}</strong> ·{" "}
            {detail.member.departmentName ?? "待分配"}
          </p>
          <small className="font-mono">{detail.member.userId}</small>
          <dl className="usage-detail">
            <div>
              <dt>查询 #{id} 用量</dt>
              <dd title={detail.member.totalUsed}>
                {credits(detail.member.totalUsed)} Credits
              </dd>
            </div>
            <div>
              <dt>当前限额</dt>
              <dd>
                {detail.limitKind === "limited"
                  ? `${detail.currentLimit} Credits`
                  : detail.limitKind === "unlimited"
                    ? "不限量"
                    : detail.limitKind === "departed"
                      ? "已离开"
                      : "未知"}
              </dd>
            </div>
            {isCurrentCycle &&
              detail.utilizationPercent != null &&
              detail.remaining != null && (
                <>
                  <div>
                    <dt>利用率</dt>
                    <dd>{detail.utilizationPercent}%</dd>
                  </div>
                  <div>
                    <dt>剩余量</dt>
                    <dd>{credits(detail.remaining)} Credits</dd>
                  </div>
                </>
              )}
          </dl>
          {detail.observedAt && (
            <small>
              限额观测时间 {time(detail.observedAt, true)}（北京时间）
            </small>
          )}
          {detail.limitKind === "unknown" && (
            <p>未能核实当前限额，查询用量保持不变。</p>
          )}
          {detail.limitKind !== "departed" && (
            <button className="mt-4" onClick={reload}>
              <RefreshCw />
              重读当前限额
            </button>
          )}
        </>
      )}
    </dialog>
  );
}

export function Dashboard({
  id,
  isCurrentCycle,
  enterprise,
  onSample,
  onDenied,
}: {
  id: number;
  isCurrentCycle: boolean;
  enterprise: boolean;
  onSample: (value?: string) => void;
  onDenied: (id: number, error: ApiError) => void;
}) {
  const [selection, setSelection] = useState<Schema["DepartmentUsage"]>();
  const [page, setPage] = useState(1);
  // 按看板实例隔离在途请求。同一成员每次打开也要独立读取限额。
  const view = useId();
  const opening = useRef(0);
  const [member, setMember] = useState<{ id: number; opening: number }>();
  // 弹窗和看板都可能已卸载，交给用量页按请求所属的查询 ID 处理拒绝。
  async function read<T>(request: Promise<T>) {
    try {
      return await request;
    } catch (error) {
      if (api.reportDenied(error)) onDenied(id, error);
      throw error;
    }
  }

  const ranking = useQuery({
    queryKey: [
      "usage-ranking",
      id,
      view,
      selection ? selection.departmentId : "all",
      page,
    ],
    queryFn: () => read(api.ranking(id, page, selection?.departmentId)),
  });
  const comparison = useQuery({
    queryKey: ["usage-comparison", id, view],
    queryFn: () => read(api.comparison(id)),
    enabled: enterprise && !selection,
  });
  const detail = useQuery({
    queryKey: ["usage-detail", id, view, member],
    queryFn:
      member === undefined ? skipToken : () => read(api.detail(id, member.id)),
    enabled: member !== undefined,
  });
  const error = ranking.error || comparison.error;
  const rankSample = ranking.data?.meta?.sampledAt;
  const comparisonSample = comparison.data?.meta?.sampledAt;
  const limitSample = detail.data?.meta?.sampledAt;
  useEffect(() => {
    onSample(rankSample);
    onSample(comparisonSample);
    onSample(limitSample);
  }, [onSample, rankSample, comparisonSample, limitSample]);
  function select(next?: Schema["DepartmentUsage"]) {
    setPage(1);
    setSelection(next);
  }
  if (error)
    return (
      <div>
        <Feedback error={error} />
        <button
          className="mt-3"
          onClick={() => {
            if (ranking.isError) void ranking.refetch();
            if (comparison.isError) void comparison.refetch();
          }}
        >
          <RefreshCw />
          重试读取看板
        </button>
      </div>
    );
  const result = ranking.data?.data;
  const groups = comparison.data?.data;
  if (!result || (enterprise && !selection && !groups))
    return <p role="status">正在读取看板…</p>;
  const { summary, members } = result;
  return (
    <section aria-label="用量看板">
      {selection && (
        <div className="toolbar mt-4">
          <h2>{selection.departmentName ?? "待分配"} · 用量概览</h2>
          <button onClick={() => select()}>
            <ArrowLeft />
            返回全部分组
          </button>
        </div>
      )}
      <Metrics summary={summary} />
      {enterprise && !selection && groups && groups.length > 0 && (
        <Comparison groups={groups} select={select} />
      )}
      {summary.memberCount > 0 && (
        <section className="panel directory">
          <div className="toolbar px-5 py-4">
            <h2 className="flex items-center gap-2">
              <Trophy />
              成员用量排行
            </h2>
            <span className="text-slate-500">
              共 {summary.memberCount} 人 · 用量从高到低
            </span>
          </div>
          <div className="overflow-x-auto">
            <table aria-label="成员用量排行">
              <thead>
                <tr>
                  <th>排名</th>
                  <th>成员 / UUID</th>
                  <th>查询时研发处</th>
                  <th>查询时状态</th>
                  <th className="text-right">用量（Credits）</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m, index) => (
                  <tr key={m.memberId}>
                    <td className="tabular-nums text-slate-500">
                      {(page - 1) * 20 + index + 1}
                    </td>
                    <td>
                      <button
                        onClick={() =>
                          setMember({
                            id: m.memberId,
                            opening: ++opening.current,
                          })
                        }
                      >
                        {m.name}
                        <ArrowUpRight />
                      </button>
                      <small>{m.userId}</small>
                    </td>
                    <td>{m.departmentName ?? "待分配"}</td>
                    <td>
                      {m.present ? "在册" : "已离开"}
                      {m.unknownJoinedAt && (
                        <span className="badge ml-2">加入日期未知</span>
                      )}
                    </td>
                    <td
                      className="text-right font-medium tabular-nums"
                      title={m.totalUsed}
                    >
                      {credits(m.totalUsed)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {summary.memberCount > 20 && (
            <footer>
              <button disabled={page === 1} onClick={() => setPage(page - 1)}>
                上一页
              </button>
              第 {page} 页
              <button
                disabled={page * 20 >= summary.memberCount}
                onClick={() => setPage(page + 1)}
              >
                下一页
              </button>
            </footer>
          )}
        </section>
      )}
      {member !== undefined && (
        <DetailDialog
          id={id}
          isCurrentCycle={isCurrentCycle}
          detail={detail.isFetching ? undefined : detail.data?.data}
          error={detail.error}
          onClose={() => setMember(undefined)}
          reload={() => void detail.refetch()}
        />
      )}
    </section>
  );
}
