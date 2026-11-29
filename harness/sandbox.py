from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from time import monotonic


class RunCancelled(RuntimeError):
    pass


def _stop(process):
    if os.name != "nt":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        try:
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()


def _capture(argv: list[str], cwd: Path, timeout: int, env=None, cleanup=None, cancelled=None):
    """Drain the pipe continuously while keeping a bounded tail in memory."""
    with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, start_new_session=os.name != "nt") as process:
        output = bytearray()

        def drain():
            while chunk := process.stdout.read1(8192):
                output.extend(chunk)
                if len(output) > 65536:
                    del output[:-65536]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        deadline = monotonic() + timeout
        interrupted = False
        code = process.poll()
        while code is None and monotonic() < deadline:
            if cancelled is not None and cancelled():
                interrupted = True
                break
            try:
                code = process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                continue
        if code is None:
            if cleanup:
                cleanup()
            _stop(process)
            process.wait()
            code = 124
        reader.join(timeout=1)
        if reader.is_alive() and os.name != "nt":
            _stop(process)
            reader.join(timeout=1)
        if interrupted:
            raise RunCancelled("Run was cancelled.")
    message = output.decode("utf-8", errors="replace")
    if code == 124:
        message += f"\nExecution timed out after {timeout}s.\n"
    return subprocess.CompletedProcess(argv, code, message, "")


class FixtureExecutor:
    """Local execution for repository-owned deterministic fixtures."""

    def __init__(self, cancelled=None):
        self.cancelled = cancelled

    def __call__(self, command: list[str], cwd: Path, timeout: int):
        names = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG")
        env = {key: os.environ[key] for key in names if key in os.environ}
        env.update(PYTHONUTF8="1", PYTHONPATH=str(cwd), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        return _capture(command, cwd, timeout, env, cancelled=self.cancelled)


class DockerExecutor:
    def __init__(self, image: str = "agent-harness-runner:local", executable: str = "docker", cancelled=None):
        self.image = image
        self.executable = executable
        self.cancelled = cancelled
        self._image_id: str | None = None

    def probe(self) -> str:
        if self._image_id is not None:
            return self._image_id
        if not shutil.which(self.executable):
            raise RuntimeError("Docker CLI unavailable.")
        try:
            outcome = subprocess.run([self.executable, "image", "inspect", "--format", "{{.Id}}", self.image],
                                     capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Docker inspection timed out.") from exc
        identity = outcome.stdout.strip()
        if outcome.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
            raise RuntimeError("Docker daemon or local runner image unavailable.")
        self._image_id = identity
        return identity

    def command(self, args: list[str], cwd: Path, name: str) -> list[str]:
        if not args or args[0] != sys.executable:
            raise ValueError("Expected a platform-owned Python execution profile")
        if "," in str(cwd):
            raise ValueError("Docker workspace path cannot contain a comma")
        uid = os.getuid() if hasattr(os, "getuid") else 65532
        gid = os.getgid() if hasattr(os, "getgid") else 65532
        if uid == 0:
            uid = gid = 65532
        return [
            self.executable, "run", "--rm", "--init", "--name", name, "--pull", "never",
            "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--ipc", "none", "--label", "org.agent-harness.execution=validation", "--stop-timeout", "2",
            "--user", f"{uid}:{gid}", "--pids-limit", "64", "--cpus", "1", "--memory", "512m",
            "--memory-swap", "512m", "--ulimit", "fsize=16777216:16777216",
            "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=64m",
            "--mount", f"type=bind,source={cwd.resolve()},target=/workspace",
            "--workdir", "/workspace", "--env", "PYTHONUTF8=1", "--env", "PYTHONPATH=/workspace",
            "--env", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", self._image_id or self.image, "python", *args[1:],
        ]

    def __call__(self, args: list[str], cwd: Path, timeout: int):
        if not shutil.which(self.executable):
            raise RuntimeError("Docker is required for model-generated code. Build the runner image first.")
        self.probe()
        name = f"harness-{uuid.uuid4().hex}"

        def cleanup():
            try:
                subprocess.run([self.executable, "rm", "-f", name], capture_output=True, timeout=8)
            except (subprocess.TimeoutExpired, OSError):
                pass

        if hasattr(os, "getuid") and os.getuid() == 0:
            # Validators and acceptance pass disposable copies, whose ownership may be changed.
            for path in (cwd, *cwd.rglob("*")):
                if not path.is_symlink():
                    os.chown(path, 65532, 65532)
        process = _capture(self.command(args, cwd, name), cwd, timeout, cleanup=cleanup, cancelled=self.cancelled)
        if process.returncode == 125:
            raise RuntimeError(f"Docker could not start the runner: {process.stdout[-1000:]}")
        return process
