from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Task = Literal["records", "vehicles"]
Engine = Literal["hardening", "fixed", "adaptive"]
Mode = Literal["fixture", "model"]


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task: Task
    engine: Engine = "fixed"
    mode: Mode = "fixture"
    spec: str | None = Field(default=None, min_length=1, max_length=48_000)
    repair_limit: int = Field(default=2, ge=0, le=4)
    model_call_limit: int = Field(default=24, ge=1, le=100)

    @model_validator(mode="after")
    def check_spec(self):
        if self.mode == "fixture" and self.spec is not None:
            raise ValueError("Fixture runs use a registered specification. Use model mode for an uploaded specification.")
        return self


class Acceptance(BaseModel):
    passed: int = 0
    expected: int
    failures: list[dict[str, str]] = Field(default_factory=list)
    exit_code: int

    @property
    def accepted(self) -> bool:
        return self.exit_code == 0 and self.expected > 0 and self.passed == self.expected and not self.failures
