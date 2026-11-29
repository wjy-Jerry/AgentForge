import { useEffect, useState } from "react";

const kinds = { semantic: "项目知识", episodic: "任务经验", procedural: "执行流程" };
const assessments: Record<string, string> = { verified: "已验证", observed: "观察到", unverified: "未验证" };
const arms: Record<string, string> = {
  memory_off: "关闭记忆", memory_fts5: "SQLite / FTS5", memory_langgraph: "LangGraph Store",
};
const modes: Record<string, string> = { fixture: "离线样本", scripted: "脚本模型", model: "真实模型" };

type RecordItem = {
  id: string; kind: keyof typeof kinds; topic: string; content: unknown; source_task: string; source_run: string;
  commit: string; version: number; verification: string; active: boolean; evidence: unknown;
};
type Comparison = {
  arm: string; mode: string; split: string; passed: number; attempts: number; model_calls: number | null;
  input_tokens: number | null; output_tokens: number | null; wall_median_ms: number | null;
};

type Props = {
  token: string;
  request: (url: string, token: string, options?: RequestInit) => Promise<Response>;
};

export function RepositoryMemoryPanel({ profileId, token, request }: Props & { profileId: string }) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("");
  const [inactive, setInactive] = useState(false);
  const [records, setRecords] = useState<RecordItem[] | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const base = `/api/v1/repository-profiles/${encodeURIComponent(profileId)}/memory`;

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ include_inactive: String(inactive) });
    if (kind) params.set("kind", kind);
    setRecords(null);
    setError("");
    setPending(null);
    void request(`${base}?${params}`, token, { signal: controller.signal })
      .then((response) => response.json())
      .then((data) => { if (!controller.signal.aborted) setRecords(data); })
      .catch((err: Error) => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [base, inactive, kind, open, reload, request, token]);

  async function mutate(id: string, action: "invalidate" | "delete") {
    setBusy(true);
    setError("");
    const url = `${base}/${encodeURIComponent(id)}`;
    try {
      await request(action === "delete" ? url : `${url}/invalidate`, token,
        { method: action === "delete" ? "DELETE" : "POST" });
      setReload((value) => value + 1);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
      setPending(null);
    }
  }

  return <details className="repository-memory" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>长期记忆 · {profileId}</summary>
    {open && <>
      <div className="repository-controls">
        <label>记忆类型<select value={kind} disabled={busy} onChange={(event) => setKind(event.target.value)}>
          <option value="">全部</option>
          {Object.entries(kinds).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
        </select></label>
        <label className="checkbox"><input type="checkbox" checked={inactive} disabled={busy}
          onChange={(event) => setInactive(event.target.checked)} />显示已失效的记忆</label>
        <button type="button" disabled={busy} onClick={() => setReload((value) => value + 1)}>刷新记忆</button>
      </div>
      {records === null && !error && <p role="status" className="muted">在读取记忆…</p>}
      {records?.length === 0 && <p className="muted">当前筛选没有记忆。</p>}
      <ul className="runs">{records?.map((item) => <li key={item.id}>
        <details>
          <summary>{item.topic} · {kinds[item.kind]} · {assessments[item.verification] ?? item.verification}
            {item.active ? "" : " · 已失效"}</summary>
          <p className="muted">版本 {item.version} · 来源任务 {item.source_task}</p>
          <p className="muted">运行 <code>{item.source_run}</code> · 提交 <code>{item.commit}</code></p>
          <pre>{typeof item.content === "string" ? item.content : JSON.stringify(item.content, null, 2)}</pre>
          <details><summary>证据</summary><pre>{JSON.stringify(item.evidence, null, 2)}</pre></details>
          <div className="actions">
            {item.active && <button type="button" disabled={busy} onClick={() => void mutate(item.id, "invalidate")}>
              使这条记忆失效</button>}
            {pending === item.id ? <>
              <button type="button" disabled={busy} onClick={() => void mutate(item.id, "delete")}>确认删除这条记忆</button>
              <button type="button" disabled={busy} onClick={() => setPending(null)}>取消删除</button>
            </> : <button type="button" disabled={busy} onClick={() => setPending(item.id)}>删除这条记忆</button>}
          </div>
        </details>
      </li>)}</ul>
      {error && <p role="alert" className="error">{error}</p>}
    </>}
  </details>;
}

export function RepositoryMemoryComparison({ token, request }: Props) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Comparison[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setRows(null);
    setError("");
    void request("/api/v1/repository-memory-results", token, { signal: controller.signal })
      .then((response) => response.json())
      .then((data) => { if (!controller.signal.aborted) setRows(data); })
      .catch((err: Error) => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [open, request, token]);

  return <details className="repository-memory" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>记忆评测对照</summary>
    {open && <>
      {rows === null && !error && <p role="status" className="muted">在读取对照结果…</p>}
      {rows?.length === 0 && <p className="muted">服务尚未配置记忆对照结果。</p>}
      {!!rows?.length && <div className="table-scroll"><table>
        <thead><tr><th>组别</th><th>模式</th><th>子集</th><th>通过 / 运行</th><th>请求数</th>
          <th>输入 Token</th><th>输出 Token</th><th>耗时中位数（ms）</th></tr></thead>
        <tbody>{rows.map((item) => <tr key={`${item.arm}:${item.mode}:${item.split}`}>
          <td>{arms[item.arm]}</td><td>{modes[item.mode]}</td><td>{item.split}</td>
          <td>{item.passed} / {item.attempts}</td><td>{item.model_calls ?? "缺失"}</td>
          <td>{item.input_tokens ?? "缺失"}</td><td>{item.output_tokens ?? "缺失"}</td>
          <td>{item.wall_median_ms ?? "缺失"}</td>
        </tr>)}</tbody>
      </table></div>}
      {error && <p role="alert" className="error">{error}</p>}
    </>}
  </details>;
}
