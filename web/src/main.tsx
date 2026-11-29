import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { RepositoryPanel } from "./RepositoryPanel";
import "./styles.css";

const API = "/api/v1/runs";
type Status = "queued" | "running" | "paused" | "succeeded" | "failed" | "cancelled";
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
    model_usage?: null | {
      calls: number; input_tokens: number | null; output_tokens: number | null; estimated_cost_usd?: string | null;
    };
  };
};
type RunEvent = { seq: number; kind: string; time: number; data: Record<string, unknown> };
type BenchMetrics = {
    attempts: number; completed: number; external_tests_passed: number; external_tests_expected: number;
    median_ms: number; p95_ms: number; input_tokens: number | null; output_tokens: number | null;
    estimated_cost_usd?: string | null;
};
type EngineMeasurements = Record<string, BenchMetrics>;
type Benchmark = {
  manifest: { mode: string; repeats: number };
  summary: EngineMeasurements | Record<string, { all: EngineMeasurements }>;
};

const engines = { hardening: "自研 Orchestrator", fixed: "固定 LangGraph", adaptive: "自适应 Agent" };
const tasks = { records: "任务记录", vehicles: "车辆预约" };
const statusText = { queued: "排队中", running: "运行中", paused: "等待审批", succeeded: "验收通过", failed: "未通过", cancelled: "已取消" };
const eventLabels: Record<string, string> = {
  queued: "任务已入队", running: "Worker 已领取", node_started: "节点开始",
  node_finished: "节点完成", independent_acceptance: "独立验收", succeeded: "交付通过", failed: "运行未通过",
  plan_created: "任务计划", subagent_result: "审阅证据", repair_started: "开始修复", repair_finished: "修复验收",
  repair_rejected: "修复候选被拒绝", tool_finished: "工具调用", model_call: "模型调用",
  approval: "审批已提交", paused: "候选等待审批", recovered: "运行已接管",
  cancel_requested: "取消已请求", cancelled: "已取消", project_context: "仓库检索", plan_revised: "计划已修订",
  model_call_started: "模型请求发出",
  execution_started: "执行器启动", execution_finished: "执行器结束", sandbox_ready: "沙箱就绪",
  tool_started: "工具已调度", tool_failed: "工具执行失败", tool_denied: "工具调用被拒绝",
  subagent_wave_started: "并行审阅开始", subagent_wave_finished: "并行审阅结束",
};

function benchmarkRows(summary: Benchmark["summary"]) {
  return Object.entries(summary).flatMap(([name, value]) =>
    "all" in value
      ? Object.entries(value.all).map(([engine, metrics]) => ({
          id: `${name}/${engine}`, cohort: name === "controlled" ? "脚本化修复" : "规格生成", engine, metrics,
        }))
      : [{ id: name, cohort: "标准评测", engine: name, metrics: value }],
  );
}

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
  const [requireApproval, setRequireApproval] = useState(false);
  const [benchmark, setBenchmark] = useState<Benchmark | null>(null);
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
    void json<Benchmark | null>("/api/v1/benchmark").then(setBenchmark).catch(() => setBenchmark(null));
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
      }
      if (["succeeded", "failed", "cancelled", "paused", "running", "recovered"].includes(item.kind)) {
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
        body: JSON.stringify({
          engine, task, scenario: task === "records" && repairDemo ? "repair_demo" : "normal",
          require_approval: engine === "adaptive" && requireApproval,
        }),
      });
      await refresh();
      setSelected(run.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function action(name: "cancel" | "resume", approved?: boolean) {
    setError("");
    try {
      await json(`${API}/${selected}/${name}`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: approved === undefined ? undefined : JSON.stringify({ approved }),
      });
      await refresh();
    } catch (err) {
      setError((err as Error).message);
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
        {engine === "adaptive" && <label className="checkbox"><input type="checkbox" checked={requireApproval}
          onChange={(event) => setRequireApproval(event.target.checked)} />修复后审批</label>}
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
            {active.result?.model_usage && <p className="muted">
              模型请求 {active.result.model_usage.calls} · 输入 / 输出 Token {active.result.model_usage.input_tokens ?? "—"} / {active.result.model_usage.output_tokens ?? "—"}
              {active.result.model_usage.estimated_cost_usd != null && ` · 估算成本 $${active.result.model_usage.estimated_cost_usd}`}
            </p>}
            {active.result?.artifact && <a className="download" href={`${API}/${active.id}/artifact`}>下载验收通过的 ZIP</a>}
            {["queued", "running", "paused"].includes(active.status) && <div className="actions">
              {active.status === "paused" && <>
                <button onClick={() => void action("resume", true)}>批准修复</button>
                <button onClick={() => void action("resume", false)}>拒绝修复</button>
              </>}
              <button onClick={() => void action("cancel")}>取消运行</button>
            </div>}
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
      <RepositoryPanel />
      {benchmark && <section className="benchmark" aria-label="引擎评测">
        <h2>引擎评测</h2>
        <p className="muted">{benchmark.manifest.mode === "fixture" ? "离线 fixture" : "真实模型"} · 每任务重复 {benchmark.manifest.repeats} 次</p>
        <div className="table-scroll"><table>
          <thead><tr><th>组别</th><th>引擎</th><th>任务</th><th>独立验收</th><th>中位时间</th><th>P95</th><th>输入 / 输出 Token</th><th>估算成本</th></tr></thead>
          <tbody>{benchmarkRows(benchmark.summary).map(({ id, cohort, engine, metrics: result }) => <tr key={id}>
            <td>{cohort}</td>
            <th scope="row">{engine === "original" ? "原始线性流程" : engines[engine as Engine] ?? engine}</th>
            <td>{result.completed} / {result.attempts}</td><td>{result.external_tests_passed} / {result.external_tests_expected}</td>
            <td>{(result.median_ms / 1000).toFixed(2)} 秒</td><td>{(result.p95_ms / 1000).toFixed(2)} 秒</td>
            <td>{result.input_tokens ?? "—"} / {result.output_tokens ?? "—"}</td>
            <td>{result.estimated_cost_usd == null ? "—" : `$${result.estimated_cost_usd}`}</td>
          </tr>)}</tbody>
        </table></div>
      </section>}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
