import {
  useCallback,
  useEffect,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import {
  Building2,
  CalendarRange,
  ClipboardList,
  Gauge,
  CodeXml,
  UserRound,
  Users,
  ShieldCheck,
  LogOut,
  Cable,
  RotateCw,
  Search,
  CircleCheck,
  CircleAlert,
  Clock,
  X,
  Copy,
} from "lucide-react";
import * as api from "./api/accounts";
import { Feedback, useAction, value } from "./feedback";
import { Departments } from "./departments";
import { Integration } from "./integration";
import { Usage } from "./usage";
import { MemberQuota, QuotaJobs } from "./quota-results";
import { Quotas } from "./quotas";

const queries = new QueryClient({
  defaultOptions: { queries: { retry: false, gcTime: 0 } },
});
const roles = { admin: "管理员", super_admin: "超级管理员" };
const states = {
  active: "已激活",
  pending_activation: "待激活",
  disabled: "已停用",
};

function readFragment() {
  if (!location.hash) return;
  const fragment = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  for (const purpose of ["activation", "reset"] as const) {
    const token = fragment.get(purpose);
    if (token) return { purpose, token };
  }
}

function Password({ kind = "new" }: { kind?: "login" | "current" | "new" }) {
  const label = { login: "密码", current: "当前密码", new: "新密码" }[kind];
  // HTML pattern 按 Unicode 码点匹配。maxLength 按 UTF-16 码元截断，可能丢失合法密码的末尾。
  return (
    <label>
      {label}
      <input
        type="password"
        name={kind === "current" ? "currentPassword" : "password"}
        required
        autoComplete={kind === "new" ? "new-password" : "current-password"}
        pattern={kind === "new" ? "[\\s\\S]{12,256}" : "[\\s\\S]{1,256}"}
        title={kind === "new" ? "请输入 12 至 256 个字符" : "最多 256 个字符"}
        placeholder={kind === "new" ? "至少 12 个字符" : `输入${label}`}
      />
    </label>
  );
}

function Session() {
  const [link, setLink] = useState(readFragment);
  const [account, setAccount] = useState<api.Profile>();
  const [email, setEmail] = useState("");
  const [forgot, setForgot] = useState(false);
  const [notice, setNotice] = useState("");
  const [ready, setReady] = useState(false);
  const [initError, setInitError] = useState<unknown>();
  const action = useAction();

  function signOut(message: string) {
    queries.clear();
    setAccount(undefined);
    setInitError(undefined);
    setReady(true);
    setLink(undefined);
    setForgot(false);
    setEmail("");
    setNotice(message);
  }
  useEffect(() => {
    document.title = "账户 · CodeBuddy 内部控制台";
    function expire() {
      signOut("身份已变化，请重新登录。");
    }
    function changed() {
      // 另一个标签页可能已换了登录账户。核对新身份后由用户重新发起操作。
      if (link) return;
      queries.clear();
      setAccount(undefined);
      setNotice("会话已变化，请核对当前账户后重新操作。");
      void load();
    }
    function recheck(e: PageTransitionEvent) {
      if (e.persisted) location.reload();
    }
    function followLink() {
      if (location.hash) location.reload();
    }
    window.addEventListener("hashchange", followLink);
    window.addEventListener("session-invalid", expire);
    window.addEventListener("session-changed", changed);
    window.addEventListener("pageshow", recheck);
    return () => {
      window.removeEventListener("hashchange", followLink);
      window.removeEventListener("session-invalid", expire);
      window.removeEventListener("session-changed", changed);
      window.removeEventListener("pageshow", recheck);
    };
  }, [link]);
  async function identify() {
    try {
      setAccount((await api.me()).data);
    } catch (e) {
      if (e instanceof api.ApiError && e.code === "UNAUTHORIZED") setNotice("");
      else setInitError(e);
    }
  }
  async function load() {
    setReady(false);
    setInitError(undefined);
    setEmail("");
    try {
      await api.prepare();
      if (link) {
        const binding = (await api.preview(link)).data.email;
        if (!binding) throw new Error("未取得绑定邮箱");
        setEmail(binding);
      } else await identify();
    } catch (e) {
      setInitError(e);
    } finally {
      setReady(true);
    }
  }
  useEffect(() => {
    void load();
  }, []);

  if (account)
    return (
      <Workspace
        key={account.id}
        profile={account}
        signOut={signOut}
        initialNotice={notice}
      />
    );
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!ready || initError || (link && !email)) return;
    const data = new FormData(e.currentTarget);
    action.run(async () => {
      setNotice("");
      await api.prepare();
      const password = value(data, "password");
      if (link) {
        const result = await api.consume(link.purpose, {
          token: link.token,
          password,
        });
        signOut(result.data.message);
      } else if (forgot) {
        setNotice((await api.forgot({ email })).data.message);
      } else {
        await api.login({ email, password });
        await identify();
      }
    });
  }
  const title = link
    ? link.purpose === "activation"
      ? "激活账户"
      : "重置密码"
    : forgot
      ? "忘记密码"
      : "登录控制台";
  return (
    <main className="gateway">
      <section className="panel">
        <div className="brand">
          <CodeXml /> CodeBuddy <span>内部控制台</span>
        </div>
        <h1>{title}</h1>
        {initError ? (
          <>
            <Feedback error={initError} />
            <Feedback error={action.error} />
            <button disabled={action.busy} onClick={() => void load()}>
              重新检查
            </button>{" "}
            {link ? (
              <a href="/login">返回登录</a>
            ) : (
              <button
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    await api.prepare();
                    signOut((await api.logout()).data.message);
                  })
                }
              >
                退出登录
              </button>
            )}
          </>
        ) : !ready ? (
          <p>正在检查会话…</p>
        ) : (
          <form key={title} onSubmit={submit}>
            <label>
              登录邮箱
              <input
                type="text"
                inputMode="email"
                name="email"
                required
                maxLength={320}
                readOnly={!!link}
                autoComplete="username"
                placeholder="输入已绑定的邮箱"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            {link ? (
              <>
                <Password />
                <small>设置成功后，此浏览器的当前登录会话将退出。</small>
              </>
            ) : (
              !forgot && <Password kind="login" />
            )}
            {notice && (
              <p className="info" role="status">
                {notice}
              </p>
            )}
            <Feedback error={action.error} />
            <button className="primary" disabled={action.busy}>
              {link ? "设置密码" : forgot ? "查看重置方式" : "登录"}
            </button>
            {!link && (
              <button
                className="plain"
                type="button"
                onClick={() => {
                  setForgot(!forgot);
                  setNotice("");
                }}
              >
                {forgot ? "返回登录" : "忘记密码"}
              </button>
            )}
          </form>
        )}
      </section>
      <a href="/">服务状态</a>
    </main>
  );
}

