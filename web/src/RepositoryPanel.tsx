import { useEffect, useState, type FormEvent } from "react";
import { RepositoryMemoryComparison, RepositoryMemoryPanel } from "./RepositoryMemoryPanel";

const RUNS = "/api/v1/repository-runs";
const PROFILES = "/api/v1/repository-profiles";
const engines = {
  auto: "自动路由", hardening: "加固线性", fixed: "固定 LangGraph", adaptive: "自适应 Agent", parallel: "并行审阅",
};
const labels: Record<string, string> = {
  queued: "排队中", running: "运行中", paused: "等待审批", succeeded: "验收通过", failed: "未通过", cancelled: "已取消",
  repository_map: "仓库地图", repository_plan: "任务计划", route_decision: "路由决策",
  route_terminal: "路由结束", context_packed: "上下文预算", repository_tool_started: "工具调用",
  repository_tool_finished: "工具结果", repository_change: "文件修改", repository_review: "独立审阅",
  repository_tests: "仓库测试", independent_acceptance: "独立验收", repository_diagnostic: "修复诊断",
  repository_approval_pending: "补丁等待审批", model_call: "模型请求",
  memory_retrieval: "长期记忆检索", memory_injected: "记忆注入与预算",
  memory_route_signal: "记忆对选路的影响",
};

type Profile = { id: string; issue: string; commit: string; require_approval: boolean; memory_available?: boolean };
type RepoRun = {
  id: string;
  status: string;
  request: { task: string; issue: string | null; engine: keyof typeof engines; memory_enabled?: boolean };
  result: null | Record<string, unknown>;
};
type RepoEvent = { seq: number; kind: string; time: number; data: Record<string, unknown> };

async function request(url: string, operatorToken: string, options?: RequestInit) {
  const headers = new Headers(options?.headers);
  headers.set("Authorization", `Bearer ${operatorToken}`);
  const response = await fetch(url, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    if (response.status === 404 && url === PROFILES) {
      throw new Error("当前服务未启用仓库任务 API。");
    }
    throw new Error(typeof payload.detail === "string" ? payload.detail : `请求失败（${response.status}）`);
  }
  return response;
}

