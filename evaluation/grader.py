"""Run declared HTTP probes in the sandbox and judge responses outside it."""
from __future__ import annotations

import json
import sys
import tempfile
import time
from dataclasses import asdict
from datetime import date, timedelta
from itertools import groupby
from math import ceil
from pathlib import Path

from app.validators.artifacts import ValidationRunner, _copy_application
from evaluation.cases import Case
from harness.contracts import Acceptance

_PREFIX = "HARNESS_OBSERVATIONS="
_PROBE = r"""
import json
import re
import sys
from fastapi.testclient import TestClient
from src.api import app

requests = json.loads(sys.argv[1])
results = {}

def resolve(match):
    root, *parts = match.group(1).split(".")
    value = results[root]
    for key in parts:
        value = value[int(key)] if isinstance(value, list) else value[key]
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value):
        raise ValueError("Response identifier is not a URL-safe segment")
    return value

with TestClient(app, raise_server_exceptions=False) as client:
    for request in requests:
        name = request["name"]
        try:
            path = re.sub(r"\{([A-Za-z0-9_.-]+)\}", resolve, request["path"])
            response = client.request(request["method"], path, json=request["body"], params=request["params"])
            if len(response.content) > 3000:
                raise ValueError("Response exceeded benchmark size limit")
            try:
                body = response.json()
            except ValueError:
                body = response.text
            results[name] = {"status": response.status_code, "body": body}
        except Exception as error:
            results[name] = {"error": type(error).__name__}
print("HARNESS_OBSERVATIONS=" + json.dumps(results, ensure_ascii=False, separators=(",", ":")))
"""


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
            if deadline is not None and deadline <= time.monotonic():
                exit_code = 124
                break
            timeout = min(30, ceil(deadline - time.monotonic())) if deadline is not None else 30
            result = runner([sys.executable, "-c", _PROBE, json.dumps(requests)], workspace, max(1, timeout))
            line = next((line for line in reversed((result.stdout or "").splitlines())
                         if line.startswith(_PREFIX)), None)
            if result.returncode != 0 or line is None:
                exit_code = result.returncode or 2
                break
            try:
                batch = json.loads(line[len(_PREFIX):])
                if not isinstance(batch, dict) or set(batch) != {item["name"] for item in requests}:
                    raise ValueError("Invalid observation keys")
                observations.update(batch)
            except (ValueError, TypeError):
                exit_code = 2
                break
    failures = assertions(case, observations)
    if exit_code:
        failures.append({"check": "probe", "detail": f"Probe did not complete (exit {exit_code})"})
    passed = len(case.checks) - sum(item["check"] != "probe" for item in failures)
    return Acceptance(passed=passed, expected=len(case.checks), failures=failures, exit_code=exit_code)
