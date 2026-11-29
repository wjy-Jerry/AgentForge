import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from evaluation.runner import A0, A1
from harness.contracts import RunRequest
from harness.knowledge import CodeKnowledge
from harness.persistence import RunStore
from harness.runtime import execute
from harness.sandbox import FixtureExecutor, RunCancelled
from harness.worker import work_once


def test_worker_claim_excludes_competitor_and_recovers(tmp_path):
    store = RunStore(tmp_path)
    run_id = store.create(RunRequest(task="records"))
    with store.workspace_claim(run_id) as acquired:
        assert acquired is not None
        with ThreadPoolExecutor() as threads:
            assert not threads.submit(work_once, RunStore(tmp_path)).result()
        assert store.get(run_id)["status"] == "running"
    assert work_once(RunStore(tmp_path))
    assert store.get(run_id)["status"] == "succeeded"
    assert "recovered" in [event["kind"] for event in store.events(run_id, 0)]


def test_queued_cancel_and_running_process_cancellation(tmp_path):
    store = RunStore(tmp_path)
    run_id = store.create(RunRequest(task="records"))
    assert store.cancel(run_id) and not store.cancel(run_id)
    assert not work_once(store)
    assert store.get(run_id)["status"] == "cancelled"
    start = time.monotonic()
    fixture = FixtureExecutor(lambda: time.monotonic() - start > 0.3)
    with pytest.raises(RunCancelled):
        fixture([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path, 30)
    assert time.monotonic() - start < 6


def test_fts_is_commit_scoped_and_project_memory_only_accepts_verified(tmp_path):
    index = CodeKnowledge(tmp_path / "knowledge.sqlite")
    commit, count = index.index(A0)
    assert commit == A0 and count > 0
    assert index.index(A0) == (commit, count)
    results = index.search(A0, "_execute_node_once")
    assert any(hit["path"] == "app/orchestrator/engine.py" and hit["symbol"] == "_execute_node_once" for hit in results)
    assert not index.search(A1, "_execute_node_once")
    with pytest.raises(ValueError, match="verified"):
        index.remember(A0, "records", "bad", {"passed": 1, "expected": 3, "exit_code": 0})
    index.remember(A0, "records", "verified-run", {"passed": 3, "expected": 3, "exit_code": 0})
    assert index.recall(A0, "records")["run_id"] == "verified-run"
    assert index.recall(A1, "records") is None


def test_graph_reuses_repair_receipt_if_interrupted_before_checkpoint(tmp_path):
    request = RunRequest(task="records", engine="adaptive", scenario="repair_demo")

    def interrupt_after_receipt(kind, _data):
        if kind == "repair_finished":
            raise RuntimeError("simulated worker failure before checkpoint")

    with pytest.raises(RuntimeError, match="simulated worker failure"):
        execute(request, tmp_path, interrupt_after_receipt)
    events = []
    recovered = execute(request, tmp_path, lambda kind, _: events.append(kind))
    assert recovered["completed"] and recovered["repair_attempts"] == 1
    assert "tool_finished" not in events
