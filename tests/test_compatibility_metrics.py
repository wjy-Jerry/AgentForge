import pytest

from evaluation.compatibility_metrics import official_verdict, token_usage


def test_usage_counts_only_dispatch_and_preserves_unknown_totals():
    rows = [{"dispatched": False, "response": {"error": "preflight denied"}},
            {"dispatched": True, "response": {"error": "timeout"}},
            {"dispatched": True, "response": {
                "choices": [{"finish_reason": "length"}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 512, "total_tokens": 712},
            }}]
    assert token_usage(rows) == {"dispatched": 2, "missing": 1, "finish_reasons": ["length"],
                                 "known": {"prompt_tokens": 200, "completion_tokens": 512, "total_tokens": 712}}


def test_usage_rejects_inconsistent_sum():
    with pytest.raises(ValueError, match="do not sum"):
        token_usage([{"dispatched": True, "response": {
            "usage": {"prompt_tokens": 201, "completion_tokens": 512, "total_tokens": 712},
        }}])


def test_official_receipt_enforces_one_task_and_completion():
    summary = {"task_ids": ["task"], "completed_ids": [], "resolved_ids": []}
    assert official_verdict(summary, "task") == {"completed": False, "resolved": False}
    with pytest.raises(ValueError, match="different task"):
        official_verdict(summary, "other")
    with pytest.raises(ValueError, match="Invalid"):
        official_verdict(summary | {"resolved_ids": ["task"]}, "task")
