import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from harness import adaptive, runtime
from harness.contracts import Acceptance, RunRequest
from harness.persistence import RunStore
from harness.sandbox import RunCancelled
from harness.worker import work_once


@pytest.fixture
def controlled_validation(monkeypatch):
    roots = []

    def evaluate(_task, root, _runner):
        roots.append(root)
        repaired = "min_length=1" in (root / "src" / "api.py").read_text(encoding="utf-8")
        return Acceptance(passed=3 if repaired else 2, expected=3, exit_code=0,
                          failures=[] if repaired else [{"check": "blank_title", "detail": "Accepted"}])

    monkeypatch.setattr(runtime, "evaluate", evaluate)
    monkeypatch.setattr(adaptive, "evaluate", evaluate)
    monkeypatch.setattr(adaptive.CodeValidator, "validate", lambda *_: {"passed": True})
    monkeypatch.setattr(adaptive.TestValidator, "validate", lambda *_: {"passed": True})
    return roots


@pytest.mark.parametrize("older_checkpoint", [False, True])
def test_rejected_candidate_restores_original_verdict(tmp_path, monkeypatch, controlled_validation, older_checkpoint):
    store = RunStore(tmp_path)
    run_id = store.create(RunRequest(task="records", engine="adaptive", scenario="repair_demo", require_approval=True))
    with monkeypatch.context() as checkpoint:
        if older_checkpoint:
            checkpoint.delitem(adaptive.GraphState.__annotations__, "initial_acceptance")
        assert work_once(store)
    paused = store.get(run_id)
    assert paused["status"] == "paused"
    assert paused["result"]["acceptance"]["passed"] == 3
    assert store.resume(run_id, False)
    requeued = store.get(run_id)
    assert work_once(store)
    final = store.get(run_id)
    assert final["status"] == "failed"
    assert final["result"]["acceptance"]["passed"] == 2
    assert requeued["result"] is None
    reports = [event["data"] for event in store.events(run_id, 0) if event["kind"] == "independent_acceptance"]
    assert [report["accepted"] for report in reports] == [False, True, False]
    assert len(controlled_validation) == 2
    assert not (tmp_path / run_id / "application.zip").exists()


