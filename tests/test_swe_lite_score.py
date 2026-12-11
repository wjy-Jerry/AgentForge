import hashlib
import json

import pytest

from evaluation.swe_lite_manifest import REPOSITORIES, public_tasks
from evaluation.swe_lite_score import grade, load_scoring_rows
from evaluation import swe_lite_manifest as manifests, swe_lite_score as scoring


@pytest.fixture
def locked_dataset(tmp_path):
    pa = pytest.importorskip("pyarrow")
    rows = [
        {
            "repo": repo,
            "instance_id": f"{repo.replace('/', '__')}-{number}",
            "base_commit": "a" * 40,
            "version": "1",
            "problem_statement": "Handle an empty list",
            "patch": "scorer-only example",
            "test_patch": "scorer-only fixture",
        }
        for repo in REPOSITORIES
        for number in range(6)
    ]
    arrow = tmp_path / "test.arrow"
    table = pa.Table.from_pylist(rows)
    with pa.OSFile(str(arrow), "wb") as f, pa.ipc.new_stream(f, table.schema) as stream:
        stream.write_table(table)
    manifest = {
        "dataset": "SWE-bench/SWE-bench_Lite",
        "source_split": "test",
        "revision": "b" * 40,
        "source_arrow_sha256": hashlib.sha256(arrow.read_bytes()).hexdigest(),
        "tasks": public_tasks(rows),
    }
    return arrow, manifest


def test_scoring_data_rejects_mutated_arrow(locked_dataset):
    arrow, manifest = locked_dataset
    assert "test_patch" in load_scoring_rows(arrow, manifest).column_names
    arrow.write_bytes(arrow.read_bytes() + b"x")
    with pytest.raises(ValueError, match="differs from the frozen manifest"):
        load_scoring_rows(arrow, manifest)


def test_scoring_data_rejects_injected_manifest_fields(locked_dataset):
    arrow, manifest = locked_dataset
    manifest["tasks"][0]["test_patch"] = "should never appear here"
    with pytest.raises(ValueError, match="tasks differ"):
        load_scoring_rows(arrow, manifest)


def test_duplicate_or_outside_predictions_fail_before_creating_scoring_workspace(locked_dataset, tmp_path):
    arrow, manifest = locked_dataset
    instance = manifest["tasks"][0]["instance_id"]
    pred = {"instance_id": instance, "model_name_or_path": "baseline", "model_patch": "diff --git a/a b/a"}
    predictions = tmp_path / "predictions.jsonl"
    output = tmp_path / "output"
    predictions.write_text((json.dumps(pred) + "\n") * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="Repeated prediction"):
        grade(arrow, manifest, [instance], output, predictions=predictions)
    pred["instance_id"] = "outside__repo-1"
    predictions.write_text(json.dumps(pred), encoding="utf-8")
    with pytest.raises(ValueError, match="outside the fixed manifest"):
        grade(arrow, manifest, [instance], output, predictions=predictions)
    assert not output.exists()


def test_empty_control_requires_official_empty_classification(locked_dataset, tmp_path, monkeypatch):
    from types import SimpleNamespace

    arrow, manifest = locked_dataset
    instance = manifest["tasks"][0]["instance_id"]
    def scorer(command, *, cwd, **kwargs):
        assert command[command.index("--predictions_path") + 1] == "predictions.jsonl"
        assert json.loads((cwd / "predictions.jsonl").read_text())["model_patch"] == ""
        receipt = {"empty_patch_ids": [instance], "completed_ids": [], "resolved_ids": []}
        (cwd / "empty-control.agentforge-lite.json").write_text(json.dumps(receipt))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("evaluation.swe_lite_score.subprocess.run", scorer)
    result = grade(arrow, manifest, [instance], tmp_path / "empty", empty_control=True)
    assert result["empty_patch_ids"] == [instance]
    assert result["resolved_rate"] == 0


def test_verified_selects_only_independent_holdout_and_revalidates_private_data(
        locked_dataset, tmp_path, monkeypatch):
    import pyarrow as pa
    import pyarrow.parquet as pq

    arrow, lite = locked_dataset
    original = load_scoring_rows(arrow, lite).to_pylist()
    rows = original + [
        row | {"instance_id": row["instance_id"] + "-verified"}
        for row in original
    ]
    exclusion = tmp_path / "lite.json"
    exclusion.write_text(json.dumps(lite), encoding="utf-8")
    monkeypatch.setattr(manifests, "FROZEN_LITE", exclusion)
    parquet = tmp_path / "verified.parquet"
    pq.write_table(pa.Table.from_pylist(rows), parquet)
    digest = hashlib.sha256(parquet.read_bytes()).hexdigest()
    monkeypatch.setattr(manifests, "VERIFIED_SHA256", digest)
    monkeypatch.setattr(scoring, "VERIFIED_SHA256", digest)

    manifest = manifests.build_manifest(parquet, manifests.VERIFIED, manifests.VERIFIED_REVISION)
    assert manifest["counts"] == {"holdout": len(REPOSITORIES)}
    assert all(row["instance_id"].endswith("-verified") for row in manifest["tasks"])
    assert all("patch" not in row and "test_patch" not in row for row in manifest["tasks"])
    assert "test_patch" in load_scoring_rows(parquet, manifest).column_names
    from evaluation import v2_study_plan
    from evaluation.effectiveness_runner import wave

    monkeypatch.setattr(v2_study_plan, "VERIFIED_SHA256", digest)
    blob = json.dumps(manifest).encode()
    instance = manifest["tasks"][0]["instance_id"]
    study, _ = wave(blob, "holdout", ["B"], [instance], "tight")
    assert study["cells"][0]["study"] == "effectiveness-verified"
    with pytest.raises(ValueError, match="unsupported"):
        wave(blob, "development", ["B"], [instance], "tight")
    manifest["tasks"][0]["problem_statement"] = "Tampered public input"
    with pytest.raises(ValueError, match="tasks differ"):
        load_scoring_rows(parquet, manifest)
