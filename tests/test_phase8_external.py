import json
import os
import subprocess
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from evaluation.phase8_external import Decision, TypedModel, run_external
from harness.repository_profiles import Profile
from harness.repository_sandbox import RepositoryTestResult


def test_external_model_cannot_select_an_unrestricted_tool():
    with pytest.raises(ValidationError):
        Decision.model_validate({"actions": [{"kind": "command", "name": "arbitrary"}]})
    with pytest.raises(ValidationError):
        Decision.model_validate({"actions": [{"kind": "read", "path": "app.py", "execute": True}]})


def git(root, *args):
    env = {"GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.test",
           "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.test"}
    return subprocess.check_output(["git", "-C", str(root), *args], env=os.environ | env).decode().strip()


@pytest.mark.parametrize("compact_history", [False, True])
def test_official_miniloop_uses_typed_edits_and_separate_holdout(tmp_path, compact_history):
    if not find_spec("minisweagent"):
        pytest.skip("Optional core is installed separately.")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet")
    (repo / "pkg").mkdir()
    original = "def value():\n    return 0\n"
    (repo / "pkg" / "app.py").write_bytes(original.encode())
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "fixture")
    feedback, holdout = tmp_path / "feedback.py", tmp_path / "private_holdout.py"
    feedback.write_text("# test fixture", encoding="utf-8")
    holdout.write_text("# blind fixture", encoding="utf-8")
    profile = Profile(source=repo, commit=git(repo, "rev-parse", "HEAD"), issue="Return a one from value.",
                      hidden=feedback, write_roots=("pkg",), model_call_limit=3)

    class Adapter:
        calls = 0

        def generate_json(self, *, system, user, schema, metadata):
            assert "# blind fixture" not in system + user
            self.calls += 1
            if self.calls == 1:
                return schema.model_validate({"actions": [
                    {"kind": "read", "path": "../private_holdout.py"},
                    {"kind": "read", "path": "pkg/app.py"},
                ]})
            payload = json.loads(user)
            assert any("not an imported source" in str(value) or "repository scope" in str(value)
                       for value in payload.values())
            assert any("return 0" in str(value) for value in payload.values())
            return schema.model_validate({"actions": [
                {"kind": "edit", "edits": [{"path": "pkg/app.py", "operation": "replace",
                                           "old": "return 0", "new": "return 1"}]},
                {"kind": "submit"},
            ]})

        def usage(self):
            return {"calls": self.calls, "input_tokens": 999, "output_tokens": 99}

    order = []

    class Backend:
        def test(self, workspace, *, selector, hidden, timeout):
            assert timeout > 0
            order.append(hidden)
            changed = "return 1" in (workspace / "pkg/app.py").read_text(encoding="utf-8")
            fails_feedback = not changed and hidden is not None
            return RepositoryTestResult(1 if fails_feedback else 0,
                                        {"tests": 1, "failures": int(fails_feedback), "errors": 0, "skipped": 0})

    events = []
    result = run_external(SimpleNamespace(profile=profile, holdout=holdout), tmp_path / "run",
                          lambda kind, data: events.append((kind, data)), None, "fixture", Backend(), model=Adapter(),
                          compact_history=compact_history)
    assert result["status"] == "succeeded", result
    assert result["waiting_approval"] and result["metrics"]["independent_passed"] == 1
    assert order == [None, feedback, None, feedback, holdout]
    assert git(repo, "status", "--porcelain") == ""
    assert (tmp_path / "run" / "draft.patch").is_file()
    assert not (tmp_path / "run" / "application.patch").exists()
    assert events[0][1]["core"] == "mini-swe-agent"


def test_compact_history_keeps_latest_source_without_replaying_full_edit():
    original = 'def value():\n    return "original"\n'
    edit = {"kind": "edit", "edits": [{"path": "pkg/app.py", "operation": "replace",
                                      "old": original, "new": original * 60}]}
    observation = json.dumps({"path": "pkg/app.py", "text": original})
    messages = [{"role": "system", "content": "policy"}, {"role": "user", "content": "request"},
                {"role": "user", "content": observation},
                {"role": "assistant", "content": json.dumps([edit]), "extra": {"actions": [edit]}},
                {"role": "user", "content": observation}]
    submitted = []

    def generate(**kwargs):
        submitted.append(kwargs["user"])
        return Decision.model_validate({"actions": [{"kind": "submit"}]})

    profile = SimpleNamespace(write_roots=("pkg",), context_token_limit=11000)
    for compact in (False, True):
        TypedModel(SimpleNamespace(generate_json=generate), profile, lambda *_: None, ValueError,
                   compact_history=compact).query(messages)
    payload = json.loads(submitted[1])
    assert "prior_2" not in payload
    assert payload["prior_3"] == [{"kind": "edit", "paths": ["pkg/app.py"]}]
    assert payload["prior_4"]["text"] == original
    assert len(submitted[1].encode()) < len(submitted[0].encode()) / 4


def test_budget_aware_history_keeps_current_result_inside_wire_allowance():
    captured, receipts = [], []

    def generate(**kwargs):
        captured.append(kwargs["user"])
        return Decision.model_validate({"actions": [{"kind": "submit"}]})

    adapter = SimpleNamespace(generate_json=generate, user_content_allowance=lambda *_: 220)
    profile = SimpleNamespace(write_roots=("pkg",), context_token_limit=11000)
    model = TypedModel(adapter, profile, lambda *row: receipts.append(row), ValueError,
                       compact_history=True, budget_aware=True)
    model.query([
        {"role": "system", "content": "policy"}, {"role": "user", "content": "request"},
        {"role": "user", "content": json.dumps({"text": "longer prior source\n" * 30})},
        {"role": "user", "content": json.dumps({"text": "latest source\n"})},
    ])
    payload = json.loads(captured[0])
    assert payload["task"] == "request" and payload["prior_3"]["text"] == "latest source\n"
    assert "prior_2" not in payload and len(json.dumps(captured[0]).encode()) - 2 <= 220
    assert receipts[0][0] == "external_context_refit"
