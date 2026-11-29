"""Expanded task benchmark with separate native and scripted cohorts."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.cases import CASES, Case
from evaluation.controlled import ControlledAdapter
from evaluation.grader import grade
from evaluation.runner import ENGINES, archive_baseline, historical, summarize
from harness.contracts import Acceptance, RunRequest
from harness.runtime import execute
from harness.sandbox import DockerExecutor, FixtureExecutor

BUDGET = {"wall_time_seconds": 300, "model_call_limit": 24, "repair_limit": 2}
_OPTIONAL_TOOLS = ("HARNESS_MCP_PROJECT_NOTES",)
_SOURCE_PATHS = ("app", "evaluation", "harness", "infra", "prompts", ".dockerignore",
                 "requirements.txt", "requirements-mcp.txt")


def build_matrix(cases: list[Case], engines: list[str], repeats: int, seed: int):
    rows = [(repeat, case, engine) for repeat in range(1, repeats + 1) for case in cases for engine in engines
            if case.cohort == "generation" or engine != "original"]
    random.Random(seed).shuffle(rows)
    return rows


def aggregate(rows: list[dict]) -> dict:
    results = {}
    for cohort in sorted({row["cohort"] for row in rows}):
        results[cohort] = {}
        subset = [row for row in rows if row["cohort"] == cohort]
        for split in ("all", "development", "holdout"):
            group = [row for row in subset if split == "all" or row["split"] == split]
            summary = summarize(group)
            for engine, metrics in summary.items():
                relevant = [row for row in group if row["engine"] == engine]
                costs = [(row.get("model_usage") or {}).get("estimated_cost_usd") for row in relevant]
                metrics["estimated_cost_usd"] = (
                    str(sum(Decimal(amount) for amount in costs)) if all(amount is not None for amount in costs) else None
                )
                metrics["repair_attempts"] = sum(row.get("repair_attempts", 0) for row in relevant)
                metrics["observed_tool_calls"] = sum(row.get("tool_calls", 0) for row in relevant)
                for field in ("pipeline_completed", "public_accepted", "independent_graded",
                              "independent_accepted", "wall_budget_exceeded"):
                    values = [row[field] for row in relevant if row.get(field) is not None]
                    metrics[field] = sum(values) if values else None
                if cohort == "controlled":
                    fault_rows = [row["controlled_fault"] for row in relevant if row.get("controlled_fault")]
                    metrics["controlled_faults"] = {
                        field: sum(fault[field] for fault in fault_rows)
                        for field in ("defect_injected", "tool_fault_requested", "tool_fault_observed",
                                      "tool_read_recovered")
                    }
                metrics["failure_reasons"] = dict(Counter(
                    row["failure_reason"] for row in relevant if row.get("failure_reason")
                ))
            if group:
                results[cohort][split] = summary
    return results


def _controlled_outcome(case: Case, result: dict, events: list[dict]):
    fault = next((index for index, event in enumerate(events)
                  if event["kind"] == "benchmark_fault_injected"
                  and event["data"].get("kind") == "missing_read_target"), None)
    observed = next((index for index, event in enumerate(events)
                     if fault is not None and index > fault and event["kind"] == "tool_failed"
                     and event["data"].get("tool") == "read_file"), None)
    generated_broken = any(event["kind"] == "benchmark_scripted_generation"
                           and event["data"].get("fault") == case.fault
                           and event["data"].get("repair") is False for event in events)
    initial_acceptance = next((event["data"] for event in events
                               if event["kind"] == "independent_acceptance"
                               and event["data"].get("attempt") == 0), None)
    initial_tests_failed = (result.get("generated_tests") or {}).get("failed", 0) > 0
    result["initial_failure"] = generated_broken and bool(
        (initial_acceptance is not None and result.get("initial_failure"))
        or (initial_acceptance is not None and initial_acceptance.get("accepted") is False
            and initial_acceptance.get("exit_code") == 0)
        or result.get("repair_attempts", 0) > 0 or initial_tests_failed
    )
    result["controlled_fault"] = {
        "name": case.fault,
        "defect_injected": generated_broken,
        "tool_fault_requested": fault is not None,
        "tool_fault_observed": observed is not None,
        "tool_read_recovered": observed is not None and any(
            event["kind"] == "tool_finished" and event["data"].get("tool") == "read_file"
            for event in events[observed + 1:]
        ),
    }


def _run_attempt(case: Case, engine: str, mode: str, output: Path, folder: Path, anchor: date,
                 events: list[dict], *, budget: dict | None = None, event_sink=None) -> dict:
    started = time.monotonic()
    request = RunRequest(task=case.domain, mode=mode, engine="hardening" if engine == "original" else engine,
                         **(BUDGET if budget is None else budget))
    deadline = started + request.wall_time_seconds
    spec = case.specification()
    if case.cohort == "generation" and ENGINES.get(engine):
        result = historical(engine, output / "sources" / engine, request, folder, specification=spec,
                            deadline=deadline)
        events.extend(result.pop("events"))
        if event_sink:
            for event in events:
                event_sink(event["kind"], event["data"])
    else:
        def emit(kind, data):
            events.append({"kind": kind, "data": data})
            if event_sink:
                event_sink(kind, data)

        model = ControlledAdapter(case.fault, emit) if case.fault else None
        result = execute(request, folder, emit, specification=spec, model=model,
                         remaining_seconds=deadline - time.monotonic())
    engine_finished = time.monotonic()
    pipeline_completed = result.get("pipeline_status") == "succeeded"
    public_acceptance = Acceptance.model_validate(result["acceptance"])
    public_gate_completed = bool(result["completed"])
    grading_error = None
    if engine_finished >= deadline:
        acceptance = Acceptance(expected=len(case.checks), exit_code=124)
    else:
        try:
            attempt_dir = folder
            if engine == "auto":
                last = result["route_attempts"][-1]
                attempt_dir = folder / "routes" / str(last["attempt"])
            output_root = (attempt_dir / "output" / result["batch_id"]).resolve()
            if not output_root.is_relative_to(folder.resolve()):
                raise ValueError("Unexpected engine output path")
            sandbox = DockerExecutor() if mode == "model" else FixtureExecutor()
            with tempfile.TemporaryDirectory(prefix="expanded-grade-") as temp:
                # The public-accepted adaptive result may live in a repair candidate.
                bundle = folder / "application.zip"
                if bundle.is_file() and public_gate_completed:
                    output_root = Path(temp)
                    with zipfile.ZipFile(bundle) as archive:
                        archive.extractall(output_root)
                acceptance = grade(case, output_root, sandbox, anchor=anchor, deadline=deadline)
        except Exception as error:
            grading_error = type(error).__name__
            exit_code = 124 if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)) else 2
            acceptance = Acceptance(expected=len(case.checks), exit_code=exit_code,
                                    failures=[{"check": "probe", "detail": grading_error}])
    finished = time.monotonic()
    deadline_exceeded = finished >= deadline
    completed = pipeline_completed and acceptance.accepted and not deadline_exceeded
    if completed:
        failure_reason = None
    elif deadline_exceeded:
        failure_reason = "deadline_exhausted"
    elif not pipeline_completed:
        failure_reason = "pipeline_failed"
    elif acceptance.exit_code == 124:
        failure_reason = "independent_probe_timeout"
    elif acceptance.exit_code != 0:
        failure_reason = "independent_probe_failed"
    else:
        failure_reason = "independent_assertions_failed"
    result.update(completed=completed, pipeline_completed=pipeline_completed,
                  public_gate_completed=public_gate_completed, public_accepted=public_acceptance.accepted,
                  public_acceptance=public_acceptance.model_dump(), acceptance=acceptance.model_dump(),
                  independent_graded=acceptance.exit_code == 0, independent_accepted=acceptance.accepted,
                  grading_error_class=grading_error, wall_budget_exceeded=deadline_exceeded,
                  elapsed_ms=round((finished - started) * 1000), failure_reason=failure_reason,
                  engine_elapsed_ms=round((engine_finished - started) * 1000),
                  independent_grade_elapsed_ms=round((finished - engine_finished) * 1000)
                  if engine_finished < deadline else None)
    return result


def _source_digests() -> dict:
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *_SOURCE_PATHS],
        cwd=ROOT_DIR,
    ).decode("utf-8").split("\0")
    digests = {}
    for name in sorted(set(tracked) - {""}):
        path = ROOT_DIR / name
        digests[name] = (hashlib.sha256(path.read_bytes()).hexdigest()
                         if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT_DIR)
                         else None)
    return digests


def _manifest(output: Path, engines: list[str], cases: list[Case], mode: str, repeats: int, seed: int,
              anchor: date, archive_digests: dict[str, str], schedule):
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT_DIR, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT_DIR, text=True).strip()
    data = {
        "schema": "harness-expanded-v2", "commit": commit, "dirty": bool(status),
        "engines": {
            engine: {"generation": ENGINES[engine] or commit,
                     "controlled": None if engine == "original" else commit,
                     "generation_source": "git_archive" if ENGINES[engine] else "working_tree",
                     "controlled_source": None if engine == "original" else "working_tree",
                     "archive_sha256": archive_digests.get(engine)} for engine in engines
        },
        "mode": mode, "repeats": repeats, "seed": seed, "date_anchor": anchor.isoformat(),
        "date_anchor_policy": "per_attempt_utc" if mode == "model" else "per_attempt_host_local",
        "budget": BUDGET, "optional_external_tools": "disabled",
        "isolation": "docker-profile" if mode == "model" else "trusted-fixture-subprocess",
        "cases": [{"id": case.id, "cohort": case.cohort, "split": case.split,
                   "complexity": case.complexity, "spec_sha256": hashlib.sha256(case.specification()).hexdigest(),
                   "case_sha256": hashlib.sha256(json.dumps(asdict(case), sort_keys=True).encode("utf-8")).hexdigest(),
                   "checks": len(case.checks)} for case in cases],
        "inapplicable": [{"engine": "original", "case": case.id,
                          "reason": "Original pinned engine has no comparable controlled repair seam."}
                         for case in cases if case.fault and "original" in engines],
        "digests": _source_digests(),
        "schedule": [{"repeat": repeat, "case": case.id, "engine": engine} for repeat, case, engine in schedule],
        "python": sys.version.split()[0], "platform": platform.platform(),
        "package_versions": dict(sorted((item.metadata["Name"].lower(), item.version)
                                        for item in importlib.metadata.distributions() if item.metadata["Name"])),
    }
    if mode == "model":
        settings = get_settings()
        data["model_settings"] = {role: getattr(settings, f"{role}_model") for role in ("design", "code", "test")}
        data["model_settings"].update(
            code_max_output_tokens=settings.code_max_output_tokens, max_retries=settings.max_retries,
            endpoint_sha256=hashlib.sha256(settings.openai_base_url.encode()).hexdigest()
            if settings.openai_base_url else None,
        )
        pricing = os.getenv("HARNESS_PRICING_FILE")
        data["pricing_sha256"] = hashlib.sha256(Path(pricing).read_bytes()).hexdigest() if pricing else None
        data["docker_image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", "agent-harness-runner:local"],
            text=True, timeout=20).strip()
    (output / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def _date_anchor(mode: str) -> date:
    return datetime.now(timezone.utc).date() if mode == "model" else date.today()


def run_expanded(output: Path, cases: list[Case], engines: list[str], mode: str, repeats: int, seed: int):
    if mode == "model":
        if any(case.fault for case in cases):
            raise ValueError("Model mode only supports the generation cohort.")
        settings = get_settings()
        if not (settings.has_openai_key and all((settings.design_model, settings.code_model, settings.test_model))):
            raise ValueError("Model mode requires OPENAI_API_KEY, DESIGN_MODEL, CODE_MODEL and TEST_MODEL.")
        if not shutil.which("docker"):
            raise ValueError("Model mode requires Docker and its built execution image.")
    if any(os.getenv(key) for key in _OPTIONAL_TOOLS):
        raise ValueError("Unset optional external tools for comparable benchmark arms.")
    schedule = build_matrix(cases, engines, repeats, seed)
    if not schedule:
        raise ValueError("No applicable engine and case combinations.")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    archive_digests = {
        engine: archive_baseline(ENGINES[engine], output / "sources" / engine)
        for engine in engines if ENGINES[engine] and any(case.cohort == "generation" for case in cases)
    }
    _manifest(output, engines, cases, mode, repeats, seed, _date_anchor(mode), archive_digests, schedule)
    rows = []
    with (output / "runs.jsonl").open("w", encoding="utf-8") as journal:
        for schedule_index, (repeat, case, engine) in enumerate(schedule, start=1):
            folder = output / "runs" / f"{repeat}-{case.id}-{engine}"
            folder.mkdir(parents=True)
            events: list[dict] = []
            started = time.monotonic()
            anchor = _date_anchor(mode)
            try:
                result = _run_attempt(case, engine, mode, output, folder, anchor, events)
            except Exception as error:
                elapsed = time.monotonic() - started
                over_budget = elapsed >= BUDGET["wall_time_seconds"]
                timed_out = over_budget or isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
                result = {
                    "completed": False, "error_class": type(error).__name__,
                    "failure_reason": "deadline_exhausted" if timed_out else "engine_error",
                    "elapsed_ms": round(elapsed * 1000), "wall_budget_exceeded": over_budget,
                    "engine_elapsed_ms": round(elapsed * 1000), "independent_grade_elapsed_ms": None,
                    "pipeline_status": None, "pipeline_completed": None, "public_gate_completed": None,
                    "public_acceptance": None, "public_accepted": None,
                    "independent_graded": False, "independent_accepted": False,
                    "acceptance": Acceptance(expected=len(case.checks), exit_code=124 if timed_out else 2).model_dump(),
                }
            if case.fault:
                _controlled_outcome(case, result, events)
            row = {"engine": engine, "task": case.id, "repeat": repeat, "mode": mode, "cohort": case.cohort,
                   "split": case.split, "complexity": case.complexity,
                   "schedule_index": schedule_index, "date_anchor": anchor.isoformat(),
                   "input_sha256": hashlib.sha256(case.specification()).hexdigest(),
                   "tool_calls": sum(event["kind"] in {"tool_finished", "tool_failed"} for event in events), **result}
            rows.append(row)
            journal.write(json.dumps(row, ensure_ascii=False) + "\n")
            journal.flush()
            (folder / "events.json").write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{repeat} {case.id:33} {engine:10} "
                  f"{'PASS' if row['completed'] else row['failure_reason']} {row['elapsed_ms']}ms", flush=True)
    summary = aggregate(rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("fixture", "model"), default="fixture")
    parser.add_argument("--suite", choices=("all", "generation", "controlled"), default="all")
    parser.add_argument("--split", choices=("all", "development", "holdout"), default="all")
    parser.add_argument("--engines", nargs="+", choices=ENGINES, default=list(ENGINES))
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if args.repeats < 1 or len(set(args.engines)) != len(args.engines):
        parser.error("Use a positive repeat count and unique engines.")
    cases = [case for case in CASES.values() if args.suite in ("all", case.cohort)
             and args.split in ("all", case.split) and (args.case is None or case.id in args.case)]
    try:
        run_expanded(args.output, cases, args.engines, args.mode, args.repeats, args.seed)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
