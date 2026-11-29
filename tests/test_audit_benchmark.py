import hashlib
import json
from datetime import date

from evaluation import expanded
from evaluation.cases import CASES
from evaluation.grader import assertions
from harness.contracts import Acceptance


def test_duplicate_rule_requires_an_available_second_campus():
    case = CASES["vehicles-duplicate-across-campus"]
    observations = {
        "first_campus": {"status": 200},
        "second_campus": {"status": 200},
        "created": {"body": {"success": True}},
        "second_campus_capacity": {"body": {"remaining": 2}},
        "duplicate": {"body": {"success": False}},
        "different_plate": {"body": {"success": True}},
        "remaining": {"body": {"remaining": 1}},
    }
    assert not assertions(case, observations)
    observations["second_campus_capacity"]["body"]["remaining"] = 0
    observations["different_plate"]["body"]["success"] = False
    assert [item["check"] for item in assertions(case, observations)] == [
        "second_campus_capacity.body.remaining eq", "different_plate.body.success eq",
    ]


def test_expanded_grade_uses_actual_historical_pipeline_status(tmp_path, monkeypatch):
    case = CASES["records-create-read"]
    legacy = {"batch_id": "sample", "pipeline_status": "succeeded", "completed": False,
              "acceptance": Acceptance(expected=3, exit_code=0).model_dump(), "events": []}
    monkeypatch.setattr(expanded, "historical", lambda *args, **kwargs: legacy.copy())
    monkeypatch.setattr(expanded, "grade", lambda *args, **kwargs: Acceptance(
        passed=len(case.checks), expected=len(case.checks), exit_code=0))
    result = expanded._run_attempt(case, "original", "fixture", tmp_path, tmp_path, date.today(), [])
    assert result["pipeline_completed"] and result["independent_accepted"] and result["completed"]
    assert result["public_accepted"] is False and result["public_gate_completed"] is False
    assert result["public_acceptance"]["expected"] == 3


def test_probe_timeout_preserves_public_outcome_and_excludes_failed_completion_latency(tmp_path, monkeypatch):
    case = CASES["records-create-read"]
    legacy = {"batch_id": "sample", "pipeline_status": "succeeded", "completed": True,
              "acceptance": Acceptance(passed=3, expected=3, exit_code=0).model_dump(), "events": []}
    monkeypatch.setattr(expanded, "historical", lambda *args, **kwargs: legacy.copy())
    monkeypatch.setattr(expanded, "grade", lambda *args, **kwargs: Acceptance(expected=len(case.checks), exit_code=124))
    result = expanded._run_attempt(case, "original", "fixture", tmp_path, tmp_path, date.today(), [])
    assert result["failure_reason"] == "independent_probe_timeout"
    assert result["pipeline_completed"] and result["public_accepted"]
    assert not result["independent_graded"] and not result["wall_budget_exceeded"]
    row = {**result, "engine": "original", "cohort": "generation", "split": "development", "mode": "fixture"}
    summary = expanded.aggregate([row])["generation"]["all"]["original"]
    assert summary["median_ms"] == row["elapsed_ms"] and summary["completed_median_ms"] is None
    assert summary["pipeline_completed"] == 1 and summary["independent_graded"] == 0


def test_independent_pass_after_wall_budget_is_reported_as_late(tmp_path, monkeypatch):
    case = CASES["records-create-read"]
    legacy = {"batch_id": "sample", "pipeline_status": "succeeded", "completed": True,
              "acceptance": Acceptance(passed=3, expected=3, exit_code=0).model_dump(), "events": []}
    monkeypatch.setattr(expanded, "historical", lambda *args, **kwargs: legacy.copy())
    monkeypatch.setattr(expanded, "grade", lambda *args, **kwargs: Acceptance(
        passed=len(case.checks), expected=len(case.checks), exit_code=0))
    times = iter([0, 299, 301])
    with monkeypatch.context() as clock:
        clock.setattr(expanded.time, "monotonic", lambda: next(times))
        result = expanded._run_attempt(case, "original", "fixture", tmp_path, tmp_path, date.today(), [])
    assert result["independent_accepted"] and result["wall_budget_exceeded"]
    assert result["completed"] is False and result["failure_reason"] == "deadline_exhausted"
    assert result["elapsed_ms"] == 301000 and result["independent_grade_elapsed_ms"] == 2000


def test_tool_recovery_requires_a_failed_tool_call_and_a_later_successful_read():
    case = CASES["repair-read-failure"]
    events = [
        {"kind": "benchmark_scripted_generation", "data": {"fault": case.fault, "repair": False}},
        {"kind": "benchmark_fault_injected", "data": {"kind": "missing_read_target"}},
        {"kind": "tool_failed", "data": {"tool": "read_file"}},
        {"kind": "tool_finished", "data": {"tool": "read_file"}},
    ]
    result = {"repair_attempts": 2}
    expanded._controlled_outcome(case, result, events[:2])
    assert result["initial_failure"]
    assert result["controlled_fault"]["tool_fault_requested"]
    assert not result["controlled_fault"]["tool_fault_observed"]
    assert not result["controlled_fault"]["tool_read_recovered"]
    expanded._controlled_outcome(case, result, events)
    assert result["controlled_fault"]["tool_fault_observed"]
    assert result["controlled_fault"]["tool_read_recovered"]


def test_manifest_links_dirty_source_and_archived_baselines_to_schedule(tmp_path):
    case = CASES["records-create-read"]
    schedule = expanded.build_matrix([case], ["original", "fixed"], 1, 7)
    expanded._manifest(tmp_path, ["original", "fixed"], [case], "fixture", 1, 7, date(2026, 11, 29),
                       {"original": "archive-digest"}, schedule)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema"] == "harness-expanded-v2"
    assert manifest["engines"]["original"]["archive_sha256"] == "archive-digest"
    assert manifest["engines"]["fixed"]["generation_source"] == "working_tree"
    runtime_bytes = (expanded.ROOT_DIR / "harness" / "runtime.py").read_bytes()
    assert manifest["digests"]["harness/runtime.py"] == hashlib.sha256(runtime_bytes).hexdigest()
    assert manifest["schedule"] == [{"repeat": repeat, "case": task.id, "engine": engine}
                                    for repeat, task, engine in schedule]
