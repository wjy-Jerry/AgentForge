"""Summarize local compatibility experiments using only published arm receipts."""
import argparse
import json
from pathlib import Path


ARMS = ("A-one-shot", "B-minimal", "C-harness")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def token_usage(trajectory):
    dispatched = [row for row in trajectory if row.get("dispatched") is True]
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    missing = 0
    finish_reasons = []
    for row in dispatched:
        response = row["response"]
        usage = response.get("usage")
        if usage is None:
            missing += 1
        else:
            if any(type(usage.get(key)) is not int or usage[key] < 0 for key in totals):
                raise ValueError("Malformed provider token usage")
            if usage["prompt_tokens"] + usage["completion_tokens"] != usage["total_tokens"]:
                raise ValueError("Provider input and output do not sum to total")
            for key in totals:
                totals[key] += usage[key]
        if response.get("choices"):
            finish_reasons.append(response["choices"][0].get("finish_reason"))
    return {"dispatched": len(dispatched), "missing": missing, "known": totals, "finish_reasons": finish_reasons}


def official_verdict(summary, task):
    if summary["task_ids"] != [task]:
        raise ValueError("Official receipt belongs to a different task")
    completed, resolved = set(summary["completed_ids"]), set(summary["resolved_ids"])
    if not resolved <= completed <= {task}:
        raise ValueError("Invalid official receipt")
    return {"completed": task in completed, "resolved": task in resolved}


def summarize(run: Path):
    protocol = read(run / "protocol.json")
    report = {}
    for arm in ARMS:
        folder = run / arm
        if not (folder / "result.json").is_file():
            continue
        result = read(folder / "result.json")
        receipt = folder / "summary.json"
        usage = token_usage(read(folder / "trajectory.json"))
        report[arm] = {"result": result, "usage": usage, "submitted": (folder/"predictions.jsonl").is_file(),
                       "official": official_verdict(read(receipt), protocol["task"]) if receipt.is_file() else None}
    return {"protocol": protocol, "arms": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.run), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
