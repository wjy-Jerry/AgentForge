from app.adapters.llm import MockLLMAdapter
from app.agents.fallback import GENERIC_TESTS, generic_code, mock_design
from harness.planning import Plan, Step
from harness.tools import Edit, PatchCall, ReadCall

_CORRECT = "title: str = Field(min_length=1)"
_FAULT = "title: str = Field(min_length=0)"


class ScriptedRepairAdapter(MockLLMAdapter):
    """Deterministic fault injection and repair decisions for the records demo."""

    available = True

    def generate_json(self, **kwargs):
        schema = kwargs["schema"]
        if schema is Plan:
            return Plan(steps=[
                Step(role="test", after=["code", "review", "contract_review"]), Step(role="review", after=["code"]),
                Step(role="contract_review", after=["code"]),
                Step(role="code", after=["design"]), Step(role="design", after=[]),
            ])
        if schema is ReadCall:
            return ReadCall(name="read_file", argument="src/api.py")
        if schema is PatchCall:
            version = kwargs["user"].splitlines()[0].removeprefix("workspace_version=")
            return PatchCall(expected_version=version, edits=[Edit(path="src/api.py", old=_FAULT, new=_CORRECT)])
        if schema.__name__ == "CodeGenerationResult":
            result = generic_code(mock_design("# Task Tracker\nWeb records"))
            result["manifest"]["strategy"] = "scripted-records"
            if "Structured repair feedback" not in kwargs["user"]:
                for entry in result["files"]:
                    if entry["path"] == "src/api.py":
                        entry["content"] = entry["content"].replace(_CORRECT, _FAULT)
            return schema.model_validate(result)
        if schema.__name__ == "TestGenerationResult":
            return schema.model_validate({
                "files": [{"path": "tests/generated/test_records.py", "content": GENERIC_TESTS}],
                "test_plan_markdown": "Record lifecycle and blank title rejection.",
            })
        return super().generate_json(**kwargs)
