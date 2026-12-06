"""Compare FTS5 with structural retrieval on an immutable source snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import statistics
import tempfile
from contextlib import closing
from itertools import chain
from pathlib import Path
from time import perf_counter_ns

from harness.knowledge import CodeKnowledge
from harness.retrieval_eval import QUERIES, _rank_files, scores

BASELINE = "a046fdb941462132f700cfd01d9a1e30845704d6"
JUDGMENTS = QUERIES + (
    ("dependency", "work_once", ("harness/worker.py", "harness/runtime.py")),
    ("dependency", "adaptive_pipeline", ("harness/adaptive.py", "harness/planning.py")),
    ("dependency", "harness acceptance evaluate", ("harness/acceptance.py", "harness/probe.py")),
    ("dependency", "resolve_model", ("harness/runtime.py", "harness/model_gateway.py")),
)


def compare(knowledge: CodeKnowledge, top_k: int, repeats: int, ref: str = BASELINE, judgments=JUDGMENTS):
    started = perf_counter_ns()
    commit, files = knowledge.index(ref)
    fts_ns = perf_counter_ns() - started
    started = perf_counter_ns()
    index = knowledge.structural_index(commit)
    structural_ns = perf_counter_ns() - started
    paths = {chunk.path for chunk in index.chunks}
    if any(not set(expected) <= paths for _, _, expected in judgments):
        raise ValueError("The snapshot is incompatible with the frozen judgments")
    with closing(sqlite3.connect(knowledge.database)) as db:
        count = db.execute("SELECT count(*) FROM code WHERE commit_sha=?", (commit,)).fetchone()[0]
    methods = {
        "fts5": lambda query: _rank_files(knowledge.search(commit, query, count), top_k),
        "ast": lambda query: index.search(query, top_k, include_dependencies=False, unique_files=True),
        "ast_imports": lambda query: index.search(query, top_k, unique_files=True),
    }
    for method in methods.values():
        method(judgments[0][1])
    rows = []
    for group, query, expected in judgments:
        results = {name: {"samples_ns": []} for name in methods}
        for repeat in range(repeats):
            order = list(methods)
            order = order[repeat % len(order):] + order[:repeat % len(order)]
            for name in order:
                started = perf_counter_ns()
                rank = methods[name](query)
                elapsed = perf_counter_ns() - started
                results[name]["samples_ns"].append(elapsed)
                results[name]["ranks"] = [{key: value for key, value in row.items() if key != "text"} for row in rank]
        for result in results.values():
            result.update(scores(result["ranks"], expected))
            if group == "dependency":
                result["dependency_hit_at_k"] = expected[1] in {row["path"] for row in result["ranks"]}
        rows.append({"group": group, "query": query, "relevant_files": expected, "results": results})
    summary = {}
    for group in ["all", *dict.fromkeys(row["group"] for row in rows)]:
        selected = [row for row in rows if group == "all" or row["group"] == group]
        summary[group] = {}
        for name in methods:
            observed = [row["results"][name] for row in selected]
            summary[group][name] = {
                "recall_at_k": statistics.mean(row["recall_at_k"] for row in observed),
                "mrr_at_k": statistics.mean(row["reciprocal_rank_at_k"] for row in observed),
                "median_ms": statistics.median(chain.from_iterable(row["samples_ns"] for row in observed)) / 1e6,
            }
            if group == "dependency":
                summary[group][name]["dependency_hit_at_k"] = statistics.mean(
                    row["dependency_hit_at_k"] for row in observed
                )
    return {
        "schema": "phase4-structural-retrieval-v1", "commit": commit, "files": files,
        "fts5_chunks": count, "structural_chunks": len(index.chunks), "truncated": index.truncated,
        "top_k": top_k, "repeats": repeats,
        "judgments_sha256": hashlib.sha256(json.dumps(judgments).encode()).hexdigest(),
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "platform": platform.platform(),
        "build_ms": {"fts5": fts_ns / 1e6, "structural": structural_ns / 1e6},
        "summary": summary, "measurements": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top-k", type=int, default=5, choices=range(1, 21))
    parser.add_argument("--repeats", type=int, default=7, choices=range(1, 31))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        report = compare(CodeKnowledge(Path(folder) / "retrieval.sqlite"), args.top_k, args.repeats)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