def test_approval_publishes_package_through_api(tmp_path, monkeypatch, controlled_validation):
    monkeypatch.setenv("HARNESS_ROOT", str(tmp_path))
    from harness.api import create_app

    store = RunStore(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        created = client.post("/api/v1/runs", json={"task": "records", "engine": "adaptive", "scenario": "repair_demo",
                                                    "require_approval": True})
        assert created.status_code == 202
        run_url = "/api/v1/runs/" + created.json()["id"]
        assert work_once(store)
        assert client.get(run_url).json()["status"] == "paused"
        assert client.get(run_url + "/artifact").status_code == 404
        assert client.post(run_url + "/resume", json={"approved": True}).status_code == 202
        assert work_once(store)
        assert client.get(run_url).json()["status"] == "succeeded"
        artifact = client.get(run_url + "/artifact")
        assert artifact.status_code == 200 and artifact.content.startswith(b"PK")
        assert '"kind": "approval"' in client.get(run_url + "/events").text


def test_routed_approval_resumes_same_attempt_and_records_context(tmp_path, controlled_validation):
    store = RunStore(tmp_path)
    run_id = store.create(RunRequest(task="records", engine="auto", scenario="repair_demo", require_approval=True))
    assert work_once(store)
    paused = store.get(run_id)["result"]
    assert paused["route_pending"]["strategy"] == "adaptive"
    assert not (tmp_path / run_id / "application.zip").exists()
    assert store.resume(run_id, True)
    assert work_once(store)
    result = store.get(run_id)["result"]
    assert result["completed"] and result["route_terminal_reason"] == "accepted"
    assert result["route_attempts"][0]["batch_id"] == paused["batch_id"]
    assert (tmp_path / run_id / "application.zip").is_file()
    events = store.events(run_id, 0)
    assert sum(event["kind"] == "route_decision" for event in events) == 1
    context = [event["data"] for event in events if event["kind"] == "context_packed"]
    assert {report["stage"] for report in context} == {"planning", "repair_read", "repair_patch"}
    assert all(report["estimated_tokens"] <= report["limit"] for report in context)
    assert any(item["source"] == "independent_acceptance_and_tests"
               for report in context for item in report["items"] if item["disposition"] == "pinned")


def test_routed_repair_can_publish_from_a_relative_workspace(tmp_path, monkeypatch, controlled_validation):
    monkeypatch.chdir(tmp_path)
    result = runtime.execute(RunRequest(task="records", engine="auto", scenario="repair_demo"),
                             Path("experiments/relative-workspace"), lambda *_: None)
    assert result["completed"]
    assert Path("experiments/relative-workspace/application.zip").is_file()


@pytest.mark.parametrize("dispatched", [False, True])
def test_cancel_replaces_approval_wait_result(tmp_path, dispatched):
    store = RunStore(tmp_path)
    run_id = store.create(RunRequest(task="records", engine="adaptive", require_approval=True))
    with store.workspace_claim(run_id):
        store.finish(run_id, {"completed": False, "waiting_approval": True})

    if dispatched:
        assert store.resume(run_id, True)
        with store.workspace_claim(run_id) as claim:
            assert claim[2] is True
            assert store.cancel(run_id)
            store.finish(run_id, {"completed": True, "artifact": "application.zip"})
    else:
        assert store.cancel(run_id)

    final = store.get(run_id)
    assert final["status"] == "cancelled"
    assert final["result"] == {"completed": False, "reason": "cancelled"}
    assert store.events(run_id, 0)[-1]["data"] == {"result": final["result"]}
    assert not store.resume(run_id, True)


def test_idempotency_matches_requests_persisted_before_default_fields_were_added(tmp_path):
    store = RunStore(tmp_path)
    request = RunRequest(task="records")
    run_id = store.create(request, "same-key")
    with store.connect() as db:
        db.execute("UPDATE runs SET request=? WHERE id=?", (request.model_dump_json(exclude_defaults=True), run_id))
    assert store.create(request, "same-key") == run_id
    with pytest.raises(ValueError, match="another payload"):
        store.create(RunRequest(task="vehicles"), "same-key")


@pytest.mark.parametrize("stop", ["deadline", "cancel"])
def test_stop_during_package_creation_prevents_publication(tmp_path, monkeypatch, controlled_validation, stop):
    clock = SimpleNamespace(now=0.0, cancelled=False)
    monkeypatch.setattr(runtime, "time", SimpleNamespace(perf_counter=lambda: clock.now))

    def build_package(_):
        if stop == "deadline":
            clock.now = 1.0
        else:
            clock.cancelled = True
        return b"package contents"

    monkeypatch.setattr(runtime, "application_package", build_package)
    with pytest.raises(TimeoutError if stop == "deadline" else RunCancelled):
        runtime.execute(RunRequest(task="records"), tmp_path, lambda *_: None,
                        remaining_seconds=1, cancelled=lambda: clock.cancelled)
    assert not (tmp_path / "application.zip").exists()
    assert not (tmp_path / "application.tmp").exists()


def test_observer_gets_fractional_budget_and_emits_acceptance_trace(tmp_path, monkeypatch, controlled_validation):
    class Sandbox:
        def observe(self, workspace, requests, timeout):
            assert workspace.is_dir()
            assert requests == ["request"]
            assert timeout == 0.5
            return subprocess.CompletedProcess([], 0, "", "")

    def evaluate(_task, root, runner):
        assert runner.observe(root, ["request"], 35).returncode == 0
        return Acceptance(passed=3, expected=3, exit_code=0)

    monkeypatch.setattr(runtime, "evaluate", evaluate)
    monkeypatch.setattr(runtime, "time", SimpleNamespace(perf_counter=lambda: 0.0))
    events = []
    result = runtime.execute(RunRequest(task="records"), tmp_path,
                             lambda kind, data: events.append((kind, data)), sandbox=Sandbox(), remaining_seconds=0.5)
    assert result["completed"]
    traces = [(kind, event) for kind, event in events if kind.startswith("execution_")]
    assert [kind for kind, _ in traces] == ["execution_started", "execution_finished"]
    assert {event["profile"] for _, event in traces} == {"acceptance"}
    assert traces[0][1]["span_id"] == traces[1][1]["span_id"]
