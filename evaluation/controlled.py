"""Deterministic fault and decision replay for orchestration comparisons."""
from __future__ import annotations

from app.adapters.llm import MockLLMAdapter
from app.agents.fallback import GENERIC_TESTS, generic_code, mock_design
from harness.planning import Plan, Step
from harness.tools import Edit, PatchCall, ReadCall

_TRIM_TEST = """
def test_release_r2_trims_title(client):
    title = '  Lead  Draft  '
    created = client.post('/records', json={'title': title}).json()
    assert created['title'] == 'Lead  Draft'
    assert client.get('/records').json()[0]['title'] == 'Lead  Draft'
"""

# Each tuple holds a broken code fragment and its intended correction. All
# benchmark adapters receive the same initial defect and correction per task.
_PATCHES = {
    "blank-title": (("src/api.py", "title: str = Field(min_length=0)", "title: str = Field(min_length=1)"),),
    "cross-file": (
        ("src/api.py", "service.create(request.title.upper(), request.description)",
         "service.create(request.title, request.description)"),
        ("src/services.py", "'title': title + '!'", "'title': title"),
    ),
    "read-failure": (
        ("src/api.py", "raise HTTPException(400, 'Record not found')",
         "raise HTTPException(404, 'Record not found')"),
    ),
    "trim": (("src/services.py", "'title': title", "'title': title.strip()"),),
}

_EXACT_TITLE_TEST = """
def test_api_preserves_exact_title(client):
    created = client.post('/records', json={'title': 'lower and Mixed'}).json()
    assert created['title'] == 'lower and Mixed'
"""


class ControlledAdapter(MockLLMAdapter):
    available = True

    def __init__(self, fault: str, emit):
        self.fault = fault
        self.emit = emit
        self.read_calls = 0
        self.edits = _PATCHES[fault]

    def _result(self, repair: bool):
        result = generic_code(mock_design("# Benchmark record service"))
        result["manifest"]["strategy"] = "benchmark-controlled"
        entries = {entry["path"]: entry for entry in result["files"]}
        for path, broken, correct in self.edits:
            entry = entries[path]
            previous = broken if self.fault == "trim" else correct
            current = (correct if repair else broken)
            if entry["content"].count(previous) != 1:
                raise RuntimeError(f"Frozen injection no longer matches {path}")
            entry["content"] = entry["content"].replace(previous, current)
        return result

    def generate_json(self, **kwargs):
        schema = kwargs["schema"]
        if schema is Plan:
            return Plan(steps=[
                Step(role="test", after=["code", "review", "contract_review"]),
                Step(role="review", after=["code"]),
                Step(role="contract_review", after=["code"]),
                Step(role="code", after=["design"]),
                Step(role="design", after=[]),
            ])
        if schema is ReadCall:
            self.read_calls += 1
            path = "src/api.py"
            if self.fault == "read-failure" and self.read_calls == 1:
                path = "src/missing.py"
                self.emit("benchmark_fault_injected", {"kind": "missing_read_target", "path": path})
            return ReadCall(name="read_file", argument=path)
        if schema is PatchCall:
            version = kwargs["user"].splitlines()[0].removeprefix("workspace_version=")
            return PatchCall(expected_version=version, edits=[
                Edit(path=path, old=broken, new=correct) for path, broken, correct in self.edits
            ])
        if schema.__name__ == "CodeGenerationResult":
            repaired = "Structured repair feedback" in kwargs["user"]
            self.emit("benchmark_scripted_generation", {"repair": repaired, "fault": self.fault})
            return schema.model_validate(self._result(repaired))
        if schema.__name__ == "TestGenerationResult":
            extra = {"trim": _TRIM_TEST, "cross-file": _EXACT_TITLE_TEST}.get(self.fault, "")
            return schema.model_validate({
                "files": [{"path": "tests/generated/test_records.py", "content": GENERIC_TESTS + extra}],
                "test_plan_markdown": "Record lifecycle and one frozen release invariant.",
            })
        return super().generate_json(**kwargs)
