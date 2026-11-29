"""Transport observations over loopback without importing the application into the observer."""
from __future__ import annotations

import json
import sys
from pathlib import Path


_PREFIX = "HARNESS_OBSERVATIONS="
MAX_REQUESTS = 16
_WIRE = r"""
import http.client
import json
import re
import socket
import sys
import time
from urllib.parse import urlencode

def wait_for_application(port, running):
    end = time.monotonic() + 10
    while running() and time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False

def observations(port, requests):
    results = {}

    def resolve(match):
        root, *parts = match.group(1).split(".")
        value = results[root]
        for key in parts:
            value = value[int(key)] if isinstance(value, list) else value[key]
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value):
            raise ValueError("Invalid response identifier")
        return value

    for request in requests:
        name = request["name"]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        try:
            path = re.sub(r"\{([A-Za-z0-9_.-]+)\}", resolve, request["path"])
            if not path.startswith("/") or len(path) > 512 or any(ord(ch) < 32 for ch in path):
                raise ValueError("Invalid request path")
            if request.get("params"):
                path += ("&" if "?" in path else "?") + urlencode(request["params"], doseq=True)
            body = json.dumps(request["body"]).encode() if request.get("body") is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            connection.request(request["method"], path, body=body, headers=headers)
            response = connection.getresponse()
            content = response.read(3001)
            if len(content) > 3000:
                raise ValueError("Response exceeded observation size limit")
            try:
                body = json.loads(content)
                json.dumps(body, allow_nan=False)
            except (UnicodeError, ValueError):
                body = content.decode("utf-8", errors="replace")
            results[name] = {"status": response.status, "body": body}
        except Exception as error:
            results[name] = {"error": type(error).__name__}
        finally:
            connection.close()
    print("HARNESS_OBSERVATIONS=" + json.dumps(results, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
"""

DOCKER_RELAY = _WIRE + r"""
port = int(sys.argv[1])
if not wait_for_application(port, lambda: True):
    sys.exit("Application did not become ready")
observations(port, json.loads(sys.argv[2]))
"""

HTTP_OBSERVATION_PROGRAM = _WIRE + r"""
import os
import subprocess

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
command = [sys.executable, "-I", "-m", "uvicorn", "src.api:app", "--app-dir", os.getcwd(),
           "--host", "127.0.0.1", "--port", str(port), "--no-access-log", "--log-level", "warning"]
with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL) as application:
    try:
        if not wait_for_application(port, lambda: application.poll() is None):
            sys.exit("Application did not become ready")
        observations(port, json.loads(sys.argv[1]))
    finally:
        if application.poll() is None:
            application.terminate()
            try:
                application.wait(timeout=1)
            except subprocess.TimeoutExpired:
                application.kill()
                application.wait()
"""


def observe(runner, workspace: Path, requests: list[dict], timeout: float) -> tuple[dict, int]:
    names = {request["name"] for request in requests}
    if not 0 < len(names) == len(requests) <= MAX_REQUESTS:
        raise ValueError("Observation requests require unique names and a bounded count")
    managed = getattr(runner, "observe", None)
    completed = (managed(workspace, requests, timeout) if managed else runner(
        [sys.executable, "-I", "-c", HTTP_OBSERVATION_PROGRAM, json.dumps(requests)],
        workspace, timeout,
    ))
    if completed.returncode:
        return {}, completed.returncode
    lines = [line[len(_PREFIX):] for line in (completed.stdout or "").splitlines() if line.startswith(_PREFIX)]
    if len(lines) != 1:
        return {}, 2
    try:
        result = json.loads(lines[0])
    except (ValueError, RecursionError):
        return {}, 2
    if not isinstance(result, dict) or set(result) != names:
        return {}, 2
    for observation in result.values():
        if not isinstance(observation, dict):
            return {}, 2
        if set(observation) == {"error"} and isinstance(observation["error"], str) and len(observation["error"]) <= 100:
            continue
        if (set(observation) != {"status", "body"} or type(observation["status"]) is not int
                or not 100 <= observation["status"] <= 599):
            return {}, 2
    return result, 0
