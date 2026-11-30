from evaluation.v11 import BUDGET, PACKAGING_COMMIT, packaging_task, schedule


def test_matrix_reuses_the_same_native_cell_for_external_and_context_comparisons():
    cells = schedule(111)
    assert cells == schedule(111)
    assert len({(row["task_id"], row["arm"]) for row in cells}) == len(cells) == 9
    packaging = {row["arm"] for row in cells if row["task_id"] == "packaging-public-versions"}
    assert packaging == {"legacy", "focused", "mini_legacy", "mini_compact"}
    assert all(row["mode"] == "model" for row in cells)
    assert BUDGET["max_calls"] == 36 and BUDGET["max_tokens"] == 110000


def test_packaging_task_pins_external_repo_and_keeps_graders_separate(tmp_path):
    task, manifest = packaging_task(tmp_path)
    assert task.profile.commit == manifest["upstream_commit"] == PACKAGING_COMMIT
    assert task.profile.hidden == task.feedback
    assert task.holdout != task.feedback
    assert not any(path.is_relative_to(tmp_path) for path in (task.feedback, task.holdout))
    assert manifest["feedback_sha256"] != manifest["holdout_sha256"]
