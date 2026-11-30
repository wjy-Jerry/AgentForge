"""Render a bounded behavioral probe without executing model-written test code."""
from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from harness.repository_patch import assert_editable

ReproductionOutcome = Literal["matched", "mismatch", "import_error", "environment_error", "test_error"]
_NAME = r"^[A-Za-z][A-Za-z0-9_]{0,79}$"
_MAX_SPEC_BYTES = 4096


class ReturnValue(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["return"]
    value: JsonValue


class RaisesException(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["raises"]
    exception: Literal["ValueError", "TypeError", "KeyError", "IndexError", "OverflowError", "ZeroDivisionError"]


class Reproduction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str = Field(min_length=1, max_length=230, description="Existing Python source path in the repository")
    function: str = Field(pattern=_NAME, description="Public module-level Python function")
    args: list[JsonValue] = Field(default_factory=list, max_length=12)
    kwargs: dict[Annotated[str, Field(pattern=_NAME)], JsonValue] = Field(default_factory=dict, max_length=12)
    expected: Annotated[ReturnValue | RaisesException, Field(discriminator="kind")]

    @model_validator(mode="after")
    def bounded_json(self):
        if len(json.dumps(self.model_dump(), ensure_ascii=True, allow_nan=False).encode("ascii")) > _MAX_SPEC_BYTES:
            raise ValueError("Reproduction arguments and expectation exceed the JSON budget.")
        return self


def render_reproduction(spec: Reproduction, write_roots: tuple[str, ...]) -> str:
    """Build the fixed runner with a JSON literal for the selected public function."""
    assert_editable(spec.path, write_roots)
    path = PurePosixPath(spec.path)
    module_parts = path.with_suffix("").parts
    if module_parts[0] == "src" and len(module_parts) > 1:
        module_parts = module_parts[1:]
    if module_parts[-1] == "__init__":
        module_parts = module_parts[:-1]
    if not module_parts or any(part.startswith("_") or not part.isascii() or not part.isidentifier()
                               for part in module_parts):
        raise ValueError("Reproduction requires a public importable Python module.")
    payload = json.dumps({**spec.model_dump(), "module": ".".join(module_parts)}, ensure_ascii=True, allow_nan=False)
    return f"SPEC_TEXT = {payload!r}\n" + _RUNNER


_RUNNER = r'''
import contextlib
import importlib
import inspect
import json
import os
import sys
from pathlib import Path

SPEC = json.loads(SPEC_TEXT)
EXPECTED = SPEC["expected"]
DOMAIN_EXCEPTIONS = (ValueError, TypeError, KeyError, IndexError, OverflowError, ZeroDivisionError)
MARKER = "HARNESS_REPRODUCTION_OUTCOME="


def canonical(value):
    if type(value) is list:
        value = [canonical(item) for item in value]
    elif type(value) is dict and all(type(key) is str for key in value):
        value = {key: canonical(item) for key, item in value.items()}
    elif value is not None and type(value) not in (bool, int, float, str):
        raise TypeError("Reproduction supports plain JSON values.")
    return value


def normalized(value):
    return json.dumps(canonical(value), allow_nan=False, sort_keys=True, separators=(",", ":"))


def evaluate():
    root = Path.cwd()
    source = root / SPEC["path"]
    if not source.is_file() or source.resolve() != source:
        return "import_error"
    sys.path[0:0] = [str(root / "src"), str(root)]
    try:
        module = importlib.import_module(SPEC["module"])
        module_file = getattr(module, "__file__", None)
        if module_file is None or Path(module_file).resolve() != source:
            return "import_error"
    except Exception:
        return "import_error"

    function = vars(module).get(SPEC["function"])
    if not inspect.isfunction(function) or inspect.iscoroutinefunction(function) or inspect.isgeneratorfunction(function):
        return "test_error"
    try:
        inspect.signature(function).bind(*SPEC["args"], **SPEC["kwargs"])
    except (TypeError, ValueError):
        return "test_error"

    try:
        observed = function(*SPEC["args"], **SPEC["kwargs"])
    except DOMAIN_EXCEPTIONS as error:
        if EXPECTED["kind"] == "raises" and type(error) in DOMAIN_EXCEPTIONS and type(error).__name__ == EXPECTED["exception"]:
            return "matched"
        return "mismatch"
    except (ImportError, OSError) as error:
        return "import_error" if isinstance(error, ImportError) else "environment_error"
    except Exception:
        return "test_error"

    if EXPECTED["kind"] == "raises":
        return "mismatch"
    try:
        return "matched" if normalized(observed) == normalized(EXPECTED["value"]) else "mismatch"
    except (TypeError, ValueError, RecursionError):
        return "test_error"


with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
    result = evaluate()
print(MARKER + result, flush=True)
raise SystemExit(0 if result == "matched" else 1 if result == "mismatch" else 2)
'''
