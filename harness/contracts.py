from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Task = Literal["records", "vehicles"]
Engine = Literal["hardening", "fixed", "adaptive", "auto"]
Mode = Literal["fixture", "model"]
ToolName = Literal["read_file", "search_repo", "apply_patch"]


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task: Task
    engine: Engine = "fixed"
    routing_policy: Literal["rules", "assisted"] = "rules"
    parallel_reviews: bool = False
    context_token_limit: int = Field(default=24000, ge=512, le=128000)
    context_retrieval: Literal["auto", "structural", "fts5"] = "auto"
    mode: Mode = "fixture"
    spec: str | None = Field(default=None, min_length=1, max_length=48_000)
    source_commit: str | None = Field(default=None, pattern="^[0-9a-f]{40}$")
    require_approval: bool = False
    scenario: Literal["normal", "repair_demo"] = "normal"
    repair_limit: int = Field(default=2, ge=0, le=4)
    model_call_limit: int = Field(default=24, ge=1, le=100)
    model_token_limit: int | None = Field(default=None, ge=1)
    model_cost_limit_usd: Decimal | None = Field(default=None, gt=0, max_digits=12)
    wall_time_seconds: int = Field(default=300, ge=15, le=1200)
    allowed_tools: tuple[ToolName, ...] = ("read_file", "search_repo", "apply_patch")
    tool_call_limit: int = Field(default=12, ge=1, le=30)

    @model_validator(mode="after")
    def check_spec(self):
        if self.mode == "fixture" and self.spec is not None:
            raise ValueError("Fixture runs use a registered specification. Use model mode for an uploaded specification.")
        if self.scenario == "repair_demo" and (self.mode != "fixture" or self.task != "records"):
            raise ValueError("The controlled repair demo is only available for offline records.")
        if (self.source_commit or self.require_approval or self.parallel_reviews) and self.engine not in {"adaptive", "auto"}:
            raise ValueError("Project knowledge and repair approval are used by the adaptive engine.")
        if self.routing_policy == "assisted" and self.engine != "auto":
            raise ValueError("Assisted routing requires the auto engine.")
        if len(set(self.allowed_tools)) != len(self.allowed_tools) or len(self.allowed_tools) > 3:
            raise ValueError("Each permitted tool may be listed once.")
        return self


class Acceptance(BaseModel):
    passed: int = 0
    expected: int
    failures: list[dict[str, str]] = Field(default_factory=list)
    exit_code: int

    @property
    def accepted(self) -> bool:
        return self.exit_code == 0 and self.expected > 0 and self.passed == self.expected and not self.failures
