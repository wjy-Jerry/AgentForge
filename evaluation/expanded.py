"""Expanded task benchmark with separate native and scripted cohorts."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from datetime import date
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
                metrics["failure_reasons"] = dict(Counter(
                    row["failure_reason"] for row in relevant if row["failure_reason"]
                ))
            if group:
                results[cohort][split] = summary
    return results


def _run_attempt(case: Case, engine: str, mode: str, output: Path, folder: Path, anchor: date,
                 events: list[dict]) -> dict:
    request = RunRequest(task=case.domain, mode=mode, engine="hardening" if engine == "original" else engine,
                         **BUDGET)
    started = time.monotonic()
    spec = case.specification()
    if case.cohort == "generation" and ENGINES[engine]:
        result = historical(engine, output / "sources" / engine, request, folder, specification=spec)
        events.extend(result.pop("events"))
    else:
        def emit(kind, data):
            events.append({"kind": kind, "data": data})

        model = ControlledAdapter(case.fault, emit) if case.fault else None
        result = execute(request, folder, emit, specification=spec, model=model)
    pipeline_completed = bool(result["completed"])
    deadline = started + request.wall_time_seconds
    sandbox = DockerExecutor() if mode == "model" else FixtureExecutor()
    output_root = (folder / "output" / result["batch_id"]).resolve()
    if not output_root.is_relative_to(folder.resolve()):
        raise ValueError("Unexpected engine output path")
    with tempfile.TemporaryDirectory(prefix="expanded-grade-") as temp:
        # The public-accepted adaptive result may live in a repair candidate.
        # Read the selected artifact, never re-grade an earlier attempt.
        bundle = folder / "application.zip"
        if bundle.is_file() and pipeline_completed:
            output_root = Path(temp)
            with zipfile.ZipFile(bundle) as archive:
                archive.extractall(output_root)
        acceptance = grade(case, output_root, sandbox, anchor=anchor, deadline=deadline)
    completed = pipeline_completed and acceptance.accepted
    failure_reason = (None if completed else "deadline_exhausted" if acceptance.exit_code == 124
                      else "pipeline_failed" if not pipeline_completed else "independent_assertions_failed")
    result.update(completed=completed, pipeline_completed=pipeline_completed,
                  public_acceptance=result["acceptance"], acceptance=acceptance.model_dump(),
                  elapsed_ms=round((time.monotonic() - started) * 1000), failure_reason=failure_reason)
    if case.fault:
        # Derive eligibility from real validation events or the recorded
        # orchestrator outcome. An engine crash is not a successful injection.
        initial_acceptance = next((event["data"] for event in events
                                  if event["kind"] == "independent_acceptance"
                                  and event["data"].get("attempt") == 0), None)
        generated_broken = any(event["kind"] == "benchmark_scripted_generation"
                               and not event["data"]["repair"] for event in events)
        result["initial_failure"] = bool(
            (initial_acceptance is not None and result.get("initial_failure"))
            or generated_broken and result.get("repair_attempts", 0) > 0
            or generated_broken and result.get("generated_tests")
            and result["generated_tests"].get("failed", 0) > 0
        )
    return result


def _manifest(output: Path, engines: list[str], cases: list[Case], mode: str, repeats: int, seed: int, anchor: date):
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT_DIR, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT_DIR, text=True).strip()
    files = [ROOT_DIR / "requirements.txt", ROOT_DIR / "harness" / "acceptance.py",
             *(Path(__file__).with_name(name) for name in ("cases.py", "grader.py", "controlled.py", "expanded.py"))]
    data = {
        "schema": "harness-expanded-v1", "commit": commit, "dirty": bool(status),
        "engines": {engine: {"generation": ENGINES[engine] or commit,
                             "controlled": None if engine == "original" else commit} for engine in engines},
        "mode": mode, "repeats": repeats, "seed": seed, "date_anchor": anchor.isoformat(),
        "budget": BUDGET, "optional_external_tools": "disabled",
        "isolation": "docker-profile" if mode == "model" else "trusted-fixture-subprocess",
        "cases": [{"id": case.id, "cohort": case.cohort, "split": case.split,
                   "complexity": case.complexity, "spec_sha256": hashlib.sha256(case.specification()).hexdigest(),
                   "checks": len(case.checks)} for case in cases],
        "inapplicable": [{"engine": "original", "case": case.id,
                          "reason": "Original pinned engine has no comparable controlled repair seam."}
                         for case in cases if case.fault and "original" in engines],
        "digests": {path.relative_to(ROOT_DIR).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in files},
        "python": sys.version.split()[0], "platform": sys.platform,
        "package_versions": dict(sorted((item.metadata["Name"].lower(), item.version)
                                        for item in importlib.metadata.distributions() if item.metadata["Name"])),
    }
    if mode == "model":
        settings = get_settings()
        data["model_settings"] = {role: getattr(settings, f"{role}_model") for role in ("design", "code", "test")}
        data["docker_image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", "agent-harness-runner:local"],
            text=True, timeout=20).strip()
    (output / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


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
    anchor = date.today()
    _manifest(output, engines, cases, mode, repeats, seed, anchor)
    for engine in engines:
        if ENGINES[engine] and any(case.cohort == "generation" for case in cases):
            archive_baseline(ENGINES[engine], output / "sources" / engine)
    rows = []
    with (output / "runs.jsonl").open("w", encoding="utf-8") as journal:
        for repeat, case, engine in schedule:
            folder = output / "runs" / f"{repeat}-{case.id}-{engine}"
            folder.mkdir(parents=True)
            events: list[dict] = []
            started = time.monotonic()
            try:
                result = _run_attempt(case, engine, mode, output, folder, anchor, events)
            except Exception as error:
                result = {
                    "completed": False, "error_class": type(error).__name__,
                    "failure_reason": "deadline_exhausted" if isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
                    else "engine_error",
                    "elapsed_ms": round((time.monotonic() - started) * 1000),
                    "acceptance": Acceptance(expected=len(case.checks), exit_code=2).model_dump(),
                }
            row = {"engine": engine, "task": case.id, "repeat": repeat, "mode": mode, "cohort": case.cohort,
                   "split": case.split, "complexity": case.complexity,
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
