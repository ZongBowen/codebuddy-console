import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ArrowRightLeft,
  Pencil,
  Plus,
  RotateCw,
  Search,
  X,
} from "lucide-react";
import { ApiError, type Member } from "./api/accounts";
import * as api from "./api/departments";
import { Feedback, useAction, value } from "./feedback";

type Editor =
  | { mode: "创建研发处" }
  | { mode: "重命名" | "归档"; department: api.Department };

function EditDepartment({
  editor,
  close,
  done,
}: {
  editor: Editor;
  close: () => void;
  done: (message: string) => void;
}) {
  const action = useAction();
  const archive = editor.mode === "归档";
  return (
    <dialog
      aria-label={editor.mode}
      ref={(el) => {
        if (el && !el.open) el.showModal();
      }}
      onCancel={(e) => {
        e.preventDefault();
        if (!action.busy) close();
      }}
    >
      <div className="toolbar">
        <h2>{editor.mode}</h2>
        <button aria-label="关闭" onClick={close} disabled={action.busy}>
          <X />
        </button>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const name = value(new FormData(e.currentTarget), "name").trim();
          action.run(async () => {
            if (editor.mode === "创建研发处") await api.create({ name });
            else
              await api.update(
                editor.department.id,
                archive ? { action: "archive" } : { name },
              );
            done(editor.mode + "成功。");
          });
        }}
      >
        {archive ? (
          <p>
            归档“{editor.department.name}
            ”后，不能再改名或调入成员。历史归属会保留。
          </p>
        ) : (
          <label>
            研发处名称
            <input
              name="name"
              required
              maxLength={80}
              defaultValue={
                editor.mode === "重命名" ? editor.department.name : ""
              }
            />
          </label>
        )}
        <Feedback error={action.error} />
        <button
          className={archive ? "danger" : "primary"}
          disabled={action.busy}
        >
          {archive ? "确认归档" : "保存"}
        </button>
      </form>
    </dialog>
  );
}

