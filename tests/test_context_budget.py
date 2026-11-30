import json

import pytest

from harness.context_budget import (
    ContextBudgetExceeded,
    ContextItem,
    compress_history,
    count_tokens,
    pack_context,
)


def test_exact_serialization_priority_and_provenance():
    required = ContextItem("task", "中文", pinned=True, source={"commit": "abc"})
    high = ContextItem("new_evidence", ["line one", "line two", "line three"], priority=5,
                       source={"path": "src/api.py"}, trimmable=True)
    low = ContextItem("old", "x" * 100, priority=1, source="run history")
    chosen = pack_context([low, high, required], 55)
    assert json.loads(chosen.text) == chosen.payload
    assert chosen.payload == {"task": "中文", "new_evidence": ["line one"]}
    assert chosen.report["estimated_tokens"] == len(chosen.text.encode("utf-8"))
    assert chosen.report["items"] == [
        {"key": "task", "disposition": "pinned", "source": {"commit": "abc"}},
        {"key": "new_evidence", "disposition": "truncated", "source": {"path": "src/api.py"}},
        {"key": "old", "disposition": "dropped", "source": "run history"},
    ]


def test_pinned_never_truncated_and_duplicate_keys_rejected():
    with pytest.raises(ContextBudgetExceeded, match="Mandatory context"):
        pack_context([ContextItem("task", "requirement", pinned=True, trimmable=True)], 10)
    with pytest.raises(ValueError, match="unique"):
        pack_context([ContextItem("task", 1), ContextItem("task", 2)], 50)
    with pytest.raises(ContextBudgetExceeded):
        pack_context([], 1)


def test_injected_tokenizer_counts_complete_user_payload():
    encoder = list
    selected = pack_context([ContextItem("snippet", '"好"' * 15, trimmable=True)], 19, encoder=encoder)
    assert selected.payload["snippet"] == '"好"'
    assert selected.report["method"] == "model_tokenizer"
    assert count_tokens(selected.text, encoder) <= 19 < count_tokens(selected.text)


def test_balanced_retains_distinct_categories_and_deduplicates_only_same_provenance():
    evidence = {"path": "repo.py", "commit": "old"}
    required = ContextItem("task", "a", pinned=True)
    rows = [required, ContextItem("a", "same", 100, evidence, category='source'),
            ContextItem("dup", "same", 98, evidence, category='source'),
            ContextItem("other", "same", 96, {**evidence, "commit": "new"}, category='source'),
            ContextItem("feedback", "one", 50, category='history')]
    selected = pack_context(rows, 55, balanced=True)
    assert list(selected.payload) == ["task", "a", "feedback", "other"]
    assert selected.report['estimated_tokens'] <= 55
    assert {entry['key'] for entry in selected.report['items'] if entry['disposition'] == 'duplicate'} == {'dup'}
    assert pack_context(rows, 43, balanced=True).payload == {'task': 'a', 'a': 'same', 'feedback': 'one'}


def test_extractive_history_keeps_recent_and_groups_older_failures():
    old = {"kind": "repair", "external": [{"check": "title"}], "test_summary": "secret" * 1_000,
           "patch_error": "target mismatch"}
    recent = {"kind": "repair", "external": [{"check": "create", "detail": "new exact failure"}]}
    other = {"kind": "repair", "external": [{"check": "other"}]}
    summary = compress_history([old, old, other, recent], keep_recent=1, max_signatures=1)
    assert summary["older_count"] == 3
    assert summary["counts"] == {"repair": 3}
    assert summary["recent"] == [recent]
    assert summary["signatures"][0]["count"] == 2
    assert summary["signatures"][0]["checks"] == ["title"]
    assert summary["omitted_signature_events"] == 1
    assert "secret" not in json.dumps(summary)
    assert compress_history([old], keep_recent=0)["recent"] == []
