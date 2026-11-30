"""Run frozen, budgeted software engineering comparisons with separate grading."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import time
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.expanded import _controlled_outcome, _date_anchor, _run_attempt, _source_digests
from evaluation.phase6_registry import load_registry
from evaluation.runner import ENGINES, archive_baseline
from harness.repository_profiles import RepositoryRunRequest
from harness.repository_sandbox import RepositoryDocker
from harness.repository_workflow import model_for, run_repository, tests_summary

SEED = 613
ONLINE_LIMIT = {"max_calls": 100, "max_tokens": 200000, "max_output_tokens": 2048}
REPO_LIMIT = {"model_call_limit": 7, "model_token_limit": 26000, "wall_time_seconds": 160,
              "tool_call_limit": 24, "test_timeout": 32, "repair_limit": 1,
              "context_token_limit": 11000}
GENERATION_LIMIT = {"wall_time_seconds": 160, "model_call_limit": 7, "repair_limit": 1}
REPO_ARMS = {
    "linear": {"engine": "hardening"},
    "fixed": {"engine": "fixed"},
    "adaptive": {"engine": "adaptive"},
    "rules": {"engine": "auto"},
    "assisted": {"engine": "auto", "routing_policy": "assisted"},
    "fifo": {"context_order": "fifo"},
    "fts5": {"retrieval": "fts5"},
    "ast": {"retrieval": "structural"},
    "no_retrieval": {"retrieval": "none"},
    "inline_review": {"review_mode": "inline"},
    "serial_review": {"review_mode": "serial"},
    "parallel_review": {"review_mode": "parallel"},
}


def _cell(task, arm, mode, group, **extra):
    return {"task_id": task, "arm": arm, "mode": mode, "repeat": 1, "study": group, **extra}


def schedule(preset, seed):
    rng = random.Random(seed)
    if preset == "online":
        cells = [_cell("sliced-size", "adaptive", "model", "pilot")]
        blocks = [
            [_cell(task, arm, "model", "routing") for arm in ("linear", "fixed", "adaptive", "rules", "assisted")]
            for task in ("sliced-size", "chunked-exact")
        ]
        blocks.extend([
            [_cell("sliced-size", arm, "model", "context") for arm in ("adaptive", "fifo", "fts5", "ast", "no_retrieval")],
            [_cell("chunked-exact", arm, "model", "review") for arm in
             ("inline_review", "serial_review", "parallel_review")],
            [_cell("windowed-offsets", "adaptive", "model", "holdout")],
        ])
    else:
        cells = []
        blocks = [
            [_cell(task, arm, "fixture", "architecture") for arm in
             ("original", "hardening", "fixed", "adaptive", "auto", "repository")]
            for task in ("records-process-restart", "vehicles-duplicate-across-campus")
        ]
        blocks.extend([
            [_cell("repair-read-failure", f"repair_{limit}", "scripted", "feedback_repair", repair_limit=limit)
             for limit in (0, 1, 2)],
            [_cell("chunked-exact", arm, "fixture", "architecture") for arm in
             ("original", "hardening", "fixed", "adaptive", "auto", "repository")],
        ])
    for block in blocks:
        rng.shuffle(block)
        cells.extend(block)
    return cells


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT_DIR, text=True).strip()


def _static_manifest(preset, seed, registry, image):
    cells = [{**cell, "split": registry[cell["task_id"]].split, "level": registry[cell["task_id"]].level}
             for cell in schedule(preset, seed)]
    commit = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain"))
    if preset == "online" and dirty:
        raise ValueError("Online evaluation requires clean, committed source.")
    settings = get_settings()
    pricing = os.environ.get("HARNESS_PRICING_FILE")
    return {
        "schema": "harness-evaluation-v1", "preset": preset, "commit": commit, "dirty": dirty,
        "digests": _source_digests(), "seed": seed, "schedule": cells,
        "registry": {name: task.metadata() for name, task in sorted(registry.items())},
        "historical_engines": ENGINES, "repository_arms": REPO_ARMS,
        "generation_limits": GENERATION_LIMIT, "repository_limits": REPO_LIMIT, "provider_limits": ONLINE_LIMIT,
        "image_id": image, "python": subprocess.check_output(
            [os.sys.executable, "-V"], text=True).strip(),
        "provider": {**{role: getattr(settings, f"{role}_model") for role in ("design", "code", "test")},
                     "endpoint_sha256": hashlib.sha256((settings.openai_base_url or "").encode()).hexdigest(),
                     "pricing_sha256": hashlib.sha256(Path(pricing).read_bytes()).hexdigest() if pricing else None}
        if preset == "online" else None,
        "holdout_policy": "second Docker grader, after workflow; never passed to model or workflow",
    }


def _repo_policy(arm, profile):
    overrides = dict(REPO_ARMS[arm])
    request = {key: overrides.pop(key) for key in ("engine", "routing_policy") if key in overrides}
    # Force approval for every experiment. The observer scores candidates but cannot publish them.
    return {"engine": "adaptive", **request}, type(profile).model_validate(
        profile.model_dump() | REPO_LIMIT | overrides | {"require_approval": True})


def _grade_candidate(backend, work: Path, event: dict, holdout: Path, timeout: float):
    name = event["directory"]
    if not re.fullmatch(r"candidate-[0-9a-f]{16}", name):
        raise ValueError("Unexpected candidate receipt path.")
    path = work / name
    if path.is_symlink() or not path.is_dir() or path.resolve().parent != work.resolve():
        raise ValueError("Candidate is outside the study workspace.")
    summary = tests_summary(backend.test(path, selector=None, hidden=holdout, timeout=timeout))
    # Names and diagnostics from the grader stay private even if a backend returns them.
    summary.pop("failures", None)
    return summary


def _normalized_score(summary):
    counts = (summary or {}).get("counts") or {}
    if (summary or {}).get("exit_code") not in (0, 1) or not counts.get("tests") or counts.get("errors"):
        return None, None, None
    expected = counts["tests"]
    passed = expected - sum(counts.get(key, 0) for key in ("failures", "skipped", "errors"))
    return summary["passed"] and passed == expected, passed, expected


def _run_repo(task, cell, work, emit, events, budget, run_id, backend, *,
              configured=None, memory=None):
    if task.profile is None or task.holdout is None:
        return {"status": "blocked", "reason": "missing_pinned_repository", "completed": False}
    if task.profile.hidden.resolve() == task.holdout.resolve():
        raise ValueError("Holdout cannot be the feedback test file.")
    if configured is None:
        policy, profile = _repo_policy(cell["arm"], task.profile)
        request = RepositoryRunRequest(task=task.id, **policy)
    else:
        request, profile = configured
    model = model_for(profile, emit, time.perf_counter() + profile.wall_time_seconds, [])
    model.ledger.global_budget = budget
    model.ledger.global_run_id = run_id
    started = time.monotonic()
    outcome = {}
    try:
        outcome = run_repository(request, profile, work, emit, backend=backend, model=model, memory=memory)
    except Exception as exc:
        outcome = {"completed": False, "reason": type(exc).__name__}
        emit("runner_exception", {"error_class": type(exc).__name__})
    receipts = [event["data"] for event in events if event["kind"] == "repository_candidate"]
    # The first and last candidates are scored after the workflow and after its model has stopped.
    first = last = None
    try:
        if receipts:
            if profile.candidate_limit > 1:
                scored = []
                for receipt in receipts:
                    try:
                        scored.append(_grade_candidate(backend, work, receipt, task.holdout, profile.test_timeout))
                    except Exception as error:
                        emit("heldout_candidate_error", {"directory": receipt["directory"],
                                                         "error_class": type(error).__name__})
                        scored.append(None)
                first, last = scored[0], scored[-1]
                emit("heldout_candidates", {"candidates": [
                    {"directory": receipt["directory"], "score": score}
                    for receipt, score in zip(receipts, scored, strict=True)]})
            else:
                first = _grade_candidate(backend, work, receipts[0], task.holdout, profile.test_timeout)
                last = first if len(receipts) == 1 else _grade_candidate(
                    backend, work, receipts[-1], task.holdout, profile.test_timeout)
            emit("heldout_evaluation", {"first": first, "last": last})
    except Exception as exc:
        emit("heldout_error", {"error_class": type(exc).__name__})
    first_pass, _, _ = _normalized_score(first)
    if first_pass is not None:
        initial = receipts[0]["verification"]
        first_pass = first_pass and initial["acceptance"]["passed"] and not initial["new_failures"]
    passed, independent_passed, independent_expected = _normalized_score(last)
    gate = bool(outcome.get("waiting_approval"))
    success = gate and passed is True
    last_verdict = receipts[-1]["verification"] if receipts else {}
    usage = model.usage()
    gate_state = budget.summary()
    budget_denied = next((event["data"]["reason"] for event in events
                          if event["kind"] == "provider_budget_denied"), None)
    reason = None if success else budget_denied or outcome.get("reason") or (
        "heldout_failed" if passed is False else "heldout_ungraded" if passed is None else "delivery_gate_failed")
    status = ("succeeded" if success else "budget_exhausted" if budget_denied
              else "timeout" if reason == "TimeoutError" or (last or {}).get("exit_code") == 124
              else "failed")
    escalated = sum(event["kind"] == "route_decision" for event in events) > 1
    return {**outcome, "completed": success, "status": status, "reason": reason, "model_usage": usage,
            "elapsed_ms": round((time.monotonic() - started) * 1000), "heldout_first": first, "heldout_final": last,
            "provider_budget_stop": gate_state.get("stop_reason"),
            "metrics": {
                "first_pass_success": first_pass, "independent_success": passed,
                "independent_passed": independent_passed, "independent_expected": independent_expected,
                "public_success": last_verdict.get("tests", {}).get("passed"),
                "regression_failed": bool(last_verdict.get("new_failures")) if receipts else None,
                "tool_calls": sum(event["kind"] == "repository_tool_started" for event in events),
                "repair_iterations": outcome.get("repairs", 0),
                "strategy_escalated": escalated,
                "escalation_success": success if escalated else None,
                "invalid_model_response": any(event["kind"] == "model_response_invalid" for event in events),
                "context_units": sum(event["data"]["estimated_tokens"] for event in events
                                     if event["kind"] == "context_packed"),
                "context_items_dropped": sum(item["disposition"] in ("dropped", "truncated")
                                              for event in events if event["kind"] == "context_packed"
                                              for item in event["data"]["items"]),
            }}


def _run_generation(task, cell, work, output, emit):
    event_log = []
    arm = cell["arm"]
    engine = "adaptive" if arm.startswith("repair_") else arm
    limits = GENERATION_LIMIT | ({"repair_limit": cell["repair_limit"]} if "repair_limit" in cell else {})
    result = _run_attempt(task.case, engine, "fixture", output, work, _date_anchor("fixture"),
                          event_log, budget=limits, event_sink=emit)
    if cell["mode"] == "scripted":
        _controlled_outcome(task.case, result, event_log)
    result["reason"] = result.get("failure_reason")
    fault = result.get("controlled_fault") or {}
    generated = result.get("generated_tests") or {}
    result["metrics"] = {"independent_success": result["independent_accepted"],
                         "public_success": (generated.get("total", generated.get("passed", 0)) > 0
                                            and generated.get("failed", 0) == generated.get("errors", 0) == 0)
                         if generated else None,
                         "fault_observed": fault.get("tool_fault_observed"),
                         "fault_recovered": bool(fault.get("tool_read_recovered") and result["completed"])
                         if fault.get("tool_fault_observed") else None,
                         "tool_calls": sum(event["kind"] in ("tool_started", "tool_denied") for event in event_log)}
    return result


def compatibility(task, cell):
    if task.kind == "repository" and cell["arm"] in {"original", "hardening", "fixed", "adaptive", "auto"}:
        if cell["mode"] != "model":
            return "generation engine cannot edit a pinned repository"
    if cell["arm"] == "repository":
        return "repository engine requires an existing repository task and online mode"
    if cell["mode"] not in task.modes:
        return "execution mode is not available for this task"
    return None


def run(output, repository, preset, seed, limit, retry_failed):
    from evaluation.phase6_budget import ProviderBudget
    from evaluation.phase6_store import ExperimentStore

    output = output.resolve()
    if output.is_relative_to(ROOT_DIR) or (repository and output.is_relative_to(repository.resolve())):
        raise ValueError("The evaluation output must be outside both source repositories.")
    registry = load_registry(repository)
    if os.environ.get("HARNESS_MCP_PROJECT_NOTES"):
        raise ValueError("Disable external project tools for this comparison.")
    backend = RepositoryDocker() if preset == "online" else None
    image = backend.probe() if backend else None
    manifest = _static_manifest(preset, seed, registry, image)
    with ExperimentStore(output, manifest) as store:
        provider = ProviderBudget(output / "provider-budget.sqlite", **ONLINE_LIMIT) if backend else None
        if provider:
            provider.recover_interrupted()
        if preset == "offline":
            for engine in ("original", "hardening"):
                archive = output / "sources" / engine
                if not archive.is_dir():
                    archive_baseline(ENGINES[engine], archive)
        admitted = 0
        for cell in manifest["schedule"]:
            if limit is not None and admitted >= limit:
                break
            if not store.pending(cell, rerun_failed=retry_failed):
                continue
            if provider and provider.summary().get("stop_reason"):
                break
            task = registry[cell["task_id"]]
            run_id = store.begin(cell)
            admitted += 1
            events = []

            def emit(kind, data):
                events.append({"kind": kind, "data": data})
                store.emit(run_id, kind, data)

            work = output / "workspaces" / run_id
            reason = compatibility(task, cell)
            started = time.monotonic()
            try:
                result = ({"status": "inapplicable", "completed": None, "reason": reason} if reason
                          else _run_repo(task, cell, work, emit, events, provider, run_id, backend)
                          if task.kind == "repository" else _run_generation(task, cell, work, output, emit))
            except Exception as exc:
                emit("runner_exception", {"error_class": type(exc).__name__})
                result = {"status": "timeout" if isinstance(exc, TimeoutError) else "failed",
                          "completed": False, "reason": type(exc).__name__}
            result.setdefault("elapsed_ms", round((time.monotonic() - started) * 1000))
            store.finish(run_id, result)
            print(json.dumps({"run_id": run_id, "cell": cell, "reason": result.get("reason"),
                              "completed": result.get("completed")}), flush=True)
            store.export()
            if provider:
                (output / "provider-summary.json").write_text(json.dumps(provider.summary(), indent=2), encoding="utf-8")
                (output / "provider-requests.jsonl").write_text(
                    "".join(json.dumps(record) + "\n" for record in provider.records()), encoding="utf-8")
                if result.get("reason") in {"global_call_limit", "global_token_limit"} or (
                    cell["study"] == "pilot" and result.get("status") in {"blocked", "budget_exhausted"}
                ):
                    break
        store.export()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--preset", choices=("offline", "online"), default="offline")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--limit", type=int, help="Run at most this many pending cells; repeat command to continue.")
    parser.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")
    if args.preset == "online" and args.repository is None:
        parser.error("Online evaluation needs a pinned local public repository checkout.")
    run(args.output, args.repository, args.preset, args.seed, args.limit, args.retry_failed)


if __name__ == "__main__":
    main()
