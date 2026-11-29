"""Paired Phase 4 routing experiment with raw runtime events."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import subprocess
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import median

from app.config import ROOT_DIR, get_settings
from app.validators.artifacts import SMOKE_SCRIPT
from evaluation.expanded import BUDGET, _source_digests
from harness.contracts import RunRequest
from harness.runtime import execute, spec_for
from harness.sandbox import FixtureExecutor

CASES = {
    "records": ("records", "normal", False),
    "vehicles": ("vehicles", "normal", False),
    "repair-demo": ("records", "repair_demo", False),
    "startup-fault": ("records", "normal", True),
}
CONTROLS = {
    "records": ("hardening", "fixed"),
    "vehicles": ("fixed", "adaptive"),
    "repair-demo": ("fixed", "adaptive"),
    "startup-fault": ("fixed",),
}


class ScriptedAdvisor:
    """Frozen baseline advice with no access to evaluator fault labels."""

    def __init__(self, task: str, scenario: str):
        self.strategy = "adaptive" if scenario == "repair_demo" else "parallel" if task == "vehicles" else "fixed"
        self.calls = 0

    def generate_json(self, **kwargs):
        self.calls += 1
        return kwargs["schema"](strategy=self.strategy)


def build_matrix(cases, repeats: int, seed: int):
    schedule = [
        (case, policy, repeat)
        for repeat in range(1, repeats + 1)
        for case in cases
        for policy in ("rules", "assisted", *CONTROLS[case])
    ]
    random.Random(seed).shuffle(schedule)
    return schedule


def _attempt(output: Path, case: str, policy: str, repeat: int, mode: str):
    task, scenario, inject_fault = CASES[case]
    automatic = policy in {"rules", "assisted"}
    request = RunRequest(
        task=task, mode=mode, scenario=scenario,
        engine="auto" if automatic else policy,
        routing_policy="assisted" if policy == "assisted" else "rules",
        **BUDGET,
    )
    advisor = ScriptedAdvisor(task, scenario) if mode == "fixture" and policy == "assisted" else None
    fault_count = 0
    route_attempt = 1
    events = []
    started = time.monotonic()

    def emit(kind, data):
        nonlocal route_attempt
        if kind == "route_decision":
            route_attempt = data["attempt"]
        events.append({"elapsed_ms": round((time.monotonic() - started) * 1000), "kind": kind, "data": data})

    sandbox = None
    if inject_fault:
        delegate = FixtureExecutor()

        def sandbox(command, cwd, timeout):
            nonlocal fault_count
            if route_attempt == 1 and command[1:] == ["-c", SMOKE_SCRIPT]:
                fault_count += 1
                emit("benchmark_fault_injected", {"kind": "first_attempt_startup_unavailable", "attempt": route_attempt})
                return subprocess.CompletedProcess(command, 1, "Injected transient startup failure.", "")
            return delegate(command, cwd, timeout)

    folder = output / f"{case}-{policy}-{repeat}"
    error_class = None
    try:
        result = execute(request, folder, emit, sandbox=sandbox, routing_advisor=advisor)
    except Exception as error:
        result = {}
        error_class = type(error).__name__
    wall_ms = round((time.monotonic() - started) * 1000)
    row = {
        "case": case, "policy": policy, "mode": mode, "repeat": repeat,
        "advisor": ("scripted" if advisor else "provider") if policy == "assisted" else None,
        "scripted_advice_calls": advisor.calls if advisor else 0,
        "completed": bool(result.get("completed")),
        "acceptance": result.get("acceptance"),
        "pipeline_status": result.get("pipeline_status"),
        "repair_attempts": result.get("repair_attempts"),
        "generated_tests": result.get("generated_tests"),
        "wall_ms": wall_ms,
        "model_usage": result.get("model_usage"),
        "provider_calls_observed": sum(event["kind"] == "model_call" for event in events) if mode == "model" else 0,
        "tool_attempts": sum(event["kind"] == "tool_started" for event in events),
        "execution_spans": sum(event["kind"] == "execution_started" for event in events),
        "decision_path": [event["data"]["strategy"] for event in events if event["kind"] == "route_decision"],
        "route_attempts": result.get("route_attempts", []),
        "injected_startup_failures": fault_count,
        "error_class": error_class,
        "events": f"{folder.name}.events.jsonl",
    }
    row["fault_recovered"] = bool(fault_count and row["completed"] and len(row["decision_path"]) > 1)
    (output / row["events"]).write_text(
        "".join(json.dumps(event, ensure_ascii=False, default=str) + "\n" for event in events), encoding="utf-8"
    )
    return row


def summarize(rows):
    result = {}
    for policy in dict.fromkeys(row["policy"] for row in rows):
        attempts = [row for row in rows if row["policy"] == policy]
        usage = [row["model_usage"] or {} for row in attempts]

        def aggregate_usage(field, convert):
            values = [item.get(field) for item in usage]
            if not all(value is not None for value in values):
                return None
            total = sum(map(convert, values))
            return str(total) if convert is Decimal else total

        result[policy] = {
            "completed": sum(row["completed"] for row in attempts),
            "attempted": len(attempts),
            "case_counts": dict(Counter(row["case"] for row in attempts)),
            "fault_recovered": sum(row["fault_recovered"] for row in attempts),
            "median_wall_ms": median(row["wall_ms"] for row in attempts),
            "provider_calls_observed": sum(row["provider_calls_observed"] for row in attempts),
            "input_tokens": aggregate_usage("input_tokens", int),
            "output_tokens": aggregate_usage("output_tokens", int),
            "estimated_cost_usd": aggregate_usage("estimated_cost_usd", Decimal),
        }
    return result


def paired_comparison(rows):
    by_pair = {(row["case"], row["repeat"], row["policy"]): row for row in rows}
    pairs = []
    for (case, repeat, policy), rule in sorted(by_pair.items()):
        if policy == "rules" and (case, repeat, "assisted") in by_pair:
            assisted = by_pair[case, repeat, "assisted"]
            pairs.append({
                "case": case, "repeat": repeat,
                "rules_completed": rule["completed"], "assisted_completed": assisted["completed"],
                "assisted_minus_rules_wall_ms": assisted["wall_ms"] - rule["wall_ms"],
                "rules_path": rule["decision_path"], "assisted_path": assisted["decision_path"],
            })
    return pairs


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT_DIR, text=True).strip()


def run(output: Path, mode: str, cases, repeats: int, seed: int):
    if mode == "model":
        settings = get_settings()
        if not (settings.has_openai_key and all((settings.design_model, settings.code_model, settings.test_model))):
            raise ValueError("Model experiment needs OPENAI_API_KEY, DESIGN_MODEL, CODE_MODEL and TEST_MODEL.")
        if any(CASES[case][1:] != ("normal", False) for case in cases):
            raise ValueError("Model experiment supports clean cases only.")
    if not cases or len(set(cases)) != len(cases) or repeats < 1:
        raise ValueError("Provide unique cases and a positive repeat count.")
    output.mkdir(parents=True, exist_ok=False)
    schedule = build_matrix(cases, repeats, seed)
    manifest = {
        "schema": "harness-routing-v1", "mode": mode, "commit": _git("rev-parse", "HEAD"),
        "dirty": bool(_git("status", "--porcelain")), "source_sha256": _source_digests(),
        "python": platform.python_version(), "platform": platform.platform(), "seed": seed, "repeats": repeats,
        "budgets": BUDGET, "schedule": schedule,
        "spec_sha256": {
            case: hashlib.sha256(spec_for(RunRequest(task=CASES[case][0]))).hexdigest() for case in cases
        },
        "fault_scope": "Every startup check during the first strategy only. Fixed controls have no fallback.",
        "grading": "Controller-side HTTP acceptance used by the delivered runtime.",
    }
    if mode == "model":
        manifest["role_models"] = {
            role: getattr(settings, f"{role}_model") for role in ("design", "code", "test")
        }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rows = []
    with (output / "runs.jsonl").open("w", encoding="utf-8") as stream:
        for case, policy, repeat in schedule:
            row = _attempt(output, case, policy, repeat, mode)
            rows.append(row)
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            stream.flush()
    summary = {"policies": summarize(rows), "paired_rule_vs_assisted": paired_comparison(rows)}
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("fixture", "model"), default="fixture")
    parser.add_argument("--case", choices=tuple(CASES), action="append")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args()
    cases = args.case or (tuple(CASES) if args.mode == "fixture" else ("records", "vehicles"))
    print(json.dumps(run(args.output, args.mode, cases, args.repeats, args.seed), indent=2))


if __name__ == "__main__":
    main()


