from hashlib import sha256
import json

import pytest

from evaluation.public_bug_repair import anchored_edits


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
