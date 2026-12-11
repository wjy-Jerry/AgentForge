"""Score pinned Lite or Verified predictions with the independent grader."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from evaluation.swe_lite_manifest import (
    COMMIT, LITE, PUBLIC_FIELDS, VERIFIED, VERIFIED_REVISION, VERIFIED_SHA256,
    prediction_rows, public_tasks, read_dataset, verified_holdout,
)


def load_scoring_rows(arrow, manifest):
    dataset = manifest.get("dataset")

    if (
        dataset not in {LITE, VERIFIED}
        or manifest.get("source_split") != "test"
        or not COMMIT.fullmatch(manifest.get("revision", ""))
    ):
        raise ValueError("Expected a pinned SWE-bench Lite or Verified test manifest")
    raw = arrow.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    digest_key = "source_parquet_sha256" if dataset == VERIFIED else "source_arrow_sha256"
    if digest != manifest.get(digest_key):
        raise ValueError("Scoring dataset SHA-256 differs from the frozen manifest")
    if dataset == VERIFIED and (manifest["revision"] != VERIFIED_REVISION or digest != VERIFIED_SHA256):
        raise ValueError("Verified data differs from the pinned dataset revision or SHA-256")
    rows = read_dataset(raw, dataset)
    select = verified_holdout if dataset == VERIFIED else public_tasks
    if select(rows.select(list(PUBLIC_FIELDS)).to_pylist()) != manifest.get("tasks"):
        raise ValueError("Manifest tasks differ from the frozen dataset selection")
    return rows


def grade(arrow, manifest, ids, output, *, predictions=None, empty_control=False):
    if empty_control and predictions is not None:
        raise ValueError("The empty control generates its own predictions")
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Provide distinct task IDs")
    tasks = [task for task in manifest["tasks"] if task["instance_id"] in ids]
    if len(tasks) != len(ids):
        raise ValueError("Requested task is outside the frozen manifest")
    envi = os.environ.copy()
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "LLM_API_KEY", "HF_TOKEN"):
        envi.pop(name, None)
    envi.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1", PYTHON_DOTENV_DISABLED="1")
    root = str(Path(__file__).resolve().parents[1])
    envi["PYTHONPATH"] = os.pathsep.join(filter(None, [root, envi.get("PYTHONPATH", "")]))

    if empty_control:
        mode, label = "predictions.jsonl", "empty-control"
        normalized = [
            {"instance_id": task_id, "model_name_or_path": label, "model_patch": ""}
            for task_id in ids
        ]
    elif predictions is None:
        mode, label = "gold", "gold"
        normalized = []
    else:
        input_rows = [json.loads(line) for line in predictions.read_text(encoding="utf-8").splitlines()]
        if not input_rows:
            raise ValueError("No predictions to grade")
        labels = {row["model_name_or_path"] for row in input_rows}
        if len(labels) != 1:
            raise ValueError("Expected one prediction arm per scorer run")
        label = labels.pop()
        patches = {row["instance_id"]: row["model_patch"].encode("utf-8") for row in input_rows}
        if len(patches) != len(input_rows):
            raise ValueError("Repeated prediction instance")
        normalized = list(prediction_rows(tasks, patches, label))
        mode = "predictions.jsonl"

    rows = load_scoring_rows(arrow, manifest).to_pylist()
    scoring_rows = [row for row in rows if row["instance_id"] in ids]
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    (output / "scoring.json").write_text(json.dumps(scoring_rows), encoding="ascii")
    if normalized:
        (output / mode).write_text(
            "".join(json.dumps(row) + "\n" for row in normalized), encoding="utf-8"
        )
    command = [
        sys.executable, "-m", "evaluation.v11_swebench_grade",
        "--dataset_name", "scoring.json", "--split", "test",
        "--instance_ids", *ids, "--predictions_path", mode,
        "--run_id", "agentforge-lite", "--max_workers", "1", "--timeout", "120",
        "--cache_level", "instance",
    ]
    with (output / "grader.log").open("wb") as log:
        result = subprocess.run(command, cwd=output, env=envi, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"Official grader exited {result.returncode}. See {output / 'grader.log'}")
    report = json.loads((output / f"{label}.agentforge-lite.json").read_text(encoding="utf-8"))
    resolved = set(report["resolved_ids"])
    completed = set(report["completed_ids"])
    submitted = {row["instance_id"] for row in normalized} if predictions is not None else set(ids)
    if not resolved <= completed <= submitted:
        raise RuntimeError("Official grader reported task IDs outside the expected outcome")
    empty = set(report["empty_patch_ids"])
    if not empty <= submitted or empty & completed:
        raise RuntimeError("Official grader returned inconsistent empty-patch results")
    if empty_control and (resolved or completed or empty != set(ids)):
        raise RuntimeError("The official grader did not classify every empty prediction as empty")
    if predictions is None and not empty_control and resolved != set(ids):
        raise RuntimeError("Gold control did not resolve every selected task")
    return {
        "dataset": manifest["dataset"],
        "dataset_revision": manifest["revision"],
        "dataset_sha256": manifest["source_parquet_sha256" if manifest["dataset"] == VERIFIED
                                   else "source_arrow_sha256"],
        "scorer": "swebench==4.1.0",
        "mode": "empty_control" if empty_control else "candidate" if predictions is not None else "gold_control",
        "arm": label,
        "task_ids": ids,
        "completed_ids": sorted(completed),
        "resolved_ids": sorted(resolved),
        "empty_patch_ids": sorted(empty),
        "missing_prediction_ids": sorted(set(ids) - submitted),
        "resolved_rate": len(resolved) / len(ids),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    dataset = parser.add_mutually_exclusive_group(required=True)
    dataset.add_argument("--arrow", dest="dataset_file", type=Path)
    dataset.add_argument("--parquet", dest="dataset_file", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--gold", action="store_true")
    inputs.add_argument("--empty-control", action="store_true")
    inputs.add_argument("--predictions", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    summary = grade(args.dataset_file, manifest, args.ids, args.output,
                    predictions=args.predictions, empty_control=args.empty_control)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
