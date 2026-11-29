from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from harness.context import search, version
from harness.contracts import RunRequest
from harness.model_gateway import MeteredAdapter
from harness.planning import Plan
from harness.runtime import execute
from harness.tools import Edit, PatchCall, ReadCall, apply_patch, read


def test_scripted_adaptive_repair_keeps_original_and_tests(tmp_path):
    events = []
    result = execute(RunRequest(task="records", engine="adaptive", scenario="repair_demo"), tmp_path,
                     lambda kind, data: events.append((kind, data)))
    assert result["completed"], (result, events)
    assert result["repair_attempts"] == 1 and result["initial_failure"]
    assert result["model_usage"] is None
    traces = [data for kind, data in events if kind == "independent_acceptance" and "attempt" in data]
    assert [(item["passed"], item["expected"]) for item in traces] == [(2, 3), (3, 3)]
    assert any(kind == "subagent_result" for kind, _ in events)
    assert [data["tool"] for kind, data in events if kind == "tool_finished"] == ["read_file", "apply_patch"]
    base = tmp_path / "output" / result["batch_id"]
    candidate = tmp_path / "candidates/1/output" / result["batch_id"]
    assert "min_length=0" in (base / "src/api.py").read_text(encoding="utf-8")
    assert "min_length=1" in (candidate / "src/api.py").read_text(encoding="utf-8")
    assert (base / "tests/generated/test_records.py").read_bytes() == (candidate / "tests/generated/test_records.py").read_bytes()


def test_without_budget_keeps_failure_and_withholds_zip(tmp_path):
    result = execute(RunRequest(task="records", engine="adaptive", scenario="repair_demo", repair_limit=0),
                     tmp_path, lambda *_: None)
    assert not result["completed"] and result["acceptance"]["passed"] == 2
    assert result["repair_attempts"] == 0
    assert not (tmp_path / "application.zip").exists()


def test_vehicle_acceptance_cases_are_isolated(tmp_path):
    result = execute(RunRequest(task="vehicles"), tmp_path, lambda *_: None)
    assert result["completed"], result
    assert result["acceptance"]["passed"] == 2


def test_invalid_plan_and_scoped_tools(tmp_path):
    with pytest.raises(ValidationError, match="cycle"):
        Plan.model_validate({"steps": [
            {"role": "design", "after": ["test"]}, {"role": "code", "after": ["design"]},
            {"role": "test", "after": ["code"]},
        ]})
    src = tmp_path / "src"
    src.mkdir()
    path = src / "parsing.py"
    path.write_text("def reservation_title():\n    return 42\n", encoding="utf-8")
    assert search(tmp_path, "reservation_title")[0]["path"] == "src/parsing.py"
    assert "return 42" in read(tmp_path, ReadCall(name="read_file", argument="src/parsing.py"))["text"]
    for bad_path in ("../secret.py", "tests/generated/test_all.py", "src/../secret.py"):
        with pytest.raises(ValueError):
            read(tmp_path, ReadCall(name="read_file", argument=bad_path))
    edit = Edit(path="src/parsing.py", old="42", new="43")
    with pytest.raises(ValueError, match="version"):
        apply_patch(tmp_path, PatchCall(expected_version="0" * 64, edits=[edit]))
    assert "+    return 43" in apply_patch(tmp_path, PatchCall(expected_version=version(tmp_path), edits=[edit]))


def test_meter_counts_provider_attempts_and_missing_usage():
    events = []
    adapter = MeteredAdapter(Settings(), 2, lambda name, data: events.append((name, data)))
    adapter._request(lambda **_: SimpleNamespace(model="resolved", usage=SimpleNamespace(input_tokens=3, output_tokens=4)),
                     model="requested")
    adapter._request(lambda **_: SimpleNamespace(model="resolved"), model="requested")
    assert adapter.usage() == {"calls": 2, "input_tokens": None, "output_tokens": None,
                               "cached_input_tokens": None, "missing_usage_calls": 1}
    with pytest.raises(RuntimeError, match="budget"):
        adapter._request(lambda **_: pytest.fail("budget bypassed"), model="requested")
    assert [kind for kind, _ in events] == ["model_call_started", "model_call", "model_call_started", "model_call"]
    assert events[1][1]["input_tokens"] == 3
