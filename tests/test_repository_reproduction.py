import subprocess
import sys

import pytest
from pydantic import ValidationError

from harness.repository_reproduction import Reproduction, render_reproduction


def case(**changes):
    return Reproduction.model_validate({
        "path": "src/pkg/calc.py", "function": "scale", "args": [2], "kwargs": {"factor": 3},
        "expected": {"kind": "return", "value": 6},
    } | changes)


@pytest.mark.parametrize(("spec", "code", "output"), [
    (case(), "def scale(n, *, factor): return n * factor", "matched"),
    (case(), "def scale(n, *, factor): return n + factor", "mismatch"),
    (case(), "def scale(n, *, factor): return True", "mismatch"),
    (case(), "def scale(n, *, factor): return b'6'", "test_error"),
    (case(), "def scale(n): return n", "test_error"),
    (case(), "def different(n, *, factor): return 6", "test_error"),
    (case(), "import nonexistent_reproduction_dependency", "import_error"),
    (case(), "def scale(n, *, factor): raise FileNotFoundError", "environment_error"),
    (case(expected={"kind": "raises", "exception": "ValueError"}),
     "def scale(n, *, factor): raise ValueError", "matched"),
    (case(expected={"kind": "raises", "exception": "ValueError"}),
     "def scale(n, *, factor): return 'normal value'", "mismatch"),
    (case(expected={"kind": "raises", "exception": "ValueError"}),
     "def scale(n, *, factor): raise KeyError", "mismatch"),
])
def test_fixed_reproduction_distinguishes_business_behavior_from_invalid_evidence(tmp_path, spec, code, output):
    snapshot = tmp_path / "snapshot"
    module = snapshot / "src/pkg/calc.py"
    module.parent.mkdir(parents=True)
    module.write_text(code, encoding="utf-8")
    probe = tmp_path / "reproduction.py"
    probe.write_text(render_reproduction(spec, ("src/pkg",)), encoding="utf-8")
    completed = subprocess.run([sys.executable, "-I", str(probe)], cwd=snapshot, capture_output=True, text=True,
                               timeout=10)
    assert completed.stdout.strip() == "HARNESS_REPRODUCTION_OUTCOME=" + output
    assert completed.returncode == {"matched": 0, "mismatch": 1}.get(output, 2)
    assert completed.stderr == ""


def test_model_data_cannot_be_rendered_as_python_source(tmp_path):
    snapshot = tmp_path / "snapshot"
    module = snapshot / "src/pkg/calc.py"
    module.parent.mkdir(parents=True)
    module.write_text("def scale(value): return value", encoding="utf-8")
    value = "'''\nraise RuntimeError('should stay data')\n#\\🍎"
    spec = case(args=[value], kwargs={}, expected={"kind": "return", "value": value})
    probe = tmp_path / "reproduction.py"
    probe.write_text(render_reproduction(spec, ("src/pkg",)), encoding="utf-8")
    completed = subprocess.run([sys.executable, "-I", str(probe)], cwd=snapshot, capture_output=True, text=True,
                               timeout=10)
    assert completed.returncode == 0 and not completed.stderr


@pytest.mark.parametrize("override", [
    {"function": "__getattr__"}, {"function": "calc.scale"}, {"kwargs": {"not-valid": 2}},
    {"args": [float("nan")]}, {"args": ["s" * 5_000]}, {"source": "arbitrary Python"},
    {"expected": {"kind": "raises", "exception": "FileNotFoundError"}},
])
def test_rejects_unbounded_or_untyped_reproduction(override):
    with pytest.raises(ValidationError):
        case(**override)


@pytest.mark.parametrize("path", ["../calc.py", "src/other/calc.py", "src/pkg/test_calc.py", "src/pkg/_private.py"])
def test_probe_target_must_be_a_public_in_scope_module(path):
    with pytest.raises(ValueError):
        render_reproduction(case(path=path), ("src/pkg",))
