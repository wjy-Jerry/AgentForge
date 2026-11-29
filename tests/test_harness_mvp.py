import os
import sys

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.adapters.openai_adapter import OpenAIAdapter
from app.config import Settings
from app.orchestrator.engine import Orchestrator
from harness.acceptance import evaluate
from harness.api import create_app
from harness.contracts import RunRequest
from harness.persistence import RunStore
from harness.runtime import execute
from harness.sandbox import DockerExecutor, FixtureExecutor
from harness.worker import work_once


def test_arbitrary_offline_spec_has_no_success(store):
    engine = Orchestrator(store=store, llm=OpenAIAdapter(settings=Settings()))
    batch = engine.create_batch_from_bytes(filename="custom.md", content=b"# A billing system")
    result = engine.run_batch(batch.batch_id)
    assert result.status == "failed"
    assert "Configure an LLM" in result.nodes["design"].error_message
    with pytest.raises(ValidationError):
        RunRequest(task="records", spec="# unrelated billing system")


def test_fixed_and_linear_share_acceptance_and_fixed_checkpoints(tmp_path):
    observations = []
    for name in ("hardening", "fixed"):
        request = RunRequest(task="records", engine=name)
        folder = tmp_path / name
        result = execute(request, folder, lambda kind, event: observations.append((kind, event)))
        assert result["completed"], result
        assert result["acceptance"] == {"passed": 3, "expected": 3, "failures": [], "exit_code": 0}
        assert (folder / "application.zip").is_file()
    assert (tmp_path / "fixed" / "checkpoint.sqlite").is_file()
    assert [data["node"] for kind, data in observations if kind == "node_finished"] == ["design", "code", "test"]
    replay = execute(RunRequest(task="records"), tmp_path / "fixed", lambda *_: None)
    assert replay["batch_id"] == result["batch_id"]


def test_incorrect_artifact_fails_independent_acceptance(tmp_path):
    completed = execute(RunRequest(task="records"), tmp_path, lambda *_: None)
    folder = tmp_path / "output" / completed["batch_id"]
    check = evaluate("vehicles", folder, FixtureExecutor())
    assert not check.accepted
    assert {failure["check"] for failure in check.failures} == {"two_reservations", "payment_and_cancellation"}


def test_run_queue_and_api_replay(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        body = {"task": "records"}
        response = client.post("/api/v1/runs", json=body, headers={"Idempotency-Key": "same"})
        assert response.status_code == 202
        run_id = response.json()["id"]
        assert client.post("/api/v1/runs", json=body, headers={"Idempotency-Key": "same"}).json()["id"] == run_id
        assert client.post("/api/v1/runs", json={"task": "vehicles"}, headers={"Idempotency-Key": "same"}).status_code == 409
        store = RunStore(tmp_path)
        assert work_once(store)
        assert not work_once(store)
        result = client.get(f"/api/v1/runs/{run_id}").json()
        assert result["status"] == "succeeded", result
        stream = client.get(f"/api/v1/runs/{run_id}/events", headers={"Last-Event-ID": "1"}).text
        assert "node_finished" in stream and '"kind": "queued"' not in stream
        trace = client.get(f"/api/v1/runs/{run_id}/trace").json()
        started = {e["data"]["span_id"] for e in trace if e["kind"] == "execution_started"}
        ended = {e["data"]["span_id"] for e in trace if e["kind"] == "execution_finished"}
        assert started == ended and len(started) == 5
        assert client.get(f"/api/v1/runs/{run_id}/artifact").content[:2] == b"PK"


def test_docker_profile_defaults(tmp_path):
    args = DockerExecutor().command([sys.executable, "-m", "pytest"], tmp_path, "unit")
    for option in ("--read-only", "--cap-drop", "--pids-limit", "--memory", "--tmpfs"):
        assert option in args
    assert args[args.index("--network") + 1] == "none"
    assert args[-3:] == ["python", "-m", "pytest"]
    assert "OPENAI_API_KEY" not in " ".join(args)


@pytest.mark.skipif(os.environ.get("HARNESS_TEST_DOCKER") != "1", reason="Docker integration is opt-in")
def test_real_docker_runs_fixture(tmp_path):
    result = execute(RunRequest(task="records"), tmp_path, lambda *_: None, sandbox=DockerExecutor())
    assert result["completed"], result
    assert result["acceptance"]["passed"] == 3


@pytest.mark.skipif(os.environ.get("HARNESS_TEST_DOCKER") != "1", reason="Docker integration is opt-in")
def test_real_docker_isolation_profile(tmp_path):
    command = """
import os
import socket
from pathlib import Path
assert os.geteuid() != 0
assert {name for _, name in socket.if_nameindex()} == {'lo'}
assert 'OPENAI_API_KEY' not in os.environ
assert not Path('/var/run/docker.sock').exists()
fields = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
assert fields['NoNewPrivs'].strip() == '1'
assert int(fields['CapEff'].strip(), 16) == 0
assert os.statvfs('/').f_flag & os.ST_RDONLY
Path('/workspace/probe.txt').write_text('workspace-writable')
"""
    sandbox = DockerExecutor()
    assert sandbox.probe().startswith("sha256:")
    result = sandbox([sys.executable, "-c", command], tmp_path, 12)
    assert result.returncode == 0, result.stdout
    assert (tmp_path / "probe.txt").read_text() == "workspace-writable"
