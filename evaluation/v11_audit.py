"""Summarize Phase 5–8 live failures from the original ledgers and event exports."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

SIGNALS = {
    "provider_budget_denied", "model_response_invalid", "repository_candidate", "repository_diagnostic",
    "repository_plan", "repository_tool_cache_hit", "repository_tool_started", "context_packed",
    "memory_injected", "route_decision", "external_run_error", "repository_tests", "independent_acceptance",
}


def jsonl(file):
    return [json.loads(line) for line in file.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def trace(row, events, source):
    result = row.get("result") or {}
    usage = result.get("model_usage") or {}
    counters = Counter(event["kind"] for event in events if event["kind"] in SIGNALS)
    observations = [event["data"] for event in events if event["kind"] == "context_packed"]
    tools = Counter((event["data"].get("tool"), event["data"].get("target"))
                    for event in events if event["kind"] == "repository_tool_started")
    return {
        "run_id": row.get("run_id", row.get("id")), "source": source, "cell": row.get("cell"),
        "status": row["status"], "reason": result.get("reason"), "calls": usage.get("calls"),
        "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
        "repairs": (result.get("metrics") or {}).get("repair_iterations", result.get("repairs")),
        "assertions": (result.get("metrics") or {}).get("independent_passed"),
        "events": dict(counters), "context_units": [item["estimated_tokens"] for item in observations],
        "changed_candidates": [event["data"].get("accepted") for event in events
                               if event["kind"] == "repository_candidate"],
        "budget_denials": [event["data"].get("reason") for event in events
                           if event["kind"] == "provider_budget_denied"],
        "repeated_tool_targets": sum(count - 1 for (tool, target), count in tools.items() if tool and target),
        "tests": [{"kind": event["kind"], "exit_code": event["data"].get("exit_code"),
                   "counts": event["data"].get("counts")}
                  for event in events if event["kind"] in {"repository_tests", "independent_acceptance"}],
    }


def review(directory):
    rows = []
    totals = {}
    for kind in ("smoke", "cross", "retest", "confirmed"):
        name = f"phase5-live-{kind}.jsonl"
        _, report = (directory / name).read_text(encoding="utf-8-sig").split("\n", 1)
        row = json.loads(report)
        rows.append(trace(row, row["events"], name))
    totals["phase5"] = {"requests_attempted": sum(row["calls"] for row in rows),
                        "charged_tokens": sum(row["input_tokens"] + row["output_tokens"] for row in rows),
                        "basis": "sum of model usage in the four reports; no shared provider ledger"}
    for phase in (6, 7, 8):
        name = f"phase{phase}-online"
        root = directory / name
        summary = json.loads((root / "provider-summary.json").read_text(encoding="utf-8"))
        totals[f"phase{phase}"] = {key: summary[key] for key in ("requests_attempted", "charged_tokens",
                                                                 "input_tokens", "output_tokens")}
        totals[f"phase{phase}"]["basis"] = f"{name}/provider-summary.json"
        for row in jsonl(root / "runs.jsonl"):
            if row.get("cell", {}).get("mode") == "model":
                event_file = root / "events" / f"{row['run_id']}.jsonl"
                rows.append(trace(row, jsonl(event_file) if event_file.exists() else [], f"{name}/runs.jsonl"))
    return {"totals": totals, "run_count": len(rows), "runs": rows,
            "historical_calls": sum(phase["requests_attempted"] for phase in totals.values()),
            "historical_tokens": sum(phase["charged_tokens"] for phase in totals.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(review(args.history), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
