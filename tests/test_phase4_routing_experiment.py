import json
import subprocess

from pydantic import BaseModel

from app.validators.artifacts import SMOKE_SCRIPT
from evaluation import phase4_routing


def test_matrix_is_seeded_and_paired():
    rows = phase4_routing.build_matrix(("records", "startup-fault"), 2, 17)
    assert rows == phase4_routing.build_matrix(("records", "startup-fault"), 2, 17)
    assert len(rows) == len(set(rows)) == 14
    for case in ("records", "startup-fault"):
        assert {(policy, repeat) for selected, policy, repeat in rows if selected == case} >= {
            ("rules", 1), ("assisted", 1), ("rules", 2), ("assisted", 2),
        }


def test_startup_failure_is_injected_only_in_first_strategy(monkeypatch, tmp_path):
    class Fixture:
        def __call__(self, command, cwd, timeout):
            return subprocess.CompletedProcess(command, 0, "ok", "")

    class Advice(BaseModel):
        strategy: str

    def fake_execute(request, folder, emit, *, sandbox, routing_advisor):
        advice = routing_advisor.generate_json(schema=Advice)
        assert advice.strategy == "fixed"
        emit("route_decision", {"attempt": 1, "strategy": advice.strategy})
        command = ["python", "-c", SMOKE_SCRIPT]
        assert sandbox(command, folder, 2).returncode == 1
        assert sandbox(command, folder, 2).returncode == 1
        emit("route_decision", {"attempt": 2, "strategy": "adaptive"})
        assert sandbox(command, folder, 2).returncode == 0
        return {"completed": True, "acceptance": {"passed": 3, "expected": 3}}

    monkeypatch.setattr(phase4_routing, "FixtureExecutor", Fixture)
    monkeypatch.setattr(phase4_routing, "execute", fake_execute)
    row = phase4_routing._attempt(tmp_path, "startup-fault", "assisted", 1, "fixture")
    assert row["injected_startup_failures"] == 2
    assert row["fault_recovered"]
    assert row["decision_path"] == ["fixed", "adaptive"]
    assert row["advisor"] == "scripted"
    assert row["scripted_advice_calls"] == 1
    assert row["provider_calls_observed"] == 0
    assert row["model_usage"] is None
    events = [json.loads(line) for line in (tmp_path / row["events"]).read_text().splitlines()]
    assert [event["kind"] for event in events].count("benchmark_fault_injected") == 2
    assert phase4_routing.summarize([row])["assisted"]["fault_recovered"] == 1



def test_paired_report_preserves_case_and_timing_delta():
    common = {"case": "records", "repeat": 1, "completed": True}
    rule = {**common, "policy": "rules", "wall_ms": 120, "decision_path": ["hardening"]}
    assisted = {**common, "policy": "assisted", "wall_ms": 135, "decision_path": ["fixed"]}
    assert phase4_routing.paired_comparison([assisted, rule]) == [{
        "case": "records", "repeat": 1, "rules_completed": True, "assisted_completed": True,
        "assisted_minus_rules_wall_ms": 15, "rules_path": ["hardening"], "assisted_path": ["fixed"],
    }]
