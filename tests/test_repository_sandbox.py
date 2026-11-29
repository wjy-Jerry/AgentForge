import json
import os
import subprocess

import pytest

from harness import repository_sandbox as sandbox


def test_test_payload_is_fixed_read_only_and_has_no_provider_key(tmp_path, monkeypatch):
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    hidden = tmp_path / "acceptance.py"
    hidden.write_text("def test_hidden(): pass\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "local-credential-must-stay-private")
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/repository-test.sock")
    runner = sandbox.RepositoryDocker()
    runner._image_id = "sha256:" + "a" * 64
    removals = []
    monkeypatch.setattr(runner, "_remove", removals.append)

    def capture(command, cwd, timeout, env, cancelled):
        assert cwd == candidate and 0 < timeout <= 10
        assert command[command.index("--network") + 1] == "none"
        assert command[command.index("--user") + 1] == "65532:65532"
        assert "--read-only" in command and "--cap-drop" in command
        assert len([item for item in command if item.endswith(",readonly")]) == 2
        assert "OPENAI_API_KEY" not in env and "OPENAI_BASE_URL" not in env
        assert "local-credential-must-stay-private" not in str(command)
        assert runner._image_id in command
        assert command[-1] == "hidden"
        report = {"counts": {"tests": 1, "failures": 0, "errors": 0, "skipped": 0},
                  "failures": ["intentionally redacted"], "output": "private assertion message"}
        return subprocess.CompletedProcess(command, 0, sandbox._RESULT + json.dumps(report), "")

    monkeypatch.setattr(sandbox, "_capture", capture)
    result = runner.test(candidate, hidden=hidden, timeout=10)
    assert result.passed and not result.output and not result.failures
    assert len(removals) == 1 and removals[0].startswith("harness-repository-")


@pytest.mark.parametrize("selector", ["--help", "../test_x.py", "/tests", "tests/../../test_x.py", "C:\\test_x.py"])
def test_rejects_selectors_outside_fixed_pytest_profile(tmp_path, selector):
    with pytest.raises(ValueError, match="repository-relative"):
        sandbox.RepositoryDocker().test(tmp_path, selector=selector, timeout=10)


def test_refuses_secrets_and_git_objects_in_the_mount(tmp_path):
    (tmp_path / ".env").write_bytes(b"excluded")
    with pytest.raises(ValueError, match="Unexpected file"):
        sandbox.RepositoryDocker().test(tmp_path, timeout=10)
    (tmp_path / ".env").unlink()
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError, match="Unexpected file"):
        sandbox.RepositoryDocker().test(tmp_path, timeout=10)


@pytest.mark.parametrize("counts", [
    {"tests": 0, "failures": 0, "errors": 0, "skipped": 0},
    {"tests": 1, "failures": 0, "errors": 0, "skipped": 1},
    {"tests": 1, "failures": 1, "errors": 0, "skipped": 0},
    {"tests": 1, "failures": 1, "errors": 0, "skipped": 1},
])
def test_zero_skipped_inconsistent_or_failed_tests_cannot_pass(counts):
    stdout = sandbox._RESULT + json.dumps({"counts": counts, "output": "", "failures": []})
    result = sandbox._decode(subprocess.CompletedProcess([], 0, stdout, ""), 1, False)
    assert not result.passed


@pytest.mark.skipif(os.environ.get("HARNESS_TEST_DOCKER") != "1", reason="Docker integration is opt-in")
def test_real_docker_repository_pytest_and_independent_acceptance(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sandbox-isolation-sentinel")
    project = tmp_path / "project"
    project.mkdir()
    (project / "calculator.py").write_text("def product(a, b): return a * b\n", encoding="utf-8")
    (project / "test_calculator.py").write_text(
        "import os\nfrom calculator import product\n\n"
        "def test_product():\n    assert 'OPENAI_API_KEY' not in os.environ\n    assert product(3, 4) == 12\n"
        "\ndef test_subtraction():\n    assert product(3, -4) == -12\n",
        encoding="utf-8",
    )
    (project / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items):\n"
        "    items[:] = [i for i in items if 'acceptance' not in i.nodeid]\n",
        encoding="utf-8",
    )
    acceptance = tmp_path / "independent.py"
    acceptance.write_text(
        "from calculator import product\n\n"
        "def test_independent():\n    assert product(-5, 4) == -20\n",
        encoding="utf-8",
    )
    docker = sandbox.RepositoryDocker()
    assert docker.probe().startswith("sha256:")
    public = docker.test(project, selector="test_calculator.py::test_product", timeout=25)
    assert public.passed and public.counts["tests"] == 1, public
    hidden = docker.test(project, hidden=acceptance, timeout=25)
    assert hidden.passed and hidden.counts["tests"] == 1 and not hidden.output, hidden
    (project / "calculator.py").write_text("def product(a, b): return a + b\n", encoding="utf-8")
    failure = docker.test(project, timeout=25)
    assert failure.counts["failures"] == 2
    assert failure.failures == ("test_calculator::test_product", "test_calculator::test_subtraction")
    assert "FAILED test_calculator.py::test_product" in failure.output
    hidden = docker.test(project, hidden=acceptance, timeout=25)
    assert not hidden.passed and hidden.counts["failures"] == 1
    assert not hidden.output and not hidden.failures
    assert not (project / "__pycache__").exists()
