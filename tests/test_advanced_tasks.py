from evaluation.advanced_tasks import advanced_task_metadata, advanced_tasks
from evaluation.phase6_registry import UPSTREAM_COMMIT
from evaluation.v11 import PACKAGING_COMMIT


def test_advanced_tasks_pin_independent_feedback_and_holdout_for_both_repositories(tmp_path):
    task_paths = tmp_path / "more-itertools", tmp_path / "packaging"
    tasks = advanced_tasks(*task_paths)
    assert set(tasks) == {"itertools-run-starts", "packaging-name-newline"}
    more = tasks["itertools-run-starts"]
    packaging = tasks["packaging-name-newline"]
    assert (more.profile.source, packaging.profile.source) == task_paths
    assert more.profile.reproduce_bug is False and packaging.profile.reproduce_bug is True
    package_info = advanced_task_metadata(packaging)
    more_info = advanced_task_metadata(more)
    assert package_info["upstream_commit"] == PACKAGING_COMMIT and package_info["upstream_tag"] == "24.2"
    assert more_info["upstream_commit"] == UPSTREAM_COMMIT and more_info["upstream_license"] == "MIT"
    for task in tasks.values():
        assert task.split == "holdout" and task.modes == ("model",)
        assert task.feedback == task.profile.hidden and task.feedback != task.holdout
        assert not task.feedback.is_relative_to(task.profile.source)
        assert not task.holdout.is_relative_to(task.profile.source)
        metadata = advanced_task_metadata(task)
        assert metadata == advanced_task_metadata(task)
        assert metadata["feedback_sha256"] != metadata["holdout_sha256"]
        assert len(metadata["task_sha256"]) == 64
