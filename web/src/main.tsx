import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

const API = "/api/v1/runs";
type Status = "queued" | "running" | "succeeded" | "failed" | "cancelled";
type Engine = "hardening" | "fixed" | "adaptive";
type Task = "records" | "vehicles";
type Run = {
  id: string;
  status: Status;
  created: number;
  request: { task: Task; engine: Engine; mode: "fixture" | "model" };
  result: null | {
    completed: boolean; error?: string; artifact?: string; elapsed_ms?: number;
    pipeline_status?: string; repair_attempts?: number;
    acceptance?: { passed: number; expected: number; failures: { check: string; detail: string }[] };
  };
};
type RunEvent = { seq: number; kind: string; time: number; data: Record<string, unknown> };

const engines = { hardening: "自研 Orchestrator", fixed: "固定 LangGraph", adaptive: "自适应 Agent" };
const tasks = { records: "任务记录", vehicles: "车辆预约" };
const statusText = { queued: "排队中", running: "运行中", succeeded: "验收通过", failed: "未通过", cancelled: "已取消" };
const eventLabels: Record<string, string> = {
  queued: "任务已入队", running: "Worker 已领取", node_started: "节点开始",
  node_finished: "节点完成", independent_acceptance: "独立验收", succeeded: "交付通过", failed: "运行未通过",
  plan_created: "任务计划", subagent_result: "审阅证据", repair_started: "开始修复", repair_finished: "修复验收",
  repair_rejected: "修复候选被拒绝", tool_finished: "工具调用", model_call: "模型调用",
};

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(typeof payload.detail === "string" ? payload.detail : `请求失败（${response.status}）`);
  }
  return response.json() as Promise<T>;
}

function App() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [selected, setSelected] = useState("");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [task, setTask] = useState<Task>("records");
  const [engine, setEngine] = useState<Engine>("fixed");
  const [repairDemo, setRepairDemo] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = runs.find((run) => run.id === selected);

  async function refresh() {
    setRuns(await json<Run[]>(API));
  }

  useEffect(() => {
    function poll() {
      void refresh().catch((err: Error) => setError(err.message));
    }
    poll();
    const timer = window.setInterval(poll, 5000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    setEvents([]);
    if (!selected) return;
    const stream = new EventSource(`${API}/${selected}/events`);
    stream.onmessage = ({ data }) => {
      const item = JSON.parse(data) as RunEvent;
      setEvents((existing) => existing.some((event) => event.seq === item.seq) ? existing : [...existing, item]);
      if (["succeeded", "failed", "cancelled"].includes(item.kind)) {
        stream.close();
        void refresh().catch((err: Error) => setError(err.message));
      }
    };
    return () => stream.close();
  }, [selected]);

  async function launch(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const run = await json<{ id: string }>(API, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ engine, task, scenario: task === "records" && repairDemo ? "repair_demo" : "normal" }),
      });
      await refresh();
      setSelected(run.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <header className="heading">
        <div><h1>Agent Harness</h1><p>工作流运行监控</p></div>
      </header>
      <form className="new-run" onSubmit={launch}>
        <label>离线任务<select value={task} onChange={(event) => setTask(event.target.value as Task)}>
          {Object.entries(tasks).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        <label>执行引擎<select value={engine} onChange={(event) => setEngine(event.target.value as Engine)}>
          {Object.entries(engines).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        {task === "records" && <label className="checkbox"><input type="checkbox" checked={repairDemo}
          onChange={(event) => setRepairDemo(event.target.checked)} />注入可复现缺陷</label>}
        <button type="submit" disabled={busy}>{busy ? "正在提交…" : "开始运行"}</button>
      </form>
      {error && <p role="alert" className="error">{error}</p>}
      <div className="workspace">
        <section aria-label="运行列表">
          <h2>最近运行</h2>
          {runs.length === 0 && <p className="muted">还没有运行记录。</p>}
          <ul className="runs">
            {runs.map((run) => (
              <li key={run.id}>
                <button className="run" aria-pressed={run.id === selected} onClick={() => setSelected(run.id)}>
                  <strong>{tasks[run.request.task]}</strong>
                  <span className={`status ${run.status}`}>{statusText[run.status]}</span>
                  <span className="muted">{engines[run.request.engine]} · {run.id.slice(0, 8)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
        <section aria-label="运行详情" className="detail">
          <h2>{active ? tasks[active.request.task] : "运行详情"}</h2>
          {!active && <p className="muted">选择一条运行以查看验收和事件。</p>}
          {active && <>
            <div className="summary">
              <div><span className="muted">状态</span><strong>{statusText[active.status]}</strong></div>
              <div><span className="muted">独立验收</span><strong>{active.result?.acceptance ? `${active.result.acceptance.passed} / ${active.result.acceptance.expected}` : "—"}</strong></div>
              <div><span className="muted">执行时间</span><strong>{active.result?.elapsed_ms != null ? `${(active.result.elapsed_ms / 1000).toFixed(2)} 秒` : "—"}</strong></div>
              <div><span className="muted">修复次数</span><strong>{active.result?.repair_attempts ?? "—"}</strong></div>
            </div>
            {active.result?.error && <p className="error">{active.result.error}</p>}
            {active.result?.artifact && <a className="download" href={`${API}/${active.id}/artifact`}>下载验收通过的 ZIP</a>}
            <h3>执行事件</h3>
            <ol className="events">
              {events.map((item) => (
                <li key={item.seq}>
                  <time>{new Date(item.time * 1000).toLocaleTimeString("zh-CN")}</time>
                  <details>
                    <summary>{eventLabels[item.kind] ?? item.kind}{typeof item.data.node === "string" ? ` · ${item.data.node}` : ""}</summary>
                    <pre>{JSON.stringify(item.data, null, 2)}</pre>
                  </details>
                </li>
              ))}
            </ol>
          </>}
        </section>
      </div>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
