"""An evaluation-only planning protocol with one typed evidence read."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from harness.repository_workflow import RepositoryPlan


class CompactPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    acceptance: str = Field(min_length=1, max_length=500)
    goal: str = Field(min_length=1, max_length=250)
    files: list[str] = Field(min_length=1, max_length=3)
    read_tool: Literal["read", "search"]
    read_arg: str = Field(min_length=1, max_length=230)

    def expand(self):
        return RepositoryPlan.model_validate({
            "acceptance": [self.acceptance],
            "reads": [{"name": self.read_tool, "argument": self.read_arg}],
            "steps": [{"id": "step1", "goal": self.goal, "after": [], "paths": self.files}],
        })


def _contract(system):
    return system + (
        " Use a single planned edit step. Put only existing source paths in files. "
        "Choose one evidence read or search. Describe proposed behavior without writing the patch."
    )


class CompactPlanningModel:
    """Change only the planning response schema and preserve the shared ledger."""

    def __init__(self, backend):
        self.backend = backend
        self.ledger = backend.ledger

    def usage(self):
        return self.backend.usage()

    def user_content_allowance(self, system, schema, metadata):
        if schema is RepositoryPlan and metadata.get("purpose") == "repository_plan":
            return self.backend.user_content_allowance(_contract(system), CompactPlan, metadata)
        return self.backend.user_content_allowance(system, schema, metadata)

    def generate_json(self, *, system, user, schema, metadata):
        if schema is RepositoryPlan and metadata.get("purpose") == "repository_plan":
            reply = self.backend.generate_json(system=_contract(system), user=user, schema=CompactPlan, metadata=metadata)
            return reply.expand()
        return self.backend.generate_json(system=system, user=user, schema=schema, metadata=metadata)
