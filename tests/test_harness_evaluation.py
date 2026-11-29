from evaluation.runner import summarize


def test_summary_keeps_failed_attempts_and_missing_usage_in_denominator():
    rows = [
        {"engine": "adaptive", "elapsed_ms": 20, "completed": True, "initial_failure": True,
         "acceptance": {"passed": 3, "expected": 3},
         "model_usage": {"input_tokens": 9, "output_tokens": 5, "missing_usage_calls": 0}},
        {"engine": "adaptive", "elapsed_ms": 40, "completed": False, "initial_failure": True,
         "acceptance": {"passed": 2, "expected": 3}, "model_usage": None},
    ]
    summary = summarize(rows)["adaptive"]
    assert summary["task_completion_rate"] == 0.5
    assert summary["external_test_pass_rate"] == 5 / 6
    assert summary["median_ms"] == 30 and summary["p95_ms"] == 40
    assert summary["repair_success_rate"] == 0.5
    assert summary["input_tokens"] is None and summary["usage_missing_runs"] == 1
