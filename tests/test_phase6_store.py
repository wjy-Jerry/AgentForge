import csv
import json

import pytest

from evaluation.phase6_store import ExperimentStore, summarize_experiment


def _cell(arm="rules", mode="real"):
    return {"task_id": "sample", "arm": arm, "mode": mode, "study": "routing",
            "split": "holdout", "repeat": 1}


def test_manifest_lease_and_append_only_retry(tmp_path):
    root = tmp_path / "experiment"
    store = ExperimentStore(root, {"seed": 23})
    with pytest.raises(ValueError, match="manifest"):
        ExperimentStore(root, {"seed": 5})
    cell = _cell()
    with store:
        original = store.begin(cell)
        other = ExperimentStore(root, {"seed": 23})
        with pytest.raises(RuntimeError, match="owns"):
            with other:
                pass
        with pytest.raises(RuntimeError, match="active"):
            store.begin(cell)
        store.finish(original, {"completed": False, "reason": "test_regression"})
        assert not store.pending(cell) and store.pending(cell, rerun_failed=True)
        rerun = store.begin(cell)
        store.finish(rerun, {"completed": True})
        with pytest.raises(ValueError, match="running"):
            store.finish(rerun, {"completed": False})
        assert not store.pending(cell, rerun_failed=True)
    old, new = store.rows()
    assert old["run_id"] != new["run_id"]
    assert (old["attempt"], new["attempt"], new["retry_of"]) == (1, 2, original)
    assert [row["status"] for row in (old, new)] == ["failed", "succeeded"]


def test_interrupted_attempt_preserves_usage_events_and_resumes_without_overwrite(tmp_path):
    cell = _cell()
    root = tmp_path / "experiment"
    with ExperimentStore(root, {"seed": 3}) as store:
        run = store.begin(cell)
        store.emit(run, "model_call_started", {"ordinal": 1, "node_id": "code"})
        store.emit(run, "model_call", {"ordinal": 1, "input_tokens": 31, "output_tokens": 7})
        trace_path = root / "events" / f"{run}.jsonl"
        trace_path.write_text("{corrupt tail", encoding="utf-8")
    with ExperimentStore(root, {"seed": 3}) as reopened:
        assert reopened.pending(cell)
        interrupted, = reopened.rows()
        assert interrupted["status"] == "interrupted"
        assert interrupted["result"]["model_usage"] == {"calls": 1, "input_tokens": 31, "output_tokens": 7}
        retry = reopened.begin(cell)
        reopened.emit(retry, "repository_tool_started", {"ordinal": 1, "agent_id": "code"})
        reopened.emit(retry, "repository_tool_finished", {"ordinal": 1})
        reopened.finish(retry, {"completed": True, "elapsed_ms": 21})
        summary = reopened.export()
    old = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert [event["seq"] for event in old] == [1, 2, 3, 4]
    assert old[1]["span_id"] == old[2]["span_id"]
    assert old[1]["agent_id"] == "code"
    assert old[1]["parent_span_id"] == run
    assert old[-1]["data"]["status"] == "interrupted"
    trace = reopened.events(retry)
    assert trace[1]["span_id"] == trace[2]["span_id"] != old[1]["span_id"]
    with (root / "runs.csv").open(encoding="utf-8", newline="") as stream:
        assert [row["status"] for row in csv.DictReader(stream)] == ["interrupted", "succeeded"]
    metrics = summary["groups"][0]
    assert metrics["first_attempts"]["task_success"]["total"] == 0
    assert metrics["all_attempts"]["task_success"]["total"] == 1
    assert metrics["all_attempts"]["total_tokens"]["sum_observed"] == 38
    assert metrics["all_attempts"]["tokens_per_successful_task"] is None


def test_scored_failure_and_false_success_rates_use_known_denominators(tmp_path):
    with ExperimentStore(tmp_path / "experiment", {"seed": 3}) as store:
        for cell, result in (
            (_cell(), {"completed": False, "independent_success": False, "public_success": True,
                       "independent_passed": 1, "independent_expected": 3, "fault_requested": True,
                       "fault_observed": False, "fault_recovered": True,
                       "elapsed_ms": 25, "model_usage": {"calls": 2, "input_tokens": 26, "output_tokens": 13}}),
            (_cell("assisted"), {"completed": True, "independent_success": True, "public_success": True,
                                 "independent_passed": 3, "independent_expected": 3,
                                 "fault_observed": True, "fault_recovered": True,
                                 "elapsed_ms": 32, "model_usage": {"calls": 3, "input_tokens": 39, "output_tokens": 14}}),
            (_cell("legacy"), {"status": "inapplicable", "reason": "unsupported_family"}),
            (_cell(mode="scripted"), {"status": "timeout", "completed": False}),
        ):
            store.finish(store.begin(cell), result)
        report = store.export()
    by_arm = {(group["mode"], group["arm"]): group["first_attempts"] for group in report["groups"]}
    rules = by_arm["real", "rules"]
    assert rules["false_success"] == {"passed": 1, "total": 1, "rate": 1.0}
    assert rules["tool_recovery_rate"]["total"] == 0
    assert rules["independent_assertions"]["rate"] == 1 / 3
    assert rules["total_tokens"]["sum_observed"] == 39  # Failed attempts still contribute usage.
    assert by_arm["real", "legacy"]["task_success"]["total"] == 0
    assert by_arm["scripted", "rules"]["timeout_rate"]["rate"] == 1.0
    pair, = report["paired_first_attempts"]
    assert (pair["left_completed"], pair["right_completed"]) == (True, False)
    assert pair["right_minus_left_input_tokens"] == -13
