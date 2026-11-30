import json
from types import SimpleNamespace

from evaluation import phase6
from evaluation.advanced_repair import BANDS, profile_for, schedule
from harness.repository_profiles import Profile, RepositoryRunRequest


def test_advanced_matrix_pairs_strategies_within_the_same_budget():
    cells = schedule(("cross-file", "behavior"), {"behavior"}, 9, include_mini=True)
    assert cells == schedule(("behavior", "cross-file"), {"behavior"}, 9, include_mini=True)
    assert len(cells) == 14
    for task in ("behavior", "cross-file"):
        for band in BANDS:
            arms = {cell["arm"] for cell in cells if cell["task_id"] == task and cell["band"] == band}
            assert {"full", "control"} <= arms
            assert ("mini" in arms) == (band == "moderate")
    assert len({json.dumps(cell, sort_keys=True) for cell in cells}) == len(cells)


def test_advanced_ablation_changes_just_the_selected_reproduction_module(tmp_path):
    base = Profile(source=tmp_path / "repo", commit="a" * 40, issue="Fix a behavior.", hidden=tmp_path / "suite.py",
                   write_roots=("src",), reproduce_bug=True)
    context = {"band": "moderate"}
    localize = profile_for(base, context | {"arm": "localize"})
    reproduce = profile_for(base, context | {"arm": "reproduce"})
    assert localize.fault_localization and not localize.reproduce_bug
    assert reproduce.model_dump() == localize.model_dump() | {"reproduce_bug": True}
    assert not profile_for(base, context | {"arm": "full"}).memory_namespace


def test_all_alternate_candidates_are_scored_after_the_controller_has_finished(tmp_path, monkeypatch):
    profile = Profile(source=tmp_path / "repo", commit="a" * 40, issue="Fix a behavior.", hidden=tmp_path / "feedback.py",
                      write_roots=("src",), candidate_limit=2)
    task = SimpleNamespace(id="behavior", profile=profile, holdout=tmp_path / "sealed.py")
    events, graded = [], []
    concluded = False
    verdict = {"tests": {"passed": True}, "acceptance": {"passed": True}, "new_failures": []}

    def emit(kind, data):
        events.append({"kind": kind, "data": data})

    def workflow(request, configured, work, notify, **kwargs):
        nonlocal concluded
        assert configured.hidden == profile.hidden and configured.hidden != task.holdout
        assert not graded
        for name in ("candidate-a", "candidate-b", "candidate-c"):
            notify("repository_candidate", {"directory": name, "verification": verdict})
        concluded = True
        return {"waiting_approval": True}

    def grade(backend, work, receipt, holdout, timeout):
        assert concluded and holdout == task.holdout
        graded.append(receipt["directory"])
        passed = holdout == task.holdout and len(graded) == 3
        return {"passed": passed, "exit_code": 0 if passed else 1,
                "counts": {"tests": 1, "failures": 0 if passed else 1}}

    monkeypatch.setattr(phase6, "model_for", lambda *args: SimpleNamespace(ledger=SimpleNamespace(), usage=dict))
    monkeypatch.setattr(phase6, "run_repository", workflow)
    monkeypatch.setattr(phase6, "_grade_candidate", grade)
    budget = SimpleNamespace(summary=lambda: {})
    result = phase6._run_repo(task, {}, tmp_path / "run", emit, events, budget, "fake", None,
                              configured=(RepositoryRunRequest(task=task.id), profile))
    assert graded == ["candidate-a", "candidate-b", "candidate-c"]
    assert result["completed"] and not result["metrics"]["first_pass_success"]
