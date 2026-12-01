from pathlib import Path

import pytest

from harness.context_budget import ContextItem, pack_context
from harness.skills import SkillCatalog


def test_bundled_discovery_and_progressive_budget():
    catalog = SkillCatalog(Path(__file__).resolve().parents[1] / 'agent_skills')
    assert len(catalog.skills) == 5
    task = 'upgrade dependency compatibility'
    assert catalog.select(task) == ['upgrade-dependency']
    outputs = {}
    for arm in ('off', 'all', 'selected'):
        items = [ContextItem('task', task, pinned=True), *catalog.context_items(task, arm)]
        outputs[arm] = pack_context(items, 4096)
        assert outputs[arm].payload['task'] == task
    report = [outputs[arm].report['estimated_tokens'] for arm in ('off', 'selected', 'all')]
    assert report[0] < report[1] < report[2]


def test_reference_is_read_only_and_scoped(tmp_path):
    root = tmp_path / 'catalog'
    skill = root / 'read-only'
    (skill / 'references').mkdir(parents=True)
    (skill / 'SKILL.md').write_text('---\nname: read-only\ndescription: read notes\n---\nBody.', encoding='utf8')
    (skill / 'references' / 'inside.md').write_text('notes', encoding='utf8')
    outside = tmp_path / 'secret.md'
    outside.write_text('private', encoding='utf8')
    catalog = SkillCatalog(root)
    assert catalog.reference('read-only', 'references/inside.md') == 'notes'
    for path in ['references/../../../secret.md', str(outside), 'scripts/run.py']:
        with pytest.raises(ValueError):
            catalog.reference('read-only', path)
    try:
        (skill / 'references' / 'linked.md').symlink_to(outside)
    except OSError:
        return  # Some Windows accounts cannot create links.
    with pytest.raises(ValueError):
        catalog.reference('read-only', 'references/linked.md')
