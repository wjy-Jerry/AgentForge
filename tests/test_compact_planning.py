from evaluation.compact_planning import CompactPlan, CompactPlanningModel
from harness.repository_workflow import RepositoryPlan


def test_one_step_preserves_model_content_and_uses_same_schema_for_allowance():
    observed = []

    class Backend:
        ledger = object()

        def user_content_allowance(self, system, schema, metadata):
            observed.append((system, schema, metadata))
            return 123

        def generate_json(self, *, system, user, schema, metadata):
            assert user == "public issue"
            assert observed[-1] == (system, schema, metadata)
            return schema(acceptance="fix behavior", goal="update implementation", files=["src/code.py"],
                          read_tool="search", read_arg="shared behavior")

    model = CompactPlanningModel(Backend())
    meta = {"purpose": "repository_plan"}
    assert model.user_content_allowance("plan", RepositoryPlan, meta) == 123
    assert observed[0][1] is CompactPlan
    result = model.generate_json(system="plan", user="public issue", schema=RepositoryPlan, metadata=meta)
    assert result.steps[0].paths == ["src/code.py"]
    assert result.steps[0].goal == "update implementation"
    assert result.reads[0].argument == "shared behavior"
    assert result.acceptance == ["fix behavior"]
