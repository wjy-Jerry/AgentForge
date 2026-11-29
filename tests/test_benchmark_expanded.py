import json
import subprocess
from datetime import date

from evaluation.cases import CASES
from evaluation.expanded import aggregate, build_matrix
from evaluation.grader import assertions, grade


def test_versioned_suite_is_independent_and_has_explicit_applicability():
    cases = list(CASES.values())
    assert len(cases) == 20
    assert len({case.specification() for case in cases}) == 20
    assert sum(case.split == "holdout" for case in cases) == 5
    assert all(case.requests and case.checks for case in cases)
    engines = ["original", "hardening", "fixed", "adaptive"]
    rows = build_matrix(cases, engines, 1, 7)
    assert rows == build_matrix(cases, engines, 1, 7)
    assert len(rows) == 76
    assert sum(engine == "original" for _, _, engine in rows) == 16


def test_independent_grader_checks_restart_without_sending_expected_assertions(tmp_path):
    case = CASES["records-process-restart"]
    src = tmp_path / "src"
    src.mkdir()
    (src / "api.py").write_text("# runner stub", encoding="utf-8")
    invocations = []
    packet = {"id": "abc", "title": "Survive service restart"}

    def runner(args, cwd, timeout):
        assert "Required observation" not in args[-2]
        assert "expected" not in args[-1]
        requests = json.loads(args[-1])
        name = requests[0]["name"]
        invocations.append((cwd, name))
        body = packet if name == "created" else [packet]
        wire = json.dumps({name: {"status": 200, "body": body}})
        return subprocess.CompletedProcess(args, 0, stdout="HARNESS_OBSERVATIONS=" + wire, stderr="")

    report = grade(case, tmp_path, runner, anchor=date(2026, 11, 29))
    assert report.accepted
    assert [name for _, name in invocations] == ["created", "listed"]
    assert invocations[0][0] == invocations[1][0]
    assert len(assertions(case, {"created": {"status": 200, "body": packet}, "listed": {"body": []}})) == 1


def test_grade_fails_closed_on_malformed_observations(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "api.py").write_text("# runner stub", encoding="utf-8")
    case = CASES["records-create-read"]

    def runner(args, _cwd, _timeout):
        return subprocess.CompletedProcess(args, 0, stdout="HARNESS_OBSERVATIONS=[]", stderr="")

    report = grade(case, tmp_path, runner)
    assert not report.accepted
    assert report.passed == 0
    assert report.expected == len(case.checks)


def test_cost_unknown_and_split_denominators_stay_separate():
    base = {"engine": "fixed", "mode": "model", "elapsed_ms": 30, "cohort": "generation",
            "acceptance": {"passed": 1, "expected": 1}, "completed": True, "failure_reason": None,
            "model_usage": {"input_tokens": 5, "output_tokens": 2, "missing_usage_calls": 0, "estimated_cost_usd": "0.02"}}
    rows = [
        {**base, "split": "development"},
        {**base, "split": "holdout", "model_usage": None, "failure_reason": "pipeline_failed", "completed": False,
         "acceptance": {"passed": 0, "expected": 1}},
    ]
    summary = aggregate(rows)["generation"]
    assert summary["all"]["fixed"]["task_completion_rate"] == 0.5
    assert summary["all"]["fixed"]["estimated_cost_usd"] is None
    assert summary["all"]["fixed"]["failure_reasons"] == {"pipeline_failed": 1}
    assert summary["development"]["fixed"]["estimated_cost_usd"] == "0.02"
