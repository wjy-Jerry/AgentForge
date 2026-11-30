import pytest

from evaluation.swe_lite_manifest import REPOSITORIES, prediction_rows, public_tasks


def test_fixed_blinded_selection_and_predictions_have_distinct_fields():
    rows = [{'repo': repo, 'base_commit': 'a' * 40, 'instance_id': f'{repo.split("/")[0]}__test-{i}',
             'version': '1.0', 'problem_statement': f'Ordinary regression {i}',
             'patch': 'sealed answer', 'test_patch': 'sealed tests'}
            for repo in REPOSITORIES for i in range(7)]
    tasks = public_tasks(rows)
    assert tasks == public_tasks(list(reversed(rows)))
    assert len(tasks) == 24 and sum(t['split'] == 'holdout' for t in tasks) == 16
    assert not any('patch' in field or 'test' in field for task in tasks for field in task)
    selected = tasks[0]['instance_id']
    patch = b'diff --git a/demo.py b/demo.py\n'
    assert list(prediction_rows(tasks, {selected: patch}, 'offline')) == [
        {'instance_id': selected, 'model_name_or_path': 'offline', 'model_patch': patch.decode()}]
    with pytest.raises(ValueError, match='outside'):
        list(prediction_rows(tasks, {'unexpected': patch}, 'offline'))
