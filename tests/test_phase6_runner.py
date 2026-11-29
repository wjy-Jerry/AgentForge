from pathlib import Path
from types import SimpleNamespace

import pytest

from evaluation.phase6 import _grade_candidate, _normalized_score, _repo_policy, compatibility, schedule
from evaluation.phase6_registry import load_registry
from harness.repository_profiles import Profile


def test_frozen_schedule_covers_modes_and_avoids_cross_cohort_pairs():
    tasks = load_registry()
    offline = schedule("offline", 613)
    online = schedule("online", 613)
    assert schedule("offline", 613) == offline
    assert {row["mode"] for row in offline} == {"fixture", "scripted"}
    assert all(row["mode"] == "model" and tasks[row["task_id"]].kind == "repository" for row in online)
    row = next(row for row in offline if row["task_id"] == "chunked-exact")
    assert compatibility(tasks[row["task_id"]], row)


@pytest.mark.parametrize(("arm", "key"), [("fifo", "context_order"), ("fts5", "retrieval"),
                                          ("parallel_review", "review_mode")])
def test_repository_ablation_changes_one_module_under_same_gate(arm, key):
    base = Profile(source=Path("source"), commit="a" * 40, issue="Add a formatting option.",
                   hidden=Path("feedback.py"), write_roots=("sample",), require_approval=False)
    request, reference = _repo_policy("adaptive", base)
    treatment, changed = _repo_policy(arm, base)
    assert request == treatment
    assert {name for name, value in reference.model_dump().items() if changed.model_dump()[name] != value} == {key}
    assert changed.require_approval


def test_heldout_grading_accepts_only_a_confined_snapshot(tmp_path):
    work = tmp_path / "run"
    candidate = work / "candidate-0123456789abcdef"
    candidate.mkdir(parents=True)
    calls = []

    def test(path, *, selector, hidden, timeout):
        calls.append((path, selector, hidden, timeout))
        return SimpleNamespace(exit_code=1, passed=False, counts={"tests": 4, "failures": 1}, failures=["private"])

    backend = SimpleNamespace(test=test)
    private = tmp_path / "holdout.py"
    scored = _grade_candidate(backend, work, {"directory": candidate.name}, private, 5)
    assert _normalized_score(scored) == (False, 3, 4) and "failures" not in scored
    assert calls == [(candidate, None, private, 5)]
    with pytest.raises(ValueError):
        _grade_candidate(backend, work, {"directory": "../"}, private, 5)
    assert len(calls) == 1


def test_skipped_holdout_requirements_do_not_count_as_task_success():
    report = {"exit_code": 0, "passed": True, "counts": {"tests": 2, "skipped": 1}}
    assert _normalized_score(report) == (False, 1, 2)
