"""Fixed test execution for bounded Python repository snapshots."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic
from uuid import uuid4

from harness.repository_reproduction import ReproductionOutcome
from harness.sandbox import RunCancelled, _capture
from harness.tracing import record_failure, traced

_RESULT = "HARNESS_REPOSITORY_RESULT="
_MAX_FILES = 1500
_MAX_BYTES = 32 * 1024 * 1024
_COUNTS = ("tests", "failures", "errors", "skipped")
_REPRODUCTION_CODES = {"matched": 0, "mismatch": 1, "import_error": 2, "environment_error": 2, "test_error": 2}
_SELECTOR = re.compile(r"(?:[a-zA-Z0-9_.-]+/)*[a-zA-Z0-9_.-]+(?:[.]py(?:::[a-zA-Z0-9_.-]+){1,2})?")
_PROGRAM = r"""
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

selector, mode = sys.argv[1:3]
hidden = mode == "hidden"
report = Path("/tmp/pytest.xml")
log = Path("/tmp/pytest.log")
shutil.copytree("/snapshot", "/tmp/repository")
os.chdir("/tmp/repository")
source_version = os.environ.get("FORGE_PYTEST_SOURCE_VERSION")
if source_version and not Path("src/_pytest/_version.py").exists():
    from setuptools_scm import get_version

    get_version(root="/tmp/repository", fallback_version=source_version, write_to="src/_pytest/_version.py")
if mode == "reproduction":
    marker = "HARNESS_REPRODUCTION_OUTCOME="
    with log.open("w+b") as stream:
        status = subprocess.run([sys.executable, "-I", "/verification/reproduction.py"],
                                stdout=stream, stderr=subprocess.STDOUT).returncode
        stream.seek(max(0, log.stat().st_size - 6000))
        lines = stream.read(6000).decode("utf-8", "replace").splitlines()
    markers = [line[len(marker):] for line in lines if line.startswith(marker)]
    outcomes = {"matched": 0, "mismatch": 1, "import_error": 2, "environment_error": 2, "test_error": 2}
    outcome = markers[0] if len(markers) == 1 and outcomes.get(markers[0]) == status else "test_error"
    print("HARNESS_REPOSITORY_RESULT=" + json.dumps({"reproduction_outcome": outcome}), flush=True)
    sys.exit(outcomes[outcome])

command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
           "--maxfail=32", "--tb=short", "--junitxml", str(report)]
if hidden:
    command.extend(["-c", "/dev/null", "--noconftest", "--rootdir", "/verification",
                    "/verification/test_acceptance.py"])
elif selector:
    command.extend(["--", selector])
with log.open("wb") as stream:
    exit_code = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT).returncode
counts = {}
failures = []
try:
    if report.stat().st_size > 2_000_000:
        raise ValueError("Pytest report exceeds size limit")
    contents = report.read_bytes()
    if b"<!DOCTYPE" in contents or b"<!ENTITY" in contents:
        raise ValueError("Unsupported report declarations")
    root = ET.fromstring(contents)
    suite = root.find("testsuite") if root.tag == "testsuites" else root
    if suite is None or suite.tag != "testsuite":
        raise ValueError("Missing pytest testsuite")
    counts = {name: int(suite.attrib[name]) for name in ("tests", "failures", "errors", "skipped")}
    if not hidden:
        for case in suite.iterfind("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                failures.append((case.attrib.get("classname", "") + "::" + case.attrib.get("name", ""))[:256])
except (OSError, KeyError, ET.ParseError, ValueError):
    counts = {}
output = ""
if not hidden:
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 6000))
        output = stream.read(6000).decode("utf-8", "replace")
print("HARNESS_REPOSITORY_RESULT=" + json.dumps(
    {"counts": counts, "failures": sorted(set(failures))[:32], "output": output},
    ensure_ascii=True), flush=True)
