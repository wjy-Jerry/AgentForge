import os
import subprocess
import sys

import pytest

from harness.acceptance import acceptance_workspace
from harness.probe import observe
from harness.sandbox import DockerExecutor, FixtureExecutor, RunCancelled


_APP = """
import sys
from fastapi import FastAPI

print("Application startup complete", flush=True)
app = FastAPI()

@app.get("/identity")
def identity():
    return {"served_by": "src.api:app" in sys.argv}
"""
_REQUESTS = [{"name": "identity", "method": "GET", "path": "/identity"}]


@pytest.mark.parametrize("winerror, expected_attempts", [(32, 2), (5, 1)])
def test_acceptance_cleanup_retries_only_sharing_violations(monkeypatch, winerror, expected_attempts):
    from tempfile import TemporaryDirectory

    cleanup = TemporaryDirectory.cleanup
    attempts = []

    def temporarily_locked(folder):
        attempts.append(folder.name)
        if len(attempts) == 1:
            error = PermissionError("file held during cleanup")
            error.winerror = winerror
            raise error
        cleanup(folder)

    with monkeypatch.context() as scope:
        scope.setattr(TemporaryDirectory, "cleanup", temporarily_locked)
        if winerror == 32:
            with acceptance_workspace() as workspace:
                workspace.mkdir()
            assert not workspace.parent.exists()
        else:
            with pytest.raises(PermissionError), acceptance_workspace():
                pass
    assert len(attempts) == expected_attempts


def _application(root):
    src = root / "src"
    src.mkdir()
    (src / "api.py").write_text(_APP, encoding="utf-8")


def test_fixture_observer_requests_a_separate_application_process(tmp_path):
    _application(tmp_path)
    result, exit_code = observe(FixtureExecutor(), tmp_path, _REQUESTS, 15)
    assert exit_code == 0
    assert result == {"identity": {"status": 200, "body": {"served_by": True}}}


@pytest.mark.parametrize("wire", [
    'HARNESS_OBSERVATIONS={"identity":{"status":true,"body":null}}',
    'HARNESS_OBSERVATIONS={"identity":{"status":200,"body":null}}\nHARNESS_OBSERVATIONS={}',
])
def test_malformed_observer_envelope_fails_closed(tmp_path, wire):
    def runner(command, _cwd, _timeout):
        assert command[1:3] == ["-I", "-c"]
        return subprocess.CompletedProcess(command, 0, wire, "")

    assert observe(runner, tmp_path, _REQUESTS, 5) == ({}, 2)


def test_cancellation_during_docker_relay_removes_exact_named_container(tmp_path, monkeypatch):
    executor = DockerExecutor()
    executor._image_id = "sha256:" + "f" * 64
    invocations = []
    removed = []

    def capture(command, *_args, **_kwargs):
        invocations.append(command)
        if "exec" in command:
            raise RunCancelled("cancelled during observation")
        return subprocess.CompletedProcess(command, 0, "container-id", "")

    monkeypatch.setattr("harness.sandbox._capture", capture)
    monkeypatch.setattr(executor, "_prepare_copy", lambda _: None)
    monkeypatch.setattr(executor, "_remove", removed.append)
    with pytest.raises(RunCancelled):
        executor.observe(tmp_path, _REQUESTS, 10)
    server, relay = invocations
    name = server[server.index("--name") + 1]
    assert removed == [name]
    assert name in relay and "--detach" in server
    assert server[server.index("--network") + 1] == "none"
    assert relay[relay.index("--user") + 1] == "0:0"


@pytest.mark.skipif(os.environ.get("HARNESS_TEST_DOCKER") != "1", reason="Docker integration is opt-in")
def test_real_docker_observer_separates_application_log_and_http(tmp_path):
    _application(tmp_path)
    result, exit_code = observe(DockerExecutor(), tmp_path, _REQUESTS, 25)
    assert exit_code == 0
    assert result == {"identity": {"status": 200, "body": {"served_by": True}}}
