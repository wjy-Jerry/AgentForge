"""Freeze matched repair, budget, and external comparator cells before live execution."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.phase6 import _git, _run_repo
from evaluation.phase6_budget import ProviderBudget
from evaluation.phase6_store import ExperimentStore, _atomic
from evaluation.phase8 import LIMITS, package_version
from evaluation.phase8_external import run_external
from harness.repository_profiles import RepositoryRunRequest
from harness.repository_sandbox import RepositoryDocker

BANDS = {
    "tight": {"model_call_limit": 5, "model_token_limit": 22000},
    "moderate": {"model_call_limit": 8, "model_token_limit": 32000},
}


def schedule(task_ids, reproducible, seed, *, include_mini=False):
    randomizer = random.Random(seed)
    cells = []
    for task_id in sorted(task_ids):
        for band in BANDS:
            arms = ["control", "full"]
            if band == "moderate":
                arms.extend(["localize", "reproduce" if task_id in reproducible else "alternate"])
                if include_mini:
                    arms.append("mini")
            block = [{"task_id": task_id, "arm": arm, "band": band, "split": "holdout", "mode": "model",
                      "study": f"advanced_repair_{band}", "repeat": 1} for arm in arms]
            randomizer.shuffle(block)
            cells.extend(block)
    return cells


def profile_for(base, cell):
    arm = cell["arm"]
    return type(base).model_validate(base.model_dump() | LIMITS | BANDS[cell["band"]] | {
        "fault_localization": arm in {"localize", "reproduce", "alternate", "full"},
        "reproduce_bug": base.reproduce_bug and arm in {"reproduce", "full"},
        "candidate_limit": 2 if arm in {"alternate", "full"} else 1,
        "repair_edit_in_place": arm == "full",
        "memory_namespace": None,
    })


def run(output, tasks, task_metadata, cells, *, seed, limits, limit):
    output = output.resolve()
    if any(output.is_relative_to(path) for path in (ROOT_DIR, *(task.profile.source.resolve() for task in tasks.values()))):
        raise ValueError("Store the evaluation outside all source checkouts.")
    if _git("status", "--porcelain"):
        raise ValueError("Online evaluation requires a clean, committed source tree.")
    settings = get_settings()
    models = (settings.design_model, settings.code_model, settings.test_model)
    if not settings.has_openai_key or not all(models) or len(set(models)) != 1:
        raise ValueError("Configure one authorized model for all roles.")
    backend = RepositoryDocker()
    settings_hash = hashlib.sha256((settings.openai_base_url or "").encode()).hexdigest()
    comparator = package_version("mini-swe-agent")
    manifest = {"schema": "agentforge-advanced-repair-v1", "commit": _git("rev-parse", "HEAD"), "seed": seed,
                "schedule": cells, "registry": task_metadata, "shared_limits": limits, "bands": BANDS,
                "common_profile_limits": LIMITS, "provider_model": models[0], "endpoint_sha256": settings_hash,
                "image_id": backend.probe(), "optional_mini_swe_agent": comparator,
                "holdout_policy": "score after model execution. No hidden feedback enters any candidate."}
    with ExperimentStore(output, manifest) as store:
        budget = ProviderBudget(output / "provider-budget.sqlite", **limits)
        budget.recover_interrupted()
        for cell in cells:
            available = budget.summary()
            if limit == 0 or available["stop_reason"] or available["remaining_calls"] <= 0:
                break
            if not store.pending(cell):
                continue
            run_id = store.begin(cell)
            if limit is not None:
                limit -= 1
            events = []

            def emit(kind, data):
                events.append({"kind": kind, "data": data})
                store.emit(run_id, kind, data)

            task = tasks[cell["task_id"]]
            work = output / "workspaces" / run_id
            started = time.monotonic()
            try:
                if cell["arm"] == "mini":
                    result = run_external(task, work, emit, budget, run_id, backend,
                                          limits=LIMITS | BANDS[cell["band"]], compact_history=True, budget_aware=True)
                else:
                    request = RepositoryRunRequest(task=task.id, engine="adaptive")
                    result = _run_repo(task, cell, work, emit, events, budget, run_id, backend,
                                       configured=(request, profile_for(task.profile, cell)))
            except Exception as error:
                emit("advanced_repair_error", {"error_class": type(error).__name__})
                result = {"status": "blocked", "reason": type(error).__name__, "completed": False}
            result.setdefault("elapsed_ms", round((time.monotonic() - started) * 1000))
            result.setdefault("metrics", {}).update({
                "verified_candidates": sum(event["kind"] == "repository_candidate" for event in events),
                "baseline_reproduced": (result.get("reproduction") or {}).get("baseline") == "mismatch"
                if (result.get("reproduction") or {}).get("baseline") else None,
            })
            store.finish(run_id, result)
            store.export()
            _atomic(output / "provider-summary.json", json.dumps(budget.summary(), indent=2) + "\n")
            _atomic(output / "provider-requests.jsonl", "".join(json.dumps(row) + "\n" for row in budget.records()))
        store.export()


def main():
    from evaluation.advanced_tasks import advanced_task_metadata, advanced_tasks

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--more-itertools", required=True, type=Path)
    parser.add_argument("--packaging", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=6138)
    parser.add_argument("--include-mini", action="store_true")
    parser.add_argument("--online", action="store_true", help="Use only with a verified provider allowance.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-calls", type=int)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.online and not (args.output and args.max_calls and args.max_tokens):
        parser.error("Provide the output and both verified global limits for online execution.")
    if args.limit is not None and args.limit < 1:
        parser.error("The cell limit must be positive.")
    tasks = advanced_tasks(args.more_itertools, args.packaging)
    cells = schedule(tasks, {task.id for task in tasks.values() if task.profile.reproduce_bug}, args.seed,
                     include_mini=args.include_mini)
    metadata = {task.id: advanced_task_metadata(task) for task in tasks.values()}
    if not args.online:
        print(json.dumps({"tasks": metadata, "schedule": cells, "bands": BANDS}, indent=2))
        return
    if not 1 <= args.max_calls <= 100 or not 1 <= args.max_tokens <= 200000:
        parser.error("Global limits exceed the shared provider ledger ceilings.")
    run(args.output, tasks, metadata, cells, seed=args.seed, limit=args.limit,
        limits={"max_calls": args.max_calls, "max_tokens": args.max_tokens, "max_output_tokens": 2048})


if __name__ == "__main__":
    main()
