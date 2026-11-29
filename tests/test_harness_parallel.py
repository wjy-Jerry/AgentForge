from threading import Barrier, get_ident

import pytest

from harness import adaptive
from harness.contracts import RunRequest
from harness.planning import Plan, Step
from harness.runtime import execute


def test_frontier_obeys_dependencies_not_list_order():
    plan = Plan(steps=[Step(role="test", after=["code", "contract_review"]), Step(role="review", after=["code"]),
                       Step(role="contract_review", after=["code"]), Step(role="code", after=["design"]),
                       Step(role="design", after=[])])
    assert plan.ready([]) == ["design"]
    assert plan.ready(["design", "code"]) == ["review", "contract_review"]
    assert plan.ready(["design", "code", "contract_review"]) == ["test", "review"]


def test_review_fanout_is_concurrent_joins_in_plan_order_and_resumes(tmp_path, monkeypatch):
    barrier = Barrier(2)
    worker_threads = {}
    real_review = adaptive.collect_review

    def simultaneous_review(root, job):
        worker_threads[job["role"]] = get_ident()
        barrier.wait(timeout=8)
        return real_review(root, job)

    monkeypatch.setattr(adaptive, "collect_review", simultaneous_review)
    events = []

    def crash_before_join_checkpoint(kind, payload):
        events.append((kind, payload))
        if kind == "subagent_wave_finished":
            raise RuntimeError("simulated interruption after parallel workers completed")

    request = RunRequest(task="records", engine="adaptive")
    with pytest.raises(RuntimeError, match="interruption after parallel"):
        execute(request, tmp_path, crash_before_join_checkpoint)
    assert set(worker_threads) == {"review", "contract_review"}
    assert len(set(worker_threads.values())) == 2
    assert not any(kind == "node_started" and data["node"] == "test" for kind, data in events)

    def no_duplicate_workers(*_):
        pytest.fail("Completed review worker was unexpectedly dispatched again")

    monkeypatch.setattr(adaptive, "collect_review", no_duplicate_workers)
    resumed = []
    result = execute(request, tmp_path, lambda kind, payload: resumed.append((kind, payload)))
    assert result["completed"], result
    reviewed = [data for kind, data in resumed if kind == "subagent_result"]
    assert [data["node"] for data in reviewed] == ["review", "contract_review"]
    assert reviewed[1]["citations"] and not reviewed[1]["unresolved_routes"]
    assert sum(kind == "subagent_wave_started" for kind, _ in resumed) == 0
    assert next(index for index, (kind, data) in enumerate(resumed) if kind == "node_started" and data["node"] == "test") > (
        max(index for index, (kind, _) in enumerate(resumed) if kind == "subagent_result")
    )


def test_review_worker_io_failure_blocks_dependent_testing(tmp_path, monkeypatch):
    real_review = adaptive.collect_review

    def failed_review(root, job):
        if job["role"] == "review":
            raise OSError("fixture read failed")
        return real_review(root, job)

    monkeypatch.setattr(adaptive, "collect_review", failed_review)
    events = []
    result = execute(RunRequest(task="records", engine="adaptive"), tmp_path,
                     lambda kind, data: events.append((kind, data)))
    assert not result["completed"] and result["pipeline_status"] == "failed"
    assert not (tmp_path / "application.zip").exists()
    assert not any(kind == "node_started" and data["node"] == "test" for kind, data in events)
    assert any(kind == "subagent_result" and data["error_type"] == "OSError" for kind, data in events)


def test_static_route_review_does_not_import_code(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "api.py").write_text(
        "raise RuntimeError('import would fail')\n\n@app.get(path='/health')\nasync def health():\n    return 'ok'\n",
        encoding="utf-8",
    )
    found, unresolved = adaptive.contract_evidence(tmp_path, [("GET", "/health"), ("POST", "/missing")])
    assert found[0]["path"] == "src/api.py"
    assert "async def health" in found[0]["text"]
    assert unresolved == ["POST /missing"]


def test_denied_model_tool_is_not_executed(tmp_path, monkeypatch):
    def denied_read(*_):
        pytest.fail("Disallowed read call reached implementation")

    monkeypatch.setattr(adaptive, "read", denied_read)
    events = []
    result = execute(RunRequest(task="records", engine="adaptive", scenario="repair_demo",
                                allowed_tools=("search_repo", "apply_patch"), tool_call_limit=1),
                     tmp_path, lambda kind, data: events.append((kind, data)))
    assert not result["completed"]
    assert [data["reason"] for kind, data in events if kind == "tool_denied"] == ["permission_denied"]
    assert [data["tool_attempts"] for kind, data in events if kind == "repair_finished"] == [1]


def test_interrupted_tool_reservation_cannot_be_dispatched_again(tmp_path, monkeypatch):
    request = RunRequest(task="records", engine="adaptive", scenario="repair_demo", repair_limit=1)

    def stop_after_reserving(kind, _payload):
        if kind == "tool_started":
            raise SystemExit("stopped after reservation")

    with pytest.raises(SystemExit, match="reservation"):
        execute(request, tmp_path, stop_after_reserving)

    def unsafe_replay(*_):
        pytest.fail("An unresolved reservation was dispatched again")

    monkeypatch.setattr(adaptive, "read", unsafe_replay)
    events = []
    result = execute(request, tmp_path, lambda kind, data: events.append((kind, data)))
    assert not result["completed"]
    assert [data["reason"] for kind, data in events if kind == "tool_denied"] == ["already_reserved"]
    assert [data["tool_attempts"] for kind, data in events if kind == "repair_finished"] == [1]
