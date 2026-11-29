import ast
from dataclasses import replace

from evaluation.cases import CASES
from evaluation.phase6_registry import UPSTREAM_COMMIT, load_registry


def test_registry_reuses_existing_cases_and_does_not_mix_execution_modes():
    registry = load_registry()
    assert {task.level for task in registry.values()} == {1, 2, 3, 4}
    assert {task.case.id for task in registry.values() if task.case} == set(CASES)
    for case in CASES.values():
        task = registry[case.id]
        assert task.case is case
        assert task.split == case.split
        assert task.modes == (("scripted",) if case.fault else ("fixture", "model"))
        assert task.metadata()["independent_assertions"] == len(case.checks)


def test_repository_binding_and_independent_suite_metadata(tmp_path):
    unbound = load_registry()
    bound = load_registry(tmp_path)
    assert not any(task.profile for task in unbound.values())
    for name in ("sliced-size", "chunked-exact", "windowed-offsets"):
        task = bound[name]
        assert task.profile.source == tmp_path.resolve()
        assert task.profile.commit == UPSTREAM_COMMIT
        assert task.profile.issue == task.issue
        assert task.modes == ("model",)
        assert task.holdout != task.feedback == task.profile.hidden
        for path in (task.holdout, task.feedback):
            ast.parse(path.read_text(encoding="utf-8"))
        metadata = task.metadata()
        assert metadata == unbound[name].metadata()
        assert metadata["upstream_license"] == "MIT"
        assert metadata["feedback_sha256"] != metadata["holdout_sha256"]
        assert str(tmp_path) not in str(metadata)
    assert bound["windowed-offsets"].split == "holdout"


def test_task_identity_covers_independent_suite_contents(tmp_path):
    task = load_registry()["sliced-size"]
    different = tmp_path / "holdout.py"
    different.write_bytes(task.holdout.read_bytes() + b"\n# suite revision\n")
    changed = replace(task, holdout=different)
    assert changed.metadata()["task_sha256"] != task.metadata()["task_sha256"]
    assert changed.metadata()["feedback_sha256"] == task.metadata()["feedback_sha256"]