function Preview({
  members,
  departments,
  replace,
  close,
  done,
}: {
  members: Member[];
  departments: api.Department[];
  replace: (next: Member[]) => void;
  close: () => void;
  done: (message: string) => void;
}) {
  const [choice, setChoice] = useState("");
  const [reason, setReason] = useState("");
  const [stale, setStale] = useState<number[]>([]);
  const [refreshed, setRefreshed] = useState(false);
  const action = useAction();
  const queries = useQueryClient();
  const target = departments.find((d) => String(d.id) === choice);
  const departmentId = choice === "out" ? null : target?.id;
  const changes = members.filter((m) => m.departmentId !== departmentId);
  const demotions = changes.filter(
    (m) =>
      departmentId !== undefined &&
      m.departmentId !== null &&
      m.isDepartmentAdmin,
  );
  const unavailable = members.some((m) => !m.present);
  function refresh() {
    action.run(async () => {
      const latest = await api.directory();
      const byId = new Map(latest.data.map((m) => [m.id, m]));
      await queries.invalidateQueries();
      replace(members.map((m) => byId.get(m.id) ?? { ...m, present: false }));
      setStale([]);
      setRefreshed(true);
    });
  }
  return (
    <dialog
      aria-label="调处预览"
      ref={(el) => {
        if (el && !el.open) el.showModal();
      }}
      onCancel={(e) => {
        e.preventDefault();
        if (!action.busy) close();
      }}
    >
      <div className="toolbar">
        <h2>调处预览</h2>
        <button aria-label="关闭" onClick={close} disabled={action.busy}>
          <X />
        </button>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (departmentId === undefined || stale.length || unavailable) return;
          action.run(async () => {
            try {
              const result = await api.assign({
                members: members.map((m) => ({
                  memberId: m.id,
                  version: m.version,
                })),
                departmentId,
                expectedDemotions: demotions.map((m) => m.id),
                reason,
              });
              done(
                "已更新 " + String(result.data.changedCount) + " 人的归属。",
              );
            } catch (error) {
              if (error instanceof ApiError && error.memberIds.length) {
                setStale(error.memberIds);
                setRefreshed(false);
              }
              throw error;
            }
          });
        }}
      >
        <label>
          目标研发处
          <select
            required
            value={choice}
            onChange={(e) => setChoice(e.target.value)}
          >
            <option value="">选择目标研发处</option>
            {departments.map((d) => (
              <option value={d.id} key={d.id}>
                {d.name}
              </option>
            ))}
            <option value="out">移出，转为待分配</option>
          </select>
        </label>
        <div>
          <b>
            已选 {members.length} 人
            {departmentId !== undefined &&
              "，将变更 " + String(changes.length) + " 人"}
          </b>
          {demotions.length > 0 && (
            <p className="warning">
              其中 {demotions.length}{" "}
              名管理员将降为普通成员，原会话和未使用的链接将失效。
            </p>
          )}
          <ul className="mt-2 max-h-48 divide-y divide-slate-100 overflow-auto">
            {members.map((m) => (
              <li key={m.id} className="py-2">
                <div className="toolbar">
                  <span>
                    {m.name} · {m.departmentName ?? "待分配"}
                  </span>
                  {demotions.includes(m) && (
                    <strong className="text-red-700">将撤销管理员权限</strong>
                  )}
                  {stale.includes(m.id) && (
                    <strong className="text-red-700">有冲突</strong>
                  )}
                  {!m.present && (
                    <strong className="text-red-700">已离开</strong>
                  )}
                  <button
                    type="button"
                    aria-label={"取消选择 " + m.userId}
                    disabled={action.busy}
                    onClick={() => {
                      replace(members.filter((other) => other.id !== m.id));
                      if (members.length === 1) close();
                    }}
                  >
                    <X />
                  </button>
                </div>
                <small>{m.userId}</small>
              </li>
            ))}
          </ul>
        </div>
        <label>
          调处原因
          <input
            required
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        <Feedback error={action.error} />
        {refreshed && (
          <p role="status">
            {unavailable
              ? "请取消选择已离开成员。"
              : "已刷新，请重新核对成员和归属。"}
          </p>
        )}
        {stale.length > 0 && (
          <button type="button" disabled={action.busy} onClick={refresh}>
            <RotateCw />
            刷新并复核
          </button>
        )}
        <button
          className="primary"
          disabled={
            action.busy ||
            stale.length > 0 ||
            unavailable ||
            departmentId === undefined ||
            changes.length === 0 ||
            !reason.trim()
          }
        >
          确认调处
        </button>
      </form>
    </dialog>
  );
}

