"""Measure cross-task transfer from frozen verified experience."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.expanded import _source_digests
from evaluation.phase6 import _git, _run_repo
from evaluation.phase6_budget import ProviderBudget
from evaluation.phase6_registry import Task, UPSTREAM_COMMIT, load_registry
from evaluation.phase6_store import ExperimentStore
from harness.experience import ExperienceStore, MemoryRecord, memory_namespace, search_snapshot
from harness.experience_policy import ExperienceSession, consolidate
from harness.memory_langgraph import LangGraphCatalog
from harness.repository_profiles import Profile, RepositoryRunRequest
from harness.repository_sandbox import RepositoryDocker

DATA = Path(__file__).with_name("phase7_data")
SOURCE_TASKS = ("sliced-size", "chunked-exact")
TARGET_TASKS = {
    "first-or-none": (
        "first", "Cross-file public API change. Add first_or_none(iterable) in more_itertools/more.py. "
        "Return the first item unchanged, including falsy values, or None for an empty iterable. Consume at most "
        "one element. Re-export the same function explicitly from more_itertools/__init__.py. "
        "Keep the more module's wildcard export list unchanged and leave tests untouched."
    ),
    "interleave-strict": (
        "interleave", "Cross-file public API change. Add interleave_strict(*iterables) in more_itertools/more.py. "
        "Lazily emit complete round-robin cycles in the given iterable order, a cycle being one item from each input. "
        "Stop normally if all inputs end together, including no inputs, and raise ValueError when only some inputs "
        "end. Do not emit a partial cycle. Re-export it explicitly from more_itertools/__init__.py while keeping "
        "the more module's wildcard exports unchanged. Leave tests untouched."
    ),
}
LIMITS = {"wall_time_seconds": 170, "test_timeout": 32, "model_call_limit": 8, "model_token_limit": 36000,
          "context_token_limit": 11000, "memory_context_limit": 1200, "repair_limit": 1, "tool_call_limit": 24}
BUDGET = {"max_calls": 100, "max_tokens": 200000, "max_output_tokens": 2048}


def registry(repo: Path):
    result = load_registry(repo)
    for task_id, (stem, issue) in TARGET_TASKS.items():
        feedback, holdout = (DATA / f"{check}_{stem}.py" for check in ("feedback", "holdout"))
        profile = Profile(source=repo.resolve(), commit=UPSTREAM_COMMIT, issue=issue, hidden=feedback,
                          write_roots=("more_itertools",), allow_model=True)
        result[task_id] = Task(task_id, 2, "holdout", "repository", ("model",), "phase7-transfer-v1",
                               "phase7-paired-transfer", profile=profile, holdout=holdout, feedback=feedback,
                               issue=issue)
    return {key: result[key] for key in (*SOURCE_TASKS, *TARGET_TASKS)}


def schedule(seed):
    def cell(task, arm):
        return {"task_id": task, "arm": arm, "mode": "model", "repeat": 1,
                "study": "accumulation" if arm == "training" else "memory",
                "split": "development" if arm == "training" else "holdout"}

    sequence = [cell(task, "training") for task in SOURCE_TASKS]
    randomizer = random.Random(seed)
    for task in TARGET_TASKS:
        block = [cell(task, arm) for arm in ("memory_off", "memory_fts5", "memory_langgraph")
                 if task == "first-or-none" or arm != "memory_langgraph"]
        randomizer.shuffle(block)
        sequence.extend(block)
    return sequence


def _payload(records):
    return json.dumps([record.model_dump() for record in records], ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


class LangGraphExperience:
    """Read official catalog items with the controller's scoped, lexical reranker."""

    def __init__(self, catalog, scope, audit):
        self.catalog = catalog
        self.scope = scope
        self.audit = audit

    def search(self, namespace, commit, query, *, limit=5, exclude_task=None):
        if (namespace, commit) != self.scope:
            return []
        records = tuple(MemoryRecord.model_validate(row) for row in self.catalog.read(self.scope))
        return search_snapshot(records, namespace, commit, query, limit=limit, exclude_task=exclude_task)

    def record_use(self, *args, **kwargs):
        self.audit.record_use(*args, **kwargs)


