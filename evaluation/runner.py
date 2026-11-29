from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import io
import json
import math
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.legacy_driver import _parse
from harness.acceptance import RECORDS, VEHICLES, evaluate
from harness.contracts import Acceptance, RunRequest
from harness.runtime import execute, spec_for
from harness.sandbox import DockerExecutor, FixtureExecutor

A0 = "b07b9350319807d3ad0f45df2e7305e4775620f1"
A1 = "e33724f68247562a11408b4a35d5f491be870e45"
ENGINES = {"original": A0, "hardening": A1, "fixed": None, "adaptive": None}


def archive_baseline(sha: str, destination: Path):
    result = subprocess.run(["git", "archive", "--format=zip", sha], cwd=ROOT_DIR,
                            check=True, capture_output=True, timeout=30)
    with zipfile.ZipFile(io.BytesIO(result.stdout)) as archive:
        archive.extractall(destination)
    return hashlib.sha256(result.stdout).hexdigest()


def historical(engine: str, archive: Path, request: RunRequest, folder: Path, *, specification: bytes | None = None,
               deadline: float | None = None):
    started = time.monotonic()
    if deadline is None:
        deadline = started + request.wall_time_seconds

    def remaining_time():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Historical run exhausted its time budget.")
        return remaining

    folder.mkdir(parents=True, exist_ok=True)
    spec = folder / "spec.md"
    spec.write_bytes(spec_for(request) if specification is None else specification)
    command = [sys.executable, str(Path(__file__).with_name("legacy_driver.py")),
               str(archive), str(folder), str(spec)]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if request.mode == "model":
        settings = get_settings()
        values = {"OPENAI_API_KEY": settings.openai_api_key, "OPENAI_BASE_URL": settings.openai_base_url,
                  "DESIGN_MODEL": settings.design_model, "CODE_MODEL": settings.code_model,
                  "TEST_MODEL": settings.test_model}
        env.update({key: value for key, value in values.items() if value})
        command += ["--model", "--model-call-limit", str(request.model_call_limit)]
    else:
        env.update(OPENAI_API_KEY="", LLM_STRICT="false")
        if engine == "hardening" and request.task == "vehicles":
            command.append("--fixture")
    process = subprocess.run(command, cwd=folder, env=env, capture_output=True,
                             encoding="utf-8", errors="replace", timeout=remaining_time())
    if process.returncode:
        raise RuntimeError(f"Historical driver failed with exit code {process.returncode}.")
    result = _parse(process.stdout)
    output = folder / "output" / result["batch_id"]
    executor = DockerExecutor() if request.mode == "model" else FixtureExecutor()

    def runner(args, cwd, timeout):
        return executor(args, cwd, min(timeout, math.ceil(remaining_time())))

    acceptance = (evaluate(request.task, output, runner) if (output / "src" / "api.py").is_file()
                  else Acceptance(expected=len(RECORDS if request.task == "records" else VEHICLES), exit_code=2))
    return result | {
        "completed": result["pipeline_status"] == "succeeded" and acceptance.accepted,
        "initial_failure": True if result["repair_attempts"] else None,
        "acceptance": acceptance.model_dump(),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }


def summarize(rows: list[dict]):
    summary = {}
    for engine in sorted({row["engine"] for row in rows}):
        attempts = [row for row in rows if row["engine"] == engine]
        count = len(attempts)
        times = sorted(row["elapsed_ms"] for row in attempts)
        completed_times = sorted(row["elapsed_ms"] for row in attempts if row["completed"])
        expected = sum(row["acceptance"]["expected"] for row in attempts)
        passed = sum(row["acceptance"]["passed"] for row in attempts)
        eligible = [row for row in attempts if row.get("initial_failure") is True]
        tokens = [row.get("model_usage") for row in attempts]
        def token_sum(field):
            return sum(item[field] for item in tokens) if all(
                item is not None and item.get(field) is not None for item in tokens
            ) else None
        summary[engine] = {
            "attempts": count,
            "completed": sum(row["completed"] for row in attempts),
            "task_completion_rate": sum(row["completed"] for row in attempts) / count,
            "external_tests_passed": passed,
            "external_tests_expected": expected,
            "external_test_pass_rate": passed / expected if expected else None,
            "median_ms": statistics.median(times),
            "p95_ms": times[math.ceil(0.95 * len(times)) - 1],
            "completed_median_ms": statistics.median(completed_times) if completed_times else None,
            "completed_p95_ms": completed_times[math.ceil(0.95 * len(completed_times)) - 1] if completed_times else None,
            "input_tokens": token_sum("input_tokens"), "output_tokens": token_sum("output_tokens"),
            "usage_missing_runs": sum(row.get("mode", "model") == "model" and
                                      (item is None or item.get("missing_usage_calls", 0) > 0)
                                      for row, item in zip(attempts, tokens)),
            "repair_eligible": len(eligible),
            "repairs_succeeded": sum(row["completed"] for row in eligible),
            "repair_success_rate": sum(row["completed"] for row in eligible) / len(eligible) if eligible else None,
        }
    return summary