export function Departments({
  onSample,
}: {
  onSample: (time?: string) => void;
}) {
  const queries = useQueryClient();
  const [group, setGroup] = useState<api.Group>("all");
  const [page, setPage] = useState(1);
  const [term, setTerm] = useState("");
  const [selected, setSelected] = useState<Member[]>([]);
  const [editor, setEditor] = useState<Editor>();
  const [preview, setPreview] = useState(false);
  const [notice, setNotice] = useState("");
  const groups = useQuery({
    queryKey: ["departments"],
    queryFn: api.departments,
  });
  const departments = groups.data?.data ?? [];
  const active = departments.find((d) => d.id === group);
  const roster = useQuery({
    queryKey: ["members", "roster", group, page, term],
    queryFn: () => api.roster(group, page, term),
  });
  const total = roster.data?.meta?.total ?? 0;
  const sample = roster.data?.meta?.sampledAt;
  useEffect(() => onSample(sample), [sample, onSample]);

  function selectGroup(key: api.Group) {
    setGroup(key);
    setPage(1);
    setNotice("");
  }
  function saved(message: string) {
    if (editor?.mode === "归档") selectGroup("all");
    setEditor(undefined);
    if (preview) {
      setSelected([]);
      setPreview(false);
      setPage(1);
    }
    setNotice(message);
    void queries.invalidateQueries();
  }
  const item = (id: api.Group, name: string, count?: number) => (
    <button
      key={id}
      aria-pressed={group === id}
      onClick={() => selectGroup(id)}
    >
      <span className="truncate">{name}</span>
      {count !== undefined && <span className="tabular-nums">{count}</span>}
    </button>
  );
  return (
    <>
      {notice && (
        <p role="status" className="info">
          {notice}
        </p>
      )}
      <Feedback error={roster.error ?? groups.error} />
      <div className="grid items-start gap-x-5 lg:grid-cols-[14rem_minmax(0,1fr)]">
        <aside className="panel groups">
          <button
            className="primary"
            onClick={() => setEditor({ mode: "创建研发处" })}
          >
            <Plus />
            创建研发处
          </button>
          {item("all", "全部在册")}
          {item(
            "unassigned",
            "待分配",
            groups.data?.meta.unassignedCount ?? undefined,
          )}
          <hr className="my-2 border-slate-100" />
          {departments.map((d) => item(d.id, d.name, d.memberCount))}
          {groups.isSuccess && !departments.length && (
            <small>尚未创建研发处</small>
          )}
        </aside>
        <section className="panel directory min-w-0">
          <div className="toolbar px-5 pt-5">
            <h2 className="break-all">
              {group === "all"
                ? "全部在册"
                : group === "unassigned"
                  ? "待分配"
                  : (active?.name ?? "研发处名单")}
            </h2>
            <div className="actions">
              {active && (
                <>
                  <button
                    onClick={() =>
                      setEditor({ mode: "重命名", department: active })
                    }
                  >
                    <Pencil />
                    重命名
                  </button>
                  <button
                    onClick={() =>
                      setEditor({ mode: "归档", department: active })
                    }
                  >
                    <Archive />
                    归档
                  </button>
                </>
              )}
              <button
                aria-label="刷新名单"
                onClick={() => void queries.invalidateQueries()}
              >
                <RotateCw />
              </button>
            </div>
          </div>
          <form
            className="filter"
            onSubmit={(e) => {
              e.preventDefault();
              setTerm(value(new FormData(e.currentTarget), "q").trim());
              setPage(1);
            }}
          >
            <input
              type="search"
              name="q"
              aria-label="姓名或 UUID"
              placeholder="搜索姓名或 UUID"
            />
            <button>
              <Search />
              搜索
            </button>
            <span>共 {total} 人</span>
          </form>
          <div className="toolbar border-t border-slate-100 px-5 py-3">
            <div className="actions">
              已选 {selected.length} 人
              {!!selected.length && (
                <button className="plain" onClick={() => setSelected([])}>
                  清空选择
                </button>
              )}
            </div>
            <button
              className="primary"
              disabled={!selected.length}
              onClick={() => setPreview(true)}
            >
              <ArrowRightLeft />
              分配 / 调处
            </button>
          </div>
          <div className="overflow-x-auto">
            <table>
              <thead>
                <tr>
                  <th>选择</th>
                  <th>成员 / UUID</th>
                  <th>当前研发处</th>
                  <th>上游状态</th>
                </tr>
              </thead>
              <tbody>
                {roster.data?.data.map((m) => (
                  <tr key={m.id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={"选择 " + m.userId}
                        checked={selected.some((p) => p.id === m.id)}
                        onChange={(e) =>
                          setSelected(
                            e.target.checked
                              ? [...selected, m]
                              : selected.filter((p) => p.id !== m.id),
                          )
                        }
                      />
                    </td>
                    <td>
                      <b>{m.name}</b>
                      <small>{m.userId}</small>
                    </td>
                    <td>{m.departmentName ?? "待分配"}</td>
                    <td>{m.enabled ? "已启用" : "已禁用"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {roster.isPending ? (
            <p>正在加载…</p>
          ) : (
            !roster.error &&
            !roster.data?.data.length && <p>没有匹配的在册成员</p>
          )}
          <footer>
            <button disabled={page === 1} onClick={() => setPage(page - 1)}>
              上一页
            </button>
            第 {page} 页
            <button
              disabled={page * 20 >= total}
              onClick={() => setPage(page + 1)}
            >
              下一页
            </button>
          </footer>
        </section>
      </div>
      {editor && (
        <EditDepartment
          editor={editor}
          close={() => setEditor(undefined)}
          done={saved}
        />
      )}
      {preview && (
        <Preview
          members={selected}
          replace={setSelected}
          departments={departments}
          close={() => setPreview(false)}
          done={saved}
        />
      )}
    </>
  );
}