sys.exit(exit_code if exit_code >= 0 else 1)
"""


@dataclass(frozen=True)
class RepositoryTestResult:
    exit_code: int
    counts: dict[str, int]
    failures: tuple[str, ...] = ()
    output: str = ""
    duration_ms: int = 0
    error: str | None = None
    reproduction_outcome: ReproductionOutcome | None = None

    @property
    def passed(self) -> bool:
        return (self.exit_code == 0 and self.counts.get("tests", 0) > self.counts.get("skipped", 0)
                and self.counts.get("failures") == self.counts.get("errors") == 0)

    def to_dict(self, include_output: bool = True) -> dict:
        result = asdict(self) | {"passed": self.passed}
        if not include_output:
            del result["output"]
        if self.reproduction_outcome is None:
            del result["reproduction_outcome"]
        return result


def _file_type(path: Path) -> int:
    meta = path.lstat()
    if getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Repository test mounts cannot contain reparse points.")
    return stat.S_IFMT(meta.st_mode)


def _mount_path(path: Path, *, directory: bool) -> Path:
    expected = stat.S_IFDIR if directory else stat.S_IFREG
    if _file_type(path) != expected or path.resolve() != Path(os.path.abspath(path)):
        raise ValueError("Repository test mounts require ordinary paths.")
    resolved = path.resolve()
    if any(char in str(resolved) for char in ',\r\n"'):
        raise ValueError("Docker mount path contains unsupported characters.")
    return resolved


def _snapshot(path: Path) -> Path:
    root = _mount_path(path, directory=True)
    pending = [root]
    size = count = 0
    while pending:
        for child in pending.pop().iterdir():
            count += 1
            kind = _file_type(child)
            name = child.name.lower()
            if name in {".git", ".hg", ".svn"} or name.startswith(".env"):
                raise ValueError("Unexpected file in the repository test snapshot.")
            if kind == stat.S_IFDIR:
                pending.append(child)
            elif kind == stat.S_IFREG:
                size += child.stat().st_size
            else:
                raise ValueError("Unexpected file in the repository test snapshot.")
            if count > _MAX_FILES or size > _MAX_BYTES:
                raise ValueError("Repository test snapshot exceeds size limits.")
    return root


class RepositoryDocker:
    """Validate Python projects with pytest in a fresh, offline container."""

    def __init__(self, executable="docker", image="agent-harness-runner:local", cancelled=None, *,
                 private_shm=False, runtime=None):
        if runtime not in {None, "runc", "runsc"}:
            raise ValueError("Repository validation requires an approved container runtime.")
        self.executable = executable
        self.image = image
        self.cancelled = cancelled
        self.private_shm = private_shm
        self.runtime = runtime
        self._image_id: str | None = None

    def _env(self):
        host = os.environ.get("DOCKER_HOST") or (
            "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
        )
        if not host.startswith(("unix:///", "npipe:////./pipe/")):
            raise RuntimeError("Repository validation requires a local Docker daemon.")
        names = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "DOCKER_CONFIG"}
        return {key: value for key, value in os.environ.items() if key.upper() in names} | {"DOCKER_HOST": host}

    def probe(self, timeout: float = 10.0) -> str:
        if self._image_id is None:
            deadline = monotonic() + timeout
            try:
                if self.runtime is not None:
                    runtime_info = subprocess.run(
                        [self.executable, "info", "--format", "{{json .Runtimes}}"],
                        env=self._env(), capture_output=True, text=True, timeout=timeout,
                    )
                    try:
                        registered = json.loads(runtime_info.stdout) if not runtime_info.returncode else None
                    except json.JSONDecodeError:
                        registered = None
                    if not isinstance(registered, dict) or self.runtime not in registered:
                        raise RuntimeError(f"Configured Docker runtime {self.runtime} is unavailable.")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise RuntimeError("Docker inspection timed out.")
                outcome = subprocess.run(
                    [self.executable, "image", "inspect", "--format", "{{.Id}}", self.image],
                    env=self._env(), capture_output=True, text=True, timeout=remaining,
                )
            except FileNotFoundError as exc:
                raise RuntimeError("Docker CLI unavailable.") from exc
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Docker inspection timed out.") from exc
            identity = outcome.stdout.strip()
            if outcome.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
                raise RuntimeError("Docker daemon or local runner image unavailable.")
            self._image_id = identity
        return self._image_id

    def _remove(self, name):
        try:
            result = subprocess.run([self.executable, "rm", "-f", name], env=self._env(),
                                    capture_output=True, text=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("Docker could not verify repository sandbox cleanup.") from exc
        if result.returncode and "No such container" not in result.stderr:
            raise RuntimeError("Docker could not verify repository sandbox cleanup.")

    def _command(self, name, snapshot, selector, hidden, identity, *, reproduction=None):
        mounts = ["--mount", f"type=bind,source={snapshot},target=/snapshot,readonly"]
        if hidden is not None:
            mounts.extend(["--mount", f"type=bind,source={hidden},target=/verification/test_acceptance.py,readonly"])
        if reproduction is not None:
            mounts.extend(["--mount", f"type=bind,source={reproduction},target=/verification/reproduction.py,readonly"])
        mode = "reproduction" if reproduction is not None else "hidden" if hidden is not None else "public"
        private_shm = ["--tmpfs", "/dev/shm:rw,nosuid,nodev,noexec,size=16m,mode=1777"] if self.private_shm else []
        runtime = ["--runtime", self.runtime] if self.runtime is not None else []
        return [
            self.executable, "run", "--rm", "--init", "--name", name, "--pull", "never", *runtime,
            "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--ipc", "none", "--label", "org.agent-harness.execution=repository", "--stop-timeout", "2",
            "--log-driver", "local", "--log-opt", "max-size=1m", "--log-opt", "max-file=1",
            "--log-opt", "compress=false", "--user", "65532:65532", "--pids-limit", "64",
            "--cpus", "1", "--memory", "512m", "--memory-swap", "512m",
            "--ulimit", "fsize=16777216:16777216", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=128m",
            *private_shm, *mounts, "--workdir", "/tmp", "--env", "HOME=/tmp", "--env", "PYTHONUTF8=1",
            "--env", "PYTHONDONTWRITEBYTECODE=1", "--env", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
            "--env", "PYTHONPATH=/tmp/repository:/tmp/repository/src", "--entrypoint", "python",
            identity, "-I", "-c", _PROGRAM, selector or "", mode,
        ]

    @traced('agentforge.docker.pytest')
    def test(self, candidate: Path, *, selector: str | None = None, hidden: Path | None = None,
             reproduction: Path | None = None, timeout: float) -> RepositoryTestResult:
        start = monotonic()
        if timeout <= 0:
            raise TimeoutError("Repository test deadline exceeded.")
        if reproduction is not None and (selector is not None or hidden is not None):
            raise ValueError("A reproduction runs separately from other verification.")
        if selector is not None and (
            hidden is not None or not _SELECTOR.fullmatch(selector) or len(selector) > 240
            or any(part.startswith((".", "-")) for part in selector.split("/"))
        ):
            raise ValueError("Select one repository-relative pytest path or node without options.")
        root = _snapshot(candidate)
        if hidden is not None:
            hidden = _mount_path(hidden, directory=False)
            if hidden.is_relative_to(root) or hidden.suffix != ".py" or hidden.stat().st_size > 256_000:
                raise ValueError("Independent acceptance requires a separate bounded Python test file.")
        if reproduction is not None:
            reproduction = _mount_path(reproduction, directory=False)
            if reproduction.is_relative_to(root) or reproduction.suffix != ".py" or reproduction.stat().st_size > 16_000:
                raise ValueError("Reproduction requires a separate bounded harness-generated Python file.")
        if self.cancelled is not None and self.cancelled():
            raise RunCancelled("Run was cancelled.")
        identity = self.probe(timeout=min(timeout, 10.0))
        remaining = timeout - (monotonic() - start)
        if remaining <= 0:
            raise TimeoutError("Repository test deadline exceeded.")
        name = "harness-repository-" + uuid4().hex
        command = self._command(name, root, selector, hidden, identity, reproduction=reproduction)
        try:
            result = _capture(command, root, remaining, env=self._env(), cancelled=self.cancelled)
        finally:
            self._remove(name)
        elapsed = round((monotonic() - start) * 1000)
        if result.returncode == 124:
            record_failure("execution_timeout")
            return RepositoryTestResult(124, {}, duration_ms=elapsed, error="execution_timeout")
        if result.returncode == 125:
            record_failure("docker_start_failed")
            return RepositoryTestResult(125, {}, duration_ms=elapsed, error="docker_start_failed")
        verdict = _decode(result, elapsed, hidden is not None, reproduction=reproduction is not None)
        if not verdict.passed:
            record_failure(verdict.error or "verification_failed")
        return verdict


def _decode(process: subprocess.CompletedProcess, elapsed: int, hidden: bool, *,
            reproduction: bool = False) -> RepositoryTestResult:
    lines = [line[len(_RESULT):] for line in (process.stdout or "").splitlines() if line.startswith(_RESULT)]
    try:
        if len(lines) != 1:
            raise ValueError("Expected a structured verification report")
        report = json.loads(lines[0])
        if reproduction:
            outcome = report["reproduction_outcome"]
            if not isinstance(outcome, str) or _REPRODUCTION_CODES.get(outcome) != process.returncode:
                raise ValueError("Invalid reproduction report")
            counts = {"tests": 1, "failures": int(outcome == "mismatch"), "errors": 0, "skipped": 0}
            return RepositoryTestResult(process.returncode, counts if outcome in {"matched", "mismatch"} else {},
                                        duration_ms=elapsed, reproduction_outcome=outcome,
                                        error=f"reproduction_{outcome}" if process.returncode == 2 else None)
        counts = report["counts"]
        if not isinstance(counts, dict) or counts.keys() - set(_COUNTS) or any(
            type(val) is not int or not 0 <= val <= 1_000_000 for val in counts.values()
        ) or (counts and (counts.keys() != set(_COUNTS)
                         or sum(counts[key] for key in _COUNTS[1:]) > counts["tests"])):
            raise ValueError("Invalid pytest counts")
        failures = report["failures"]
        output = report["output"]
        if not isinstance(failures, list) or not all(isinstance(item, str) for item in failures):
            raise ValueError("Invalid pytest failures")
        if not isinstance(output, str):
            raise ValueError("Invalid pytest diagnostic")
        return RepositoryTestResult(
            process.returncode, counts, () if hidden else tuple(sorted(set(failures))[:32]), "" if hidden else output[-6000:],
            elapsed, None if counts else "pytest_report_missing",
        )
    except (TypeError, KeyError, ValueError):
        error = "reproduction_report_invalid" if reproduction else "pytest_report_invalid"
        return RepositoryTestResult(process.returncode or 2, {}, duration_ms=elapsed, error=error)
