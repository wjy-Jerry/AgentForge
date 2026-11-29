import json

from harness.contracts import RunRequest
from harness.routing import RouteAdvice, route


def run(folder, request, attempt, *, spec=b"build a records application", advisor=None, seconds=60):
    events = []
    result = route(request, folder, lambda kind, data: events.append((kind, data)), lambda: seconds,
                   spec, None, advisor, attempt)
    return result, events


def test_escalation_publishes_only_the_accepted_candidate(tmp_path):
    def attempt(request, target):
        target.mkdir(parents=True)
        assert not (tmp_path / "application.zip").exists()
        (target / "application.zip").write_bytes(request.engine.encode())
        return {"completed": request.engine == "adaptive", "pipeline_status": "succeeded",
                "artifact": "application.zip" if request.engine == "adaptive" else None}

    result, events = run(tmp_path, RunRequest(task="records", engine="auto"), attempt)
    assert result["completed"] and (tmp_path / "application.zip").read_bytes() == b"adaptive"
    assert [data["strategy"] for event, data in events if event == "route_decision"] == ["hardening", "adaptive"]
    assert events[2][1]["reason"] == "independent_rejection"


def test_budget_disallows_escalation(tmp_path):
    result, _ = run(tmp_path, RunRequest(task="records", engine="auto", model_call_limit=3),
                    lambda *_: {"completed": False, "pipeline_status": "failed"})
    assert result["route_terminal_reason"] == "insufficient_escalation_budget"
    assert len(result["route_attempts"]) == 1


def test_advisor_cannot_bypass_approval_and_sees_only_features(tmp_path):
    class Advisor:
        def generate_json(self, **kwargs):
            assert kwargs["schema"] is RouteAdvice
            assert "RAW_SPEC" not in kwargs["user"]
            assert json.loads(kwargs["user"])["eligible"] == ["adaptive", "parallel"]
            return {"strategy": "fixed"}

    def attempt(request, target):
        assert request.engine == "adaptive" and request.require_approval
        return {"completed": False, "waiting_approval": True}

    request = RunRequest(task="records", engine="auto", require_approval=True, routing_policy="assisted")
    result, events = run(tmp_path, request, attempt, spec=b"RAW_SPEC", advisor=Advisor())
    assert result["route_pending"]["reason"] == "advisor_ineligible"
    assert len(events) == 1
    result, events = run(tmp_path, request, attempt)
    assert result["waiting_approval"]
    assert not events


def test_explicit_parallel_and_insufficient_initial_budget(tmp_path):
    def attempt(request, target):
        assert request.engine == "adaptive" and request.parallel_reviews
        return {"completed": False, "pipeline_status": "failed"}

    request = RunRequest(task="records", engine="auto", parallel_reviews=True)
    result, _ = run(tmp_path, request, attempt)
    assert result["route_attempts"][0]["strategy"] == "parallel"
    result, events = run(tmp_path / "limited", request, attempt, seconds=17)
    assert result["route_terminal_reason"] == "insufficient_initial_budget"
    assert [kind for kind, _ in events] == ["route_terminal"]
