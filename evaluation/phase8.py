"""Small paired final-integration study. Provider reservations cover every arm."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import random
import time
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.expanded import _source_digests
from evaluation.phase6 import _git, _run_repo
from evaluation.phase6_budget import ProviderBudget
from evaluation.phase6_registry import load_registry
from evaluation.phase6_store import ExperimentStore
from harness.repository_profiles import Profile, RepositoryRunRequest
from harness.repository_sandbox import RepositoryDocker

BUDGET = {"max_calls": 40, "max_tokens": 120000, "max_output_tokens": 2048}
LIMITS = {"wall_time_seconds": 170, "test_timeout": 32, "model_call_limit": 7,
          "model_token_limit": 26000, "tool_call_limit": 24, "repair_limit": 1,
          "context_token_limit": 11000, "require_approval": True}


def schedule(seed):
    def cell(task_id, arm, purpose):
        return {"task_id": task_id, "arm": arm, "mode": "model", "study": purpose,
                "repeat": 1, "split": "development"}

    complex_pair = [cell("chunked-exact", arm, "integration") for arm in ("legacy", "focused", "mini")]
    random.Random(seed).shuffle(complex_pair)
    return [cell("sliced-size", "focused", "integration"), cell("sliced-size", "mini", "integration"), *complex_pair]


def package_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def run(output: Path, repository: Path, seed: int, limit: int | None):
    output, repository = output.resolve(), repository.resolve()
    if output.is_relative_to(ROOT_DIR) or output.is_relative_to(repository):
        raise ValueError("Keep result directories outside both repositories.")
    if _git("status", "--porcelain"):
        raise ValueError("Online evaluation requires a clean, committed source tree.")
    settings = get_settings()
    if not settings.has_openai_key or not all((settings.design_model, settings.code_model, settings.test_model)):
        raise ValueError("All role models and the provider key must be configured.")
    backend = RepositoryDocker()
    cells = schedule(seed)
    registry = load_registry(repository)
    manifest = {
        "schema": "harness-final-paired-v1", "commit": _git("rev-parse", "HEAD"), "source_digests": _source_digests(),
        "seed": seed, "schedule": cells, "docker_image_id": backend.probe(), "provider_limits": BUDGET,
        "task_limits": LIMITS, "task_metadata": {key: registry[key].metadata() for key in ("sliced-size", "chunked-exact")},
        "role_models": [settings.design_model, settings.code_model, settings.test_model],
        "endpoint_sha256": hashlib.sha256((settings.openai_base_url or "").encode()).hexdigest(),
        "official_external_package": {"mini-swe-agent": package_version("mini-swe-agent")},
        "external_policy": "upstream agent loop with our restricted typed operations and shared provider meter",
        "delivery_policy": "no approvals during evaluation; Docker independent grader only",
    }
    with ExperimentStore(output, manifest) as store:
        budget = ProviderBudget(output / "provider-budget.sqlite", **BUDGET)
        budget.recover_interrupted()
        remaining = limit
        for cell in cells:
            if remaining == 0 or budget.summary().get("stop_reason"):
                break
            if not store.pending(cell):
                continue
            run_id = store.begin(cell)
            if remaining is not None:
                remaining -= 1
            task = registry[cell["task_id"]]
            work = output / "workspaces" / run_id
            collected = []

            def emit(kind, event):
                collected.append({"kind": kind, "data": event})
                store.emit(run_id, kind, event)

            start = time.monotonic()
            try:
                if cell["arm"] == "mini":
                    from evaluation.phase8_external import run_external

                    result = run_external(task, work, emit, budget, run_id, backend, limits=LIMITS)
                else:
                    profile = Profile.model_validate(
                        task.profile.model_dump() | LIMITS | {"context_mode": cell["arm"]})
                    request = RepositoryRunRequest(task=task.id, engine="adaptive", memory_enabled=False)
                    result = _run_repo(task, cell, work, emit, collected, budget, run_id, backend,
                                       configured=(request, profile))
            except Exception as exc:
                emit("integration_run_error", {"error": type(exc).__name__})
                result = {"completed": False, "status": "blocked" if isinstance(exc, (ImportError, ModuleNotFoundError))
                          else "failed", "reason": type(exc).__name__}
            result.setdefault("elapsed_ms", round((time.monotonic() - start) * 1000))
            result.setdefault("metrics", {})["cached_tool_reads"] = sum(
                row["kind"] == "repository_tool_cache_hit" for row in collected)
            store.finish(run_id, result)
            store.export()
            (output / "provider-summary.json").write_text(json.dumps(budget.summary(), indent=2), encoding="utf-8")
            (output / "provider-requests.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in budget.records()), encoding="utf-8")
            print(json.dumps({"run_id": run_id, "cell": cell, "status": result.get("status"),
                              "reason": result.get("reason")}), flush=True)
        store.export()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=818)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    run(args.output, args.repository, args.seed, args.limit)


if __name__ == "__main__":
    main()
