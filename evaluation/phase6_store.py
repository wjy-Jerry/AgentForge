"""Durable experiment ledger and mode-separated, denominator-aware exports."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import uuid
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path
from statistics import median


STATUSES = {
    "succeeded", "failed", "inapplicable", "blocked", "budget_exhausted", "timeout",
    "interrupted",
}
SCORED_STATUSES = {"succeeded", "failed", "budget_exhausted", "timeout"}
RETRYABLE = {"failed", "blocked", "budget_exhausted", "timeout"}


def _time() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _encode(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _atomic(path: Path, content: str):
    staged = path.with_name(path.name + ".tmp")
    with staged.open("w", encoding="utf-8", newline="") as stream:
        stream.write(content)
    staged.replace(path)


def _stamp(cell: dict) -> str:
    return hashlib.sha256(_encode(cell).encode()).hexdigest()


def _study(cell: dict):
    return cell.get("study") or cell.get("group")


class ExperimentStore:
    """Source of truth for run attempts, immutable study parameters, and raw events."""

    def __init__(self, output: Path, manifest: dict):
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.path = self.output / "experiment.sqlite"
        self.trace_dir = self.output / "events"
        self.trace_dir.mkdir(exist_ok=True)
        self.manifest = json.loads(_encode(manifest))
        self._lease = None
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS study (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1), manifest_json TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY, cell_id TEXT NOT NULL, cell_json TEXT NOT NULL,
                attempt INTEGER NOT NULL, retry_of TEXT REFERENCES runs(run_id),
                started_at TEXT NOT NULL, finished_at TEXT,
                status TEXT NOT NULL, result_json TEXT,
                UNIQUE(cell_id, attempt)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                run_id TEXT NOT NULL REFERENCES runs(run_id), seq INTEGER NOT NULL, payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, seq)
            )""")
            existing = db.execute("SELECT manifest_json FROM study WHERE singleton = 1").fetchone()
            if existing and existing[0] != _encode(self.manifest):
                raise ValueError("Experiment manifest differs from the stored study.")
            if not existing:
                db.execute("INSERT INTO study VALUES (1, ?)", (_encode(self.manifest),))
        # A reader can construct the store for an existing study without touching exports.
        try:
            with (self.output / "manifest.json").open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(self.manifest, ensure_ascii=False, indent=2) + "\n")
        except FileExistsError:
            pass

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def __enter__(self):
        if self._lease is not None:
            raise RuntimeError("This store already holds the study lease.")
        lease = sqlite3.connect(self.output / ".runner-lock.sqlite", timeout=0)
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            lease.close()
            raise RuntimeError("Another runner owns this study.") from error
        self._lease = lease
        try:
            _atomic(self.output / "manifest.json", json.dumps(self.manifest, ensure_ascii=False, indent=2) + "\n")
            for row in self.rows():
                if row["status"] == "running":
                    run_id = row["run_id"]
                    self._write_trace(run_id)
                    self.finish(run_id, {
                        "status": "interrupted", "reason": "runner_interrupted", "completed": None,
                        "model_usage": _trace_usage(self.events(run_id)),
                    })
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        if self._lease is not None:
            self._lease.close()
            self._lease = None

    def _require_lease(self):
        if self._lease is None:
            raise RuntimeError("Enter the experiment store before running experiments.")

    def pending(self, cell: dict, rerun_failed=False) -> bool:
        with closing(sqlite3.connect(self.path)) as db:
            previous = db.execute("SELECT status FROM runs WHERE cell_id=? ORDER BY attempt DESC LIMIT 1",
                                  (_stamp(cell),)).fetchone()
        return previous is None or previous[0] == "interrupted" or (rerun_failed and previous[0] in RETRYABLE)

    def begin(self, cell: dict) -> str:
        self._require_lease()
        cell_id = _stamp(cell)
        run_id = uuid.uuid4().hex
        with self._transaction() as db:
            previous = db.execute("SELECT * FROM runs WHERE cell_id=? ORDER BY attempt DESC LIMIT 1",
                                  (cell_id,)).fetchone()
            if previous is not None and previous["status"] == "running":
                raise RuntimeError("The experiment cell already has an active attempt.")
            attempt = (previous["attempt"] + 1) if previous is not None else 1
            retry_of = previous["run_id"] if previous is not None else None
            db.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, NULL, 'running', NULL)",
                       (run_id, cell_id, _encode(cell), attempt, retry_of, _time()))
            event = self._event(db, run_id, "run_started", {"attempt": attempt, "retry_of": retry_of})
        self._append_trace(event)
        return run_id

    @staticmethod
    def _event(db, run_id, kind, data):
        seq, = db.execute("SELECT coalesce(max(seq), 0) + 1 FROM events WHERE run_id=?", (run_id,)).fetchone()
        root = kind in {"run_started", "run_finished"}
        family = "model" if kind.startswith("model_call") else (
            "tool" if "tool_" in kind else None
        )
        ordinal = data.get("ordinal")
        correlated = uuid.uuid5(uuid.UUID(run_id), f"{family}:{ordinal}").hex if family and ordinal is not None else None
        event = {
            "run_id": run_id, "seq": seq, "time_utc": _time(), "kind": kind,
            "agent_id": data.get("agent_id") or data.get("node_id") or data.get("role") or "controller",
            "span_id": data.get("span_id") or (run_id if root else correlated or uuid.uuid4().hex),
            "parent_span_id": data.get("parent_span_id") or (None if root else run_id),
            "data": data,
        }
        db.execute("INSERT INTO events VALUES (?, ?, ?)", (run_id, seq, _encode(event)))
        return event

    def _append_trace(self, event):
        path = self.trace_dir / f'{event["run_id"]}.jsonl'
        with path.open("a", encoding="utf-8", newline="") as stream:
            stream.write(_encode(event) + "\n")

    def emit(self, run_id: str, kind: str, data: dict):
        self._require_lease()
        with self._transaction() as db:
            status = db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if status is None or status[0] != "running":
                raise ValueError("Events require a running experiment attempt.")
            event = self._event(db, run_id, kind, data)
        self._append_trace(event)

    def finish(self, run_id: str, result: dict):
        self._require_lease()
        status = result.get("status") or ("succeeded" if result.get("completed") is True else "failed")
        if status not in STATUSES:
            raise ValueError(f"Invalid experiment status: {status}")
        payload = {**result, "status": status}
        with self._transaction() as db:
            changed = db.execute("""UPDATE runs SET finished_at=?, status=?, result_json=?
                                  WHERE run_id=? AND status='running'""", (_time(), status, _encode(payload), run_id))
            if changed.rowcount != 1:
                raise ValueError("Only a running attempt can be finalized.")
            event = self._event(db, run_id, "run_finished", {"status": status, "reason": result.get("reason")})
        self._append_trace(event)

    def rows(self) -> list[dict]:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM runs ORDER BY rowid").fetchall()
        return [{key: row[key] for key in row.keys() if key not in {"cell_json", "result_json"}} |
                {"cell": json.loads(row["cell_json"]), "result": json.loads(row["result_json"])
                 if row["result_json"] else None, "events_file": f'events/{row["run_id"]}.jsonl'}
                for row in rows]

    def events(self, run_id: str) -> list[dict]:
        with closing(sqlite3.connect(self.path)) as db:
            encoded = db.execute("SELECT payload_json FROM events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        return [json.loads(item[0]) for item in encoded]

    def _write_trace(self, run_id: str):
        _atomic(self.trace_dir / f"{run_id}.jsonl", "".join(_encode(event) + "\n" for event in self.events(run_id)))

    def export(self):
        """Export all attempts, plus metrics restricted to first attempts by default."""
        self._require_lease()
        rows = self.rows()
        for row in rows:
            self._write_trace(row["run_id"])
        _atomic(self.output / "runs.jsonl", "".join(_encode(row) + "\n" for row in rows))
        csv_buffer = io.StringIO()
        columns = ["run_id", "cell_id", "attempt", "retry_of", "started_at", "finished_at",
                   "mode", "study", "split", "task_id", "arm", "repeat", "status", "reason",
                   "independent_success", "public_success", "elapsed_ms", "model_calls", "input_tokens",
                   "output_tokens", "tool_calls", "repair_iterations", "events_file", "cell_json", "result_json"]
        writer = csv.DictWriter(csv_buffer, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            cell, result = row["cell"], row["result"] or {}
            usage = _usage(result)
            writer.writerow({
                **{key: row.get(key) for key in columns if key in row},
                **{key: cell.get(key) for key in ("mode", "split", "task_id", "arm", "repeat")},
                "study": _study(cell),
                "reason": result.get("reason") or result.get("failure_reason"), "elapsed_ms": _latency(result),
                "model_calls": usage.get("calls"), "input_tokens": usage.get("input_tokens"),
                "output_tokens": usage.get("output_tokens"),
                **{key: _metric(result, key) for key in
                   ("independent_success", "public_success", "tool_calls", "repair_iterations")},
                "cell_json": _encode(cell), "result_json": _encode(result),
            })
        _atomic(self.output / "runs.csv", csv_buffer.getvalue())
        final = summarize_experiment(rows)
        _atomic(self.output / "summary.json", json.dumps(final, ensure_ascii=False, indent=2) + "\n")
        return final


def _metric(result, key):
    metrics = result.get("metrics") or {}
    if key in metrics:
        return metrics[key]
    if key in result:
        return result[key]
    if key in ("independent_passed", "independent_expected"):
        acceptance = result.get("acceptance") or {}
        if acceptance.get("exit_code") == 0:
            return acceptance.get(key.removeprefix("independent_"))
    if key == "repair_iterations":
        return result.get("repair_attempts", result.get("repairs"))
    return None


def _usage(result):
    return result.get("usage") or result.get("model_usage") or {}


def _trace_usage(events):
    calls = {event["data"].get("ordinal"): event["data"] for event in events
             if event["kind"] in {"model_call_started", "model_call"} and "ordinal" in event["data"]}
    if not calls:
        return None
    result = {"calls": len(calls)}
    for field in ("input_tokens", "output_tokens"):
        values = [record.get(field) for record in calls.values()]
        result[field] = sum(values) if all(type(value) is int for value in values) else None
    return result


def _latency(result):
    return result.get("elapsed_ms", result.get("wall_ms"))


def _rate(values):
    values = [value for value in values if type(value) is bool]
    passed = sum(values)
    return {"passed": passed, "total": len(values), "rate": passed / len(values) if values else None}


def _distribution(values):
    observed = [value for value in values if type(value) in {int, float}]
    return {"observed": len(observed), "missing": len(values) - len(observed),
            "sum_observed": sum(observed) if observed else None, "median_observed": median(observed) if observed else None}


def _outcome(rows):
    scored = [row for row in rows if row["status"] in SCORED_STATUSES]
    observed_attempts = [row for row in rows if row["status"] != "inapplicable"]
    results = [row["result"] or {} for row in observed_attempts]
    scores = [row["result"] for row in scored]
    success = [row["result"] for row in scored if row["status"] == "succeeded"]
    usable_assertions = [(_metric(item, "independent_passed"), _metric(item, "independent_expected"))
                         for item in scores]
    usable_assertions = [(passed, total) for passed, total in usable_assertions
                         if type(passed) is int and type(total) is int and 0 <= passed <= total and total > 0]
    combined_assertions = sum(passed for passed, _ in usable_assertions)
    assertion_denominator = sum(total for _, total in usable_assertions)
    costs = [_usage(item).get("estimated_cost_usd") for item in results]
    try:
        charge = str(sum(Decimal(value) for value in costs)) if costs and all(v is not None for v in costs) else None
    except (InvalidOperation, TypeError, ValueError):
        charge = None

    def tokens(item):
        usage = _usage(item)
        inp, out = usage.get("input_tokens"), usage.get("output_tokens")
        return inp + out if type(inp) is int and type(out) is int else None

    total_tokens = _distribution([tokens(item) for item in results])
    false_success = [_metric(item, "independent_success") is False if
                     type(_metric(item, "independent_success")) is bool else None
                     for item in scores if _metric(item, "public_success") is True]

    def conditional(trigger, outcome):
        return _rate([_metric(item, outcome) for item in scores if _metric(item, trigger) is True])

    return {
        "records": len(rows), "statuses": dict(Counter(row["status"] for row in rows)),
        "failure_reasons": dict(Counter(
            item.get("reason") or item["failure_reason"] for item in results
            if item.get("reason") or item.get("failure_reason")
        )),
        "task_success": _rate([row["status"] == "succeeded" for row in scored]),
        "first_pass_success": _rate([_metric(item, "first_pass_success") for item in scores]),
        "independent_assertions": {
            "passed": combined_assertions, "total": assertion_denominator, "runs": len(usable_assertions),
            "rate": combined_assertions / assertion_denominator if assertion_denominator else None,
        },
        "regression_rate": _rate([_metric(item, "regression_failed") for item in scores]),
        "false_success": _rate(false_success),
        "wall_ms": _distribution([_latency(item) for item in results]),
        "input_tokens": _distribution([_usage(item).get("input_tokens") for item in results]),
        "output_tokens": _distribution([_usage(item).get("output_tokens") for item in results]),
        "total_tokens": total_tokens,
        "model_calls": _distribution([_usage(item).get("calls") for item in results]),
        "tool_calls": _distribution([_metric(item, "tool_calls") for item in results]),
        "repair_iterations": _distribution([_metric(item, "repair_iterations") for item in results]),
        "context_units": _distribution([_metric(item, "context_units") for item in results]),
        "context_items_dropped": _distribution([_metric(item, "context_items_dropped") for item in results]),
        "tokens_per_successful_task": total_tokens["sum_observed"] / len(success)
        if success and not total_tokens["missing"] else None,
        "estimated_cost_usd": charge,
        "timeout_rate": _rate([row["status"] == "timeout" for row in scored]),
        "invalid_model_response_rate": _rate([_metric(item, "invalid_model_response") for item in scores]),
        "budget_exhaustion_rate": _rate([row["status"] == "budget_exhausted" for row in scored]),
        "tool_recovery_rate": conditional("fault_observed", "fault_recovered"),
        "checkpoint_recovery_rate": conditional("checkpoint_resumed", "checkpoint_recovered"),
        "strategy_escalation_success": conditional("strategy_escalated", "escalation_success"),
    }


def summarize_experiment(rows: list[dict]):
    groups = defaultdict(list)
    pairs = defaultdict(list)
    for row in rows:
        cell = row["cell"]
        key = (cell.get("mode"), _study(cell), cell.get("split"), cell.get("arm"))
        groups[key].append(row)
        if row["attempt"] == 1 and row["status"] in SCORED_STATUSES:
            pair = (cell.get("mode"), _study(cell), cell.get("split"), cell.get("task_id"), cell.get("repeat"))
            pairs[pair].append(row)
    keys = ("mode", "study", "split", "arm")
    return {
        "schema": "agent-harness-experiment-summary-v1",
        "metric_definitions": {
            "task_success": "Succeeded divided by succeeded, failed, timeout and budget-exhausted outcomes.",
            "conditional_rates": "Only observed triggers with a known Boolean outcome enter the denominator.",
            "missing_usage": "Known subtotal and missing counts are separate. Missing usage is not zero.",
            "tokens_per_successful_task": "All attempts' tokens divided by successes, when usage is complete.",
            "false_success": "Public-success cases with independent rejection divided by public-success cases with known independent verdict.",
        },
        "groups": [
            dict(zip(keys, key)) | {
                "first_attempts": _outcome([row for row in group if row["attempt"] == 1]),
                "all_attempts": _outcome(group),
            } for key, group in sorted(groups.items(), key=lambda item: tuple(str(part) for part in item[0]))
        ],
        "paired_first_attempts": [
            dict(zip(("mode", "study", "split", "task_id", "repeat"), key)) | {
                "left_arm": left["cell"]["arm"], "right_arm": right["cell"]["arm"],
                "left_run_id": left["run_id"], "right_run_id": right["run_id"],
                "left_completed": left["status"] == "succeeded", "right_completed": right["status"] == "succeeded",
                "right_minus_left_wall_ms": _difference(_latency(left["result"]), _latency(right["result"])),
                "right_minus_left_input_tokens": _difference(_usage(left["result"]).get("input_tokens"),
                                                              _usage(right["result"]).get("input_tokens")),
            }
            for key, group in sorted(pairs.items(), key=lambda item: tuple(str(part) for part in item[0]))
            if len({row["cell"].get("arm") for row in group}) == len(group)
            for left, right in combinations(sorted(group, key=lambda row: str(row["cell"].get("arm"))), 2)
        ],
    }


def _difference(left, right):
    return right - left if type(left) in {int, float} and type(right) in {int, float} else None
