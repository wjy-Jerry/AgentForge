"""Measure fault localization on pinned development tasks without model calls."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean, median
from time import perf_counter_ns

from evaluation.phase6_registry import UPSTREAM_COMMIT, load_registry
from evaluation.v11 import PACKAGING_COMMIT, packaging_task
from harness.repository import Repository
from harness.repository_localization import localize_repository
from harness.repository_patch import assert_editable
from harness.retrieval_eval import scores


def _scoped_ranks(rows, roots, limit):
    selected = {}
    for row in rows:
        path = row["path"]
        try:
            assert_editable(path, roots)
        except ValueError:
            continue
        selected.setdefault(path, row)
        if len(selected) == limit:
            break
    return list(selected.values())


def _public_failure(source):
    raw = source.read_bytes()
    report = json.loads(raw.decode("utf-8-sig").split("\n", 1)[1])
    failures = [event["data"] for event in report["events"] if event["kind"] == "repository_tests"
                and not event["data"].get("passed")]
    if len(failures) != 1 or not failures[0].get("failures") or failures[0]["exit_code"] != 2:
        raise ValueError("Expected the recorded Phase 5 cross-file collection regression")
    return failures[0], {"run_id": report["id"], "source_sha256": hashlib.sha256(raw).hexdigest(),
                         "exit_code": failures[0]["exit_code"], "failures": failures[0]["failures"]}


def compare(more_itertools, packaging, historical_trace, *, repeats=5, top_k=3):
    previous, provenance = _public_failure(historical_trace)
    tasks = load_registry(more_itertools)
    packaging_case, _ = packaging_task(packaging)
    repos = {UPSTREAM_COMMIT: Repository(more_itertools, UPSTREAM_COMMIT),
             PACKAGING_COMMIT: Repository(packaging, PACKAGING_COMMIT)}
    judgments = (
        (tasks["sliced-size"], ("more_itertools/more.py",), None),
        (tasks["chunked-exact"], ("more_itertools/more.py", "more_itertools/__init__.py"), None),
        (tasks["windowed-offsets"], ("more_itertools/recipes.py", "more_itertools/more.py",
                                     "more_itertools/__init__.py"), None),
        (packaging_case, ("src/packaging/version.py", "src/packaging/utils.py"), None),
        (tasks["chunked-exact"], ("more_itertools/more.py", "more_itertools/__init__.py"), previous),
    )
    measurements = []
    for task, relevant, feedback in judgments:
        profile = task.profile
        repo = repos[profile.commit]
        roots = profile.write_roots
        methods = {
            "ast": lambda: _scoped_ranks(repo.search(task.issue, limit=12), roots, top_k),
            "fts5": lambda: _scoped_ranks(repo.search(task.issue, limit=12, method="fts5"), roots, top_k),
            "fused_issue": lambda: localize_repository(repo, task.issue, write_roots=roots, limit=top_k),
        }
        if feedback:
            methods["fused_public_feedback"] = lambda: localize_repository(
                repo, task.issue, write_roots=roots, public_tests=feedback, limit=top_k)
        samples = {name: {"elapsed_ms": []} for name in methods}
        for rep in range(repeats):
            order = list(methods)
            offset = rep % len(order)
            for name in order[offset:] + order[:offset]:
                start = perf_counter_ns()
                ranked = methods[name]()
                elapsed = (perf_counter_ns() - start) / 1e6
                row = samples[name]
                row["elapsed_ms"].append(elapsed)
                row["ranked"] = [{key: value for key, value in item.items() if key != "text"} for item in ranked]
                row.update(scores(ranked, relevant))
        measurements.append({"task": task.id, "commit": repo.commit, "issue": task.issue,
                             "public_failure": provenance if feedback else None,
                             "expected_source_paths": relevant, "results": samples})
    summary = {}
    for name in ("ast", "fts5", "fused_issue"):
        rows = [row["results"][name] for row in measurements if row["public_failure"] is None]
        summary[name] = {"cases": len(rows), "mean_recall_at_k": mean(row["recall_at_k"] for row in rows),
                         "mrr_at_k": mean(row["reciprocal_rank_at_k"] for row in rows),
                         "median_ms": median(value for row in rows for value in row["elapsed_ms"])}
    return {"schema": "advanced-localization-development-v1", "top_k": top_k, "repeats": repeats,
            "model_requests": 0, "issue_only_summary": summary, "measurements": measurements}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("more-itertools", "packaging", "historical-trace", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--repeats", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--top-k", type=int, choices=range(1, 9), default=3)
    args = parser.parse_args()
    result = compare(args.more_itertools, args.packaging, args.historical_trace, repeats=args.repeats,
                     top_k=args.top_k)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["issue_only_summary"], indent=2))


if __name__ == "__main__":
    main()
