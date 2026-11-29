"""Run declared HTTP probes in the sandbox and judge responses outside it."""
from __future__ import annotations

import tempfile
import time
from dataclasses import asdict
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path

from app.validators.artifacts import ValidationRunner, _copy_application
from evaluation.cases import Case
from harness.contracts import Acceptance
from harness.probe import observe


def _prepare(value, anchor: date):
    if isinstance(value, dict):
        if value.keys() == {"$day_offset"}:
            return (anchor + timedelta(days=value["$day_offset"])).isoformat()
        return {key: _prepare(item, anchor) for key, item in value.items()}
    return value


def _field(value, field: str):
    for key in field.split("."):
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def _expected(value, observations):
    if isinstance(value, list):
        return [_expected(item, observations) for item in value]
    if isinstance(value, dict) and value.keys() == {"$observation"}:
        return _field(observations, value["$observation"])
    return value


def assertions(case: Case, observations: dict) -> list[dict[str, str]]:
    failures = []
    for check in case.checks:
        label = f"{check.observation}.{check.field} {check.op}"
        try:
            actual = _field(observations[check.observation], check.field)
            expected = _expected(check.expected, observations)
            if check.op == "eq":
                matches = type(actual) is type(expected) and actual == expected
            elif check.op == "eq_ref":
                expected = _field(observations, expected)
                matches = actual == expected
            elif check.op == "in":
                matches = actual in expected
            elif check.op == "contains":
                matches = expected in actual
            elif check.op == "length":
                matches = len(actual) == expected
            else:
                matches = isinstance(actual, str) and bool(actual.strip())
            if not matches:
                failures.append({"check": label, "detail": f"Observed {actual!r}; expected {expected!r}"[:400]})
        except (TypeError, IndexError, ValueError, KeyError):
            failures.append({"check": label, "detail": "Required observation or field is absent"})
    return failures


def grade(case: Case, root: Path, runner: ValidationRunner, *, anchor: date | None = None,
          deadline: float | None = None) -> Acceptance:
    if not (root / "src" / "api.py").is_file():
        return Acceptance(expected=len(case.checks), exit_code=2,
                          failures=[{"check": "application", "detail": "No generated src/api.py"}])
    observations = {}
    anchor = anchor or date.today()
    exit_code = 0
    with tempfile.TemporaryDirectory(prefix="harness-bench-") as temp:
        workspace = Path(temp) / "application"
        _copy_application(root, workspace)
        for _, group in groupby(case.requests, key=lambda item: item.process):
            requests = [_prepare(asdict(item), anchor) for item in group]
            timeout = min(30, deadline - time.monotonic()) if deadline is not None else 30
            if timeout <= 0:
                exit_code = 124
                break
            batch, exit_code = observe(runner, workspace, requests, timeout)
            if exit_code:
                break
            observations.update(batch)
    failures = assertions(case, observations)
    if exit_code:
        failures.append({"check": "probe", "detail": f"Probe did not complete (exit {exit_code})"})
    passed = len(case.checks) - sum(item["check"] != "probe" for item in failures)
    return Acceptance(passed=passed, expected=len(case.checks), failures=failures, exit_code=exit_code)