def run_matrix(output: Path, mode: str, engines: list[str], tasks: list[str], repeats: int, seed: int, repair_demo: bool):
    output = output.resolve()
    if mode == "model":
        settings = get_settings()
        if not (settings.has_openai_key and all((settings.design_model, settings.code_model, settings.test_model))):
            raise ValueError("Model mode requires OPENAI_API_KEY, DESIGN_MODEL, CODE_MODEL and TEST_MODEL.")
        if not shutil.which("docker"):
            raise ValueError("Model mode requires Docker and the built execution image.")
    output.mkdir(parents=True, exist_ok=False)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT_DIR, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT_DIR, text=True).strip()
    lock = hashlib.sha256((ROOT_DIR / "requirements.txt").read_bytes()).hexdigest()
    matrix = [(number, task, engine) for number in range(1, repeats + 1) for task in tasks for engine in engines]
    random.Random(seed).shuffle(matrix)
    config = {"mode": mode, "engines": {name: commit if repair_demo else ENGINES[name] or commit for name in engines},
              "tasks": tasks, "repeats": repeats, "seed": seed, "repair_demo": repair_demo,
              "budget": {"wall_time_seconds": 300, "model_call_limit": 24, "adaptive_repair_limit": 2},
              "python": sys.version.split()[0], "platform": platform.platform(), "dirty": bool(status),
              "requirements_sha256": lock,
              "package_versions": dict(sorted(
                  (distribution.metadata["Name"].lower(), distribution.version)
                  for distribution in importlib.metadata.distributions() if distribution.metadata["Name"]
              )),
              "acceptance_sha256": hashlib.sha256((ROOT_DIR / "harness/acceptance.py").read_bytes()).hexdigest()}
    if mode == "model":
        config["model_settings"] = {role: getattr(settings, f"{role}_model") for role in ("design", "code", "test")}
        config["docker_image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", "agent-harness-runner:local"],
            text=True, timeout=20).strip()
    (output / "manifest.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    for engine in engines:
        if ENGINES[engine] and not repair_demo:
            archive_baseline(ENGINES[engine], output / "sources" / engine)
    rows = []
    with (output / "runs.jsonl").open("w", encoding="utf-8") as journal:
        for ordinal, task, engine in matrix:
            folder = output / "runs" / f"{ordinal}-{task}-{engine}"
            folder.mkdir(parents=True)
            events: list[dict] = []
            start = time.perf_counter()
            request = RunRequest(task=task, mode=mode, engine="hardening" if engine == "original" else engine,
                                 scenario="repair_demo" if repair_demo else "normal")
            try:
                if ENGINES[engine] and not repair_demo:
                    result = historical(engine, output / "sources" / engine, request, folder)
                    events = result.pop("events")
                else:
                    result = execute(request, folder, lambda event, data: events.append({"kind": event, "data": data}))
                    if repair_demo and engine != "adaptive":
                        result["initial_failure"] = True
            except Exception as exc:
                result = {
                    "completed": False, "error_class": type(exc).__name__,
                    "elapsed_ms": round((time.perf_counter() - start) * 1000),
                    "acceptance": Acceptance(expected=len(RECORDS if task == "records" else VEHICLES), exit_code=2).model_dump(),
                }
            row = {"engine": engine, "task": task, "repeat": ordinal, "mode": mode,
                   "input_sha256": hashlib.sha256(spec_for(request)).hexdigest(), **result}
            rows.append(row)
            journal.write(json.dumps(row, ensure_ascii=False) + "\n")
            journal.flush()
            (folder / "events.json").write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{ordinal} {task:8} {engine:10} {'PASS' if row['completed'] else 'FAIL'} {row['elapsed_ms']}ms", flush=True)
    summary = summarize(rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("fixture", "model"), default="fixture")
    parser.add_argument("--engines", nargs="+", choices=ENGINES, default=list(ENGINES))
    parser.add_argument("--tasks", nargs="+", choices=("records", "vehicles"), default=["records", "vehicles"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--repair-demo", action="store_true",
                        help="Compare current engines on the same controlled records defect.")
    args = parser.parse_args()
    if args.repeats < 1 or len(set(args.engines)) != len(args.engines) or len(set(args.tasks)) != len(args.tasks):
        parser.error("Use a positive repeat count and unique engines/task IDs.")
    if args.repair_demo and (args.mode != "fixture" or args.tasks != ["records"] or "original" in args.engines):
        parser.error("--repair-demo needs fixture mode, --tasks records, and current engines.")
    print(json.dumps(run_matrix(args.output, args.mode, args.engines, args.tasks, args.repeats, args.seed, args.repair_demo), indent=2))


if __name__ == "__main__":
    main()