type WorkspaceProps = {
  profile: api.Profile;
  signOut: (message: string) => void;
  initialNotice?: string;
};
const pages = {
  members: "成员目录",
  departments: "研发处",
  usage: "用量查询",
  quotas: "额度调整",
  jobs: "任务与审计",
  accounts: "账户管理",
  integration: "接入状态",
  profile: "个人设置",
};
type Page = keyof typeof pages;

function Workspace({ profile, signOut, initialNotice }: WorkspaceProps) {
  const [selectedPage, setPage] = useState<Page>("members");
  const [sampledAt, setSampledAt] = useState(profile.sampledAt);
  const reportSample = useCallback((sample?: string) => {
    if (!sample) return;
    // 多个页面请求可能先后完成，迟到的响应不能把最近同步时间退回去。
    setSampledAt((previous) =>
      Date.parse(previous) > Date.parse(sample) ? previous : sample,
    );
  }, []);
  const [notice, setNotice] = useState(initialNotice ?? "");
  const action = useAction();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: api.me,
    initialData: { data: profile, requestId: "" },
  });
  const user = me.data.data;
  const canDiagnose = user.capabilities.includes("P7");
  const canManage = user.capabilities.includes("P4");
  const canRead = user.capabilities.includes("P3");
  const canQuery = user.capabilities.includes("P2");
  const canAudit = user.capabilities.includes("P6");
  const canAdjust = user.capabilities.includes("P5");
  const page =
    !canRead ||
    (selectedPage === "integration" && !canDiagnose) ||
    (selectedPage === "usage" && !canQuery) ||
    (selectedPage === "jobs" && !canAudit) ||
    (selectedPage === "quotas" && !canAdjust) ||
    (selectedPage === "departments" && !user.canManageDepartments) ||
    (selectedPage === "accounts" && !canManage)
      ? "profile"
      : selectedPage;
  const expired =
    me.error instanceof api.ApiError && me.error.code === "UNAUTHORIZED";
  const identityChanged =
    user.id !== profile.id || user.version !== profile.version;
  useEffect(() => {
    if (expired) signOut("身份已变化，请重新登录。");
    else if (identityChanged)
      window.dispatchEvent(new Event("session-changed"));
  }, [expired, identityChanged, signOut]);
  if (expired || identityChanged) return null;
  const syncTime =
    Date.parse(user.sampledAt) > Date.parse(sampledAt)
      ? user.sampledAt
      : sampledAt;
  function go(next: Page) {
    setNotice("");
    setPage(next);
  }
  const nav = (key: Page, icon: ReactNode) => (
    <button
      aria-current={page === key ? "page" : undefined}
      onClick={() => go(key)}
    >
      {icon}
      {pages[key]}
    </button>
  );
  return (
    <>
      <header>
        <div className="brand">
          <CodeXml />
          CodeBuddy
        </div>
        <span>
          {user.enterpriseId} /{" "}
          {user.scope === "enterprise"
            ? "全企业"
            : (user.departmentName ?? "仅限本人")}
        </span>
        <span className="ml-auto">
          最近同步
          {new Date(syncTime).toLocaleString("zh-CN", { hour12: false })}
        </span>
        <button
          onClick={() =>
            action.run(async () => signOut((await api.logout()).data.message))
          }
          disabled={action.busy}
        >
          <LogOut />
          退出登录
        </button>
      </header>
      <div className="layout">
        <nav>
          {canRead && nav("members", <Users />)}
          {canQuery && nav("usage", <CalendarRange />)}
          {canAdjust && nav("quotas", <Gauge />)}
          {canAudit && nav("jobs", <ClipboardList />)}
          {user.canManageDepartments && nav("departments", <Building2 />)}
          {canManage && nav("accounts", <ShieldCheck />)}
          {canDiagnose && nav("integration", <Cable />)}
          {nav("profile", <UserRound />)}
          <div className="who">
            <b>{user.name}</b>
            <small>{roles[user.role]}</small>
          </div>
        </nav>
        <main className="work">
          <div className="toolbar">
            <h1>{pages[page]}</h1>
            {page === "members" && user.canManageDepartments && (
              <button
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    setNotice("");
                    await api.sync();
                    await queries.invalidateQueries();
                    setNotice("成员目录已同步。");
                  })
                }
              >
                <RotateCw />
                {action.busy ? "正在同步" : "同步成员"}
              </button>
            )}
          </div>
          <Feedback error={action.error || me.error} />
          {user.scope === "none" && (
            <p className="info">
              尚未分配研发处，暂时仅可使用个人设置。请联系超级管理员。
            </p>
          )}
          {notice && (
            <p className="info" role="status">
              {notice}
            </p>
          )}
          {page === "profile" ? (
            <Personal profile={user} signOut={signOut} />
          ) : page === "integration" ? (
            <Integration onSample={reportSample} />
          ) : page === "usage" ? (
            <Usage profile={user} onSample={reportSample} />
          ) : page === "jobs" ? (
            <QuotaJobs />
          ) : page === "quotas" ? (
            <Quotas onSample={reportSample} />
          ) : page === "departments" ? (
            <Departments onSample={reportSample} />
          ) : page === "members" || canManage ? (
            <Directory
              key={page}
              page={page}
              manage={canManage}
              canAudit={canAudit}
              onSample={reportSample}
              done={(message) => {
                setPage("accounts");
                setNotice(message);
                void queries.invalidateQueries();
              }}
            />
          ) : null}
        </main>
      </div>
    </>
  );
}