def _freeze(store, experience, namespace, file, catalog):
    if not file.exists():
        for row in store.rows():
            if row["cell"]["study"] != "accumulation" or row["result"] is None:
                continue
            result = row["result"]
            consolidate(experience, namespace, UPSTREAM_COMMIT, row["cell"]["task_id"],
                        row["run_id"], result, store.events(row["run_id"]),
                        heldout_passed=bool(result.get("metrics", {}).get("independent_success")))
        rows = experience.snapshot(namespace, UPSTREAM_COMMIT)
        if not any(record.verification == "verified" and record.outcome == "success" for record in rows):
            raise ValueError("No independently accepted training experience. Stop before spending on transfer runs.")
        encoded = _payload(rows)
        catalog.replace((namespace, UPSTREAM_COMMIT), json.loads(encoded))
        temporary = file.with_suffix(".tmp")
        temporary.write_text(encoded, encoding="utf-8")
        temporary.replace(file)
    else:
        rows = experience.snapshot(namespace, UPSTREAM_COMMIT)
        encoded = file.read_text(encoding="utf-8")
        if _payload(rows) != encoded:
            raise ValueError("Frozen memory snapshot changed.")
        if catalog.read((namespace, UPSTREAM_COMMIT)) != json.loads(encoded):
            raise ValueError("Official memory catalog differs from frozen SQLite snapshot.")
    return {
        "records": len(rows), "snapshot_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        "consolidation_model_calls": 0, "source_tasks": list(SOURCE_TASKS),
    }


def run(output: Path, repository: Path, seed: int, limit: int | None):
    output = output.resolve()
    if output.is_relative_to(ROOT_DIR) or output.is_relative_to(repository.resolve()):
        raise ValueError("Use an output folder outside both repositories.")
    if _git("status", "--porcelain"):
        raise ValueError("Online experiment requires clean source.")
    tasks = registry(repository)
    settings = get_settings()
    if not settings.has_openai_key:
        raise ValueError("Model credentials are not configured.")
    backend = RepositoryDocker()
    cells = schedule(seed)
    namespace = memory_namespace("local-evaluation", "more-itertools", output.name)
    manifest = {"schema": "harness-memory-study-v1", "commit": _git("rev-parse", "HEAD"), "digests": _source_digests(),
                "seed": seed, "schedule": cells, "tasks": {key: value.metadata() for key, value in tasks.items()},
                "image_id": backend.probe(), "models": [settings.design_model, settings.code_model, settings.test_model],
                "endpoint_sha256": hashlib.sha256((settings.openai_base_url or "").encode()).hexdigest(),
                "namespace": namespace, "task_limits": LIMITS, "provider_limits": BUDGET,
                "snapshot_policy": "train once, freeze by content, target runs never write memory records",
                "context_policy": "fixed adaptive engine, only memory retrieval varies"}
    with ExperimentStore(output, manifest) as store:
        budget = ProviderBudget(output / "provider-budget.sqlite", **BUDGET)
        budget.recover_interrupted()
        experience = ExperienceStore(output / "training-memory.sqlite")
        catalog = LangGraphCatalog(output / "langgraph-snapshot.sqlite")
        admitted = 0
        for cell in cells:
            if (limit is not None and admitted >= limit) or budget.summary().get("stop_reason"):
                break
            if not store.pending(cell):
                continue
            target = cell["study"] == "memory"
            if target:
                frozen = _freeze(store, experience, namespace, output / "memory-snapshot.json", catalog)
                (output / "memory-snapshot-receipt.json").write_text(json.dumps(frozen, indent=2), encoding="utf-8")
            run_id = store.begin(cell)
            admitted += 1
            task = tasks[cell["task_id"]]
            enabled = cell["arm"] in {"memory_fts5", "memory_langgraph"}
            assert task.profile is not None
            profile = Profile.model_validate(task.profile.model_dump() | LIMITS | {"memory_namespace": namespace})
            request = RepositoryRunRequest(task=task.id, engine="adaptive", memory_enabled=enabled)
            reader = LangGraphExperience(catalog, (namespace, UPSTREAM_COMMIT), experience) if (
                cell["arm"] == "memory_langgraph") else experience
            memory = ExperienceSession(reader, namespace, UPSTREAM_COMMIT, task.id, run_id,
                                       profile.memory_context_limit) if enabled else None
            events = []

            def emit(kind, data):
                events.append({"kind": kind, "data": data})
                store.emit(run_id, kind, data)

            result = _run_repo(task, cell, output / "workspaces" / run_id, emit, events, budget, run_id, backend,
                               configured=(request, profile), memory=memory)
            recalls = [event["data"] for event in events if event["kind"] == "memory_retrieval"]
            injected = [event["data"] for event in events if event["kind"] == "memory_injected"]
            result["memory"] = {"recalls": len(recalls), "hits": sum(bool(row["candidates"]) for row in recalls),
                                "injections": len(injected),
                                "injected_units": sum(row["estimated_units"] for row in injected),
                                "consolidation_model_calls": 0,
                                "snapshot_sha256": frozen["snapshot_sha256"] if target else None}
            store.finish(run_id, result)
            store.export()
            (output / "provider-summary.json").write_text(json.dumps(budget.summary(), indent=2), encoding="utf-8")
            (output / "provider-requests.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in budget.records()), encoding="utf-8"
            )
            print(json.dumps({"run_id": run_id, "cell": cell, "status": result["status"],
                              "reason": result["reason"], "memory": result["memory"]}), flush=True)
        store.export()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=717)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    run(args.output, args.repository, args.seed, args.limit)


if __name__ == "__main__":
    main()