export function RepositoryPanel() {
  const [tokenInput, setTokenInput] = useState("");
  const [token, setToken] = useState("");
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [profileId, setProfileId] = useState("");
  const [engine, setEngine] = useState<keyof typeof engines>("auto");
  const [assisted, setAssisted] = useState(false);
  const [memoryEnabled, setMemoryEnabled] = useState(false);
  const [issue, setIssue] = useState("");
  const [runs, setRuns] = useState<RepoRun[]>([]);
  const [selected, setSelected] = useState("");
  const [active, setActive] = useState<RepoRun | null>(null);
  const [events, setEvents] = useState<RepoEvent[]>([]);
  const [preview, setPreview] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const profile = profiles.find((item) => item.id === profileId);

  useEffect(() => {
    setActive(null);
    setEvents([]);
    setPreview(null);
    if (!token) return;
    const controller = new AbortController();
    const options = { signal: controller.signal };
    let cursor = 0;
    let timer: number | undefined;

    async function poll() {
      try {
        if (selected) {
          const [runResponse, eventResponse] = await Promise.all([
            request(`${RUNS}/${selected}`, token, options),
            request(`${RUNS}/${selected}/events?after=${cursor}`, token, options),
          ]);
          const run: RepoRun = await runResponse.json();
          const next: RepoEvent[] = await eventResponse.json();
          if (controller.signal.aborted) return;
          setActive(run);
          if (next.length) {
            cursor = next[next.length - 1].seq;
            setEvents((existing) => [...existing, ...next]);
          }
          if (run.status !== "paused") setPreview(null);
        }
        const response = await request(RUNS, token, options);
        const nextRuns: RepoRun[] = await response.json();
        if (!controller.signal.aborted) setRuns(nextRuns);
      } catch (err) {
        if (!controller.signal.aborted) setError((err as Error).message);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(() => void poll(), 1600);
      }
    }

    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [selected, token]);

  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await request(PROFILES, tokenInput);
      const available: Profile[] = await response.json();
      setProfiles(available);
      setProfileId(available[0]?.id ?? "");
      setToken(tokenInput);
      setTokenInput("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await request(RUNS, token, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ profile: profileId, engine, issue: issue.trim() || null,
          routing_policy: engine === "auto" && assisted ? "assisted" : "rules",
          ...(profile?.memory_available ? { memory_enabled: memoryEnabled } : {}) }),
      });
      const created: { id: string } = await response.json();
      setSelected(created.id);
      setIssue("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function perform(operation: "approve" | "cancel" | "preview" | "patch", approval?: boolean) {
    setBusy(true);
    setError("");
    try {
      const response = await request(`${RUNS}/${selected}/${operation}`, token,
        operation === "approve" || operation === "cancel" ? {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: approval === undefined ? undefined : JSON.stringify({ approved: approval }),
        } : undefined);
      if (operation === "preview") {
        setPreview(await response.text());
      } else if (operation === "patch") {
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = url;
        link.download = "change.patch";
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      } else {
        setPreview(null);
        setActive(await (await request(`${RUNS}/${selected}`, token)).json());
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="repository-panel" aria-label="仓库级任务">
      <h2>仓库级任务</h2>
      {!token ? (
        <form className="repository-controls" onSubmit={connect}>
          <label>仓库操作令牌<input required type="password" autoComplete="off"
            value={tokenInput} onChange={(event) => setTokenInput(event.target.value)} /></label>
          <button type="submit" disabled={busy}>连接仓库任务</button>
        </form>
      ) : <>
        <form className="repository-controls" onSubmit={submit}>
          <label>仓库任务配置<select required value={profileId} onChange={(event) => {
            setProfileId(event.target.value); setMemoryEnabled(false);
          }}>
            {profiles.length === 0 && <option value="">没有已配置的任务</option>}
            {profiles.map((item) => <option key={item.id} value={item.id}>{item.id}</option>)}
          </select></label>
          <label>仓库执行策略<select value={engine} onChange={(event) => setEngine(event.target.value as keyof typeof engines)}>
            {Object.entries(engines).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          {engine === "auto" && <label className="checkbox"><input type="checkbox" checked={assisted}
            onChange={(event) => setAssisted(event.target.checked)} />模型辅助选路</label>}
          {profile?.memory_available && <label className="checkbox"><input type="checkbox" checked={memoryEnabled}
            onChange={(event) => setMemoryEnabled(event.target.checked)} />本次运行启用长期记忆</label>}
          <label className="repository-issue">任务需求（可选，留空沿用配置）<textarea rows={3} maxLength={5000} value={issue}
            onChange={(event) => setIssue(event.target.value)} /></label>
          {profile && <details className="repository-issue"><summary>配置需求与基准提交</summary>
            <p className="muted"><code>{profile.commit}</code> · {profile.require_approval ? "需要审批" : "验收后交付"}</p>
            <pre>{profile.issue}</pre>
          </details>}
          <button type="submit" disabled={busy || !profile}>创建仓库运行</button>
          <button type="button" disabled={busy} onClick={() => {
            setToken(""); setProfiles([]); setRuns([]); setSelected(""); setIssue(""); setError("");
            setMemoryEnabled(false);
          }}>断开连接</button>
        </form>
        {profile?.memory_available && <RepositoryMemoryPanel key={profile.id} profileId={profile.id} token={token} request={request} />}
        <RepositoryMemoryComparison token={token} request={request} />
        <div className="workspace">
          <section aria-label="仓库运行列表">
            <h3>仓库运行</h3>
            {runs.length === 0 && <p className="muted">还没有仓库运行。</p>}
            <ul className="runs">{runs.map((run) => (
              <li key={run.id}><button className="run" aria-pressed={selected === run.id}
                onClick={() => { setSelected(run.id); setError(""); }} disabled={busy}>
                <strong>{run.request.task}</strong><span className={`status ${run.status}`}>{labels[run.status] ?? run.status}</span>
                <span className="muted">{engines[run.request.engine]} · {run.id.slice(0, 8)}</span>
              </button></li>
            ))}</ul>
          </section>
          <section aria-label="仓库运行详情">
            <h3>执行记录</h3>
            {active && <>
              <p><strong>{labels[active.status] ?? active.status}</strong> · {active.request.task}</p>
              {active.request.memory_enabled && <p className="muted">长期记忆已启用</p>}
              {active.request.issue && <details><summary>本次需求</summary><pre>{active.request.issue}</pre></details>}
              {active.result && <details open><summary>验收与执行报告</summary><pre>{JSON.stringify(active.result, null, 2)}</pre></details>}
              <div className="actions">
                {active.status === "paused" && <>
                  <button disabled={busy} onClick={() => void perform("preview")}>查看待审批 Diff</button>
                  <button disabled={busy} onClick={() => void perform("approve", true)}>批准仓库补丁</button>
                  <button disabled={busy} onClick={() => void perform("approve", false)}>拒绝仓库补丁</button>
                </>}
                {active.status === "succeeded" && active.result?.artifact === "change.patch" &&
                  <button disabled={busy} onClick={() => void perform("patch")}>下载 Git Patch</button>}
                {["queued", "running", "paused"].includes(active.status) &&
                  <button disabled={busy} onClick={() => void perform("cancel")}>取消仓库运行</button>}
              </div>
              {preview !== null && <pre aria-label="候选 Git Diff">{preview}</pre>}
              <ol className="events">{events.map((item) => (
                <li key={item.seq}>
                  <time>{new Date(item.time * 1000).toLocaleTimeString("zh-CN")}</time>
                  <details><summary>{labels[item.kind] ?? item.kind}</summary><pre>{JSON.stringify(item.data, null, 2)}</pre></details>
                </li>
              ))}</ol>
            </>}
          </section>
        </div>
      </>}
      {error && <p role="alert" className="error">{error}</p>}
    </section>
  );
}