function Personal({ profile, signOut }: WorkspaceProps) {
  const action = useAction();
  return (
    <div className="panel max-w-xl">
      <h2>
        {profile.name} {roles[profile.role]}
      </h2>
      <p>{profile.email}</p>
      <small>UUID {profile.userId}</small>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const data = new FormData(e.currentTarget);
          action.run(async () =>
            signOut(
              (
                await api.changePassword({
                  currentPassword: value(data, "currentPassword"),
                  password: value(data, "password"),
                })
              ).data.message,
            ),
          );
        }}
      >
        <Password kind="current" />
        <Password />
        <Feedback error={action.error} />
        <button disabled={action.busy} className="primary">
          修改密码
        </button>
      </form>
    </div>
  );
}

type Selection = {
  person: api.Member | api.Account;
  mode: "open" | "edit" | "deliver";
};
function Directory({
  page,
  manage,
  canAudit,
  onSample,
  done,
}: {
  page: "members" | "accounts";
  onSample: (sample?: string) => void;
  manage: boolean;
  canAudit: boolean;
  done: (msg: string) => void;
}) {
  const [term, setTerm] = useState("");
  const [index, setIndex] = useState(1);
  const [memberId, setMemberId] = useState<number>();
  const [selection, setSelection] = useState<Selection>();
  const list = useQuery({
    queryKey: [page, term, index],
    queryFn: async () =>
      page === "members"
        ? await api.members(index, term)
        : await api.accounts(index, term),
  });
  const sample = list.data?.meta?.sampledAt;
  useEffect(() => onSample(sample), [sample, onSample]);
  if (memberId)
    return (
      <MemberQuota
        id={memberId}
        history={canAudit}
        back={() => setMemberId(undefined)}
      />
    );
  const total = list.data?.meta?.total ?? 0;
  const label = page === "members" ? "姓名或 UUID" : "登录邮箱";
  return (
    <section className="panel directory">
      <form
        className="filter"
        onSubmit={(e) => {
          e.preventDefault();
          const query = value(new FormData(e.currentTarget), "q").trim();
          if (query === term && index === 1) void list.refetch();
          setTerm(query);
          setIndex(1);
        }}
      >
        <input
          name="q"
          defaultValue={term}
          aria-label={label}
          placeholder={"搜索" + label}
          type="search"
        />
        <button>
          <Search />
          搜索
        </button>
        <span>共 {total} 人</span>
      </form>
      <Feedback error={list.error} />
      {list.error && <button onClick={() => void list.refetch()}>重试</button>}
      <div className="overflow-x-auto">
        <table>
          <thead>
            <tr>
              <th>成员 / UUID</th>
              {page === "members" ? (
                <>
                  <th>研发处</th>
                  <th>上游状态</th>
                  {manage && <th>本地账户</th>}
                </>
              ) : (
                <>
                  <th>登录邮箱</th>
                  <th>角色</th>
                  <th>账户状态</th>
                </>
              )}
              {manage && <th>操作</th>}
            </tr>
          </thead>
          <tbody>
            {list.data?.data.map((p) => (
              <tr key={p.id}>
                <td>
                  {page === "members" ? (
                    <button onClick={() => setMemberId(p.id)}>{p.name}</button>
                  ) : (
                    <b>{p.name}</b>
                  )}
                  <small>{p.userId}</small>
                </td>
                {"email" in p ? (
                  <>
                    <td>{p.email}</td>
                    <td>{p.role ? roles[p.role] : "普通成员（已撤权）"}</td>
                    <td>
                      <span className={"badge " + p.status}>
                        {p.status === "active" ? (
                          <CircleCheck />
                        ) : p.status === "disabled" ? (
                          <CircleAlert />
                        ) : (
                          <Clock />
                        )}
                        {states[p.status]}
                      </span>
                    </td>
                    <td>
                      {p.eligible ? (
                        <div className="actions">
                          <button
                            onClick={() =>
                              setSelection({ person: p, mode: "edit" })
                            }
                          >
                            管理
                          </button>
                          {p.status !== "disabled" && (
                            <button
                              onClick={() =>
                                setSelection({ person: p, mode: "deliver" })
                              }
                            >
                              {p.status === "active"
                                ? "交付重置链接"
                                : "交付激活链接"}
                            </button>
                          )}
                        </div>
                      ) : (
                        "已失去资格"
                      )}
                    </td>
                  </>
                ) : (
                  <>
                    <td>{p.departmentName ?? (p.present ? "待分配" : "—")}</td>
                    <td>
                      {!p.present ? "已离开" : p.enabled ? "已启用" : "已禁用"}
                    </td>
                    {manage && <td>{p.hasAccount ? "已开通" : "未开通"}</td>}
                    {manage && (
                      <td>
                        {p.present && p.enabled && !p.hasAccount ? (
                          <button
                            onClick={() =>
                              setSelection({ person: p, mode: "open" })
                            }
                          >
                            开通账户
                          </button>
                        ) : (
                          "—"
                        )}
                      </td>
                    )}
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {list.isPending ? (
        <p>正在加载…</p>
      ) : (
        !list.error && !list.data?.data.length && <p>没有匹配的记录</p>
      )}
      <footer>
        <button disabled={index === 1} onClick={() => setIndex(index - 1)}>
          上一页
        </button>
        第 {index} 页
        <button
          disabled={index * 20 >= total}
          onClick={() => setIndex(index + 1)}
        >
          下一页
        </button>
      </footer>
      {selection && (
        <Manage
          {...selection}
          close={() => setSelection(undefined)}
          done={(msg) => {
            setSelection(undefined);
            done(msg);
          }}
        />
      )}
    </section>
  );
}

function Manage({
  person,
  mode,
  close,
  done,
}: Selection & { close: () => void; done: (msg: string) => void }) {
  const action = useAction();
  const [link, setLink] = useState("");
  const [copied, setCopied] = useState(false);
  const account = "email" in person ? person : undefined;
  const activation = account?.status === "pending_activation";
  const stale =
    action.error instanceof api.ApiError &&
    action.error.code === "ACCOUNT_CHANGED";
  useEffect(() => {
    if (stale) void queries.invalidateQueries({ queryKey: ["accounts"] });
  }, [stale]);
  const title =
    mode === "open"
      ? "开通账户"
      : mode === "deliver"
        ? activation
          ? "交付激活链接"
          : "交付重置链接"
        : "管理账户";
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const email = value(data, "email");
    const role =
      value(data, "role") === "super_admin" ? "super_admin" : "admin";
    action.run(async () => {
      if (!account) {
        await api.open({ memberId: person.id, email, role });
        done("账户已开通，请核对身份并交付激活链接。");
      } else if (mode === "deliver") {
        setLink(
          (await api.deliver(account, activation ? "activation" : "reset")).data
            .link,
        );
      } else if (account.role === null) {
        done(
          (
            await api.update(account.id, {
              action: "grant_admin",
              version: account.version,
              memberVersion: account.memberVersion,
            })
          ).data.message,
        );
      } else {
        const change: Parameters<typeof api.update>[1] = data.has("email")
          ? { email }
          : data.has("role")
            ? { role }
            : {
                action:
                  account.status === "disabled"
                    ? ("restore" as const)
                    : ("disable" as const),
              };
        done((await api.update(account.id, change)).data.message);
      }
    });
  }
  const emailField = (
    <label>
      {account ? "新登录邮箱" : "登录邮箱"}
      <input
        required
        type="text"
        inputMode="email"
        name="email"
        maxLength={320}
      />
    </label>
  );
  const roleField = (
    <label>
      管理角色
      <select name="role" defaultValue={account?.role ?? "admin"}>
        <option value="admin">管理员</option>
        <option value="super_admin">超级管理员</option>
      </select>
    </label>
  );
  return (
    <dialog
      ref={(el) => {
        if (el && !el.open) el.showModal();
      }}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        if (!action.busy) close();
      }}
    >
      <div className="toolbar">
        <h2>{title}</h2>
        <button aria-label="关闭" onClick={close} disabled={action.busy}>
          <X />
        </button>
      </div>
      <p>
        {person.name} {account?.email}
      </p>
      <small>{person.userId}</small>
      <fieldset disabled={action.busy || stale}>
        {!account ? (
          <form onSubmit={submit}>
            {emailField}
            {roleField}
            <button className="primary">确认开通</button>
          </form>
        ) : mode === "deliver" ? (
          link ? (
            <>
              <p>仅展示一次，请通过受控渠道交付本人。链接 24 小时内有效。</p>
              <textarea
                readOnly
                aria-label="一次性链接"
                value={link}
                onFocus={(e) => e.target.select()}
              />
              <button
                onClick={() =>
                  action.run(async () => {
                    await navigator.clipboard.writeText(link);
                    setCopied(true);
                  })
                }
              >
                <Copy />
                {copied ? "已复制" : "复制链接"}
              </button>
            </>
          ) : (
            <form onSubmit={submit}>
              <p>
                请先核对本人身份与登录邮箱。生成新链接后，之前的链接将失效。
              </p>
              <button className="primary">生成一次性链接</button>
            </form>
          )
        ) : account.role === null ? (
          <form onSubmit={submit}>
            <p>
              当前归属：{account.departmentName ?? "待分配"}（成员版本{" "}
              {account.memberVersion}）
            </p>
            <p>
              该成员调离原处时已失去管理权限。请核对身份和当前归属，重新授权后须交付激活链接。
            </p>
            <button className="primary">重新授予管理员</button>
          </form>
        ) : account.status === "disabled" ? (
          <form onSubmit={submit}>
            <p>请复核成员与邮箱。恢复后须重新激活。</p>
            <button className="primary">复核并恢复</button>
          </form>
        ) : (
          <>
            <p>以下操作将使原会话和链接失效。换绑邮箱后须重新激活。</p>
            <form onSubmit={submit}>
              {emailField}
              <button>换绑邮箱</button>
            </form>
            <form onSubmit={submit}>
              {roleField}
              <button>保存角色</button>
            </form>
            <form onSubmit={submit}>
              <button className="danger">停用账户</button>
            </form>
          </>
        )}
      </fieldset>
      <Feedback error={action.error} />
    </dialog>
  );
}

export function Console() {
  return (
    <QueryClientProvider client={queries}>
      <div className="console">
        <Session />
      </div>
    </QueryClientProvider>
  );
}
