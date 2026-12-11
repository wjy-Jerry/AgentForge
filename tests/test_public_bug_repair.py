from hashlib import sha256
import json

import pytest

from evaluation.public_bug_repair import anchored_edits, assertion_feedback, branch_hypotheses


def test_line_range_stays_bound_to_displayed_source(tmp_path):
    path = "sample.py"
    text = "def f():\n    value = 1\n    return value\n\ndef g():\n    return 2\n"
    (tmp_path / path).write_text(text, encoding="utf-8")
    excerpt = {"path": path, "start": 1, "text": text.split("\n\n")[0]}
    revision = sha256(b"tree").hexdigest()

    def reply(first, last, replacement):
        return json.dumps({"edits": [{"path": path, "first": first, "last": last,
                                      "replacement": replacement}]})

    change = anchored_edits(reply(2, 2, "    value = 3"), tmp_path, [excerpt], revision)
    assert change.workspace_version == revision
    edit, = change.edits
    assert "    value = 1\n    return value\n" in edit.old
    assert "    value = 3\n    return value\n" in edit.new
    with pytest.raises(ValueError, match="within one displayed excerpt"):
        anchored_edits(reply(6, 6, "    return 9"), tmp_path, [excerpt], revision)


def test_assertion_feedback_keeps_observed_value_before_runner_footer():
    output = "E   AssertionError: expected behavior; observed fallback\n" + "warning\n" * 1000
    assert assertion_feedback(output) == "E   AssertionError: expected behavior; observed fallback"


def test_branch_hypothesis_stays_within_localized_terminal_branch(tmp_path):
    source = "def f(a, b):\n    if a:\n        pass\n    elif b:\n        print(b)\n"
    (tmp_path / "sample.py").write_text(source, encoding="utf-8")
    excerpt = {"path": "sample.py", "start": 1, "text": source}
    proposal, = map(json.loads, branch_hypotheses(tmp_path, [excerpt]))
    assert proposal["edits"] == [{"path": "sample.py", "first": 4, "last": 4,
                                  "replacement": "    if b:"}]
