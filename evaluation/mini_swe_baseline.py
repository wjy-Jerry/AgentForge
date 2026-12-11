"""Run upstream mini-SWE-agent on one public Git snapshot and a metered model relay."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

from evaluation.swe_lite_manifest import COMMIT, SECURITY_TERMS, prediction_rows
from harness.repository_patch import PatchValidationError, assert_editable


def candidate_prediction(task, patch, source, write_root):
    row, = prediction_rows([task], {task["instance_id"]: patch}, "mini-swe-agent")
    stats = subprocess.run(
        ["git", "-C", str(source), "apply", "--numstat", "-z", "-"], input=patch,
        check=True, capture_output=True, timeout=10,
    ).stdout
    entries = stats.rstrip(b"\0").split(b"\0")
    for entry in entries:
        columns = entry.split(b"\t", 2)
        if len(columns) != 3 or not all(column.isdigit() for column in columns[:2]) or not columns[2]:
            raise ValueError("Expected a textual Python source diff without rename or copy records")
        assert_editable(columns[2].decode("utf-8"), (write_root,))
    with tempfile.TemporaryDirectory() as checkout:
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "-C", str(source), "archive", task["base_commit"]],
                           check=True, stdout=archive, timeout=20)
            archive.seek(0)
            subprocess.run(["tar", "-xf", "-", "-C", checkout], stdin=archive, check=True, timeout=20)
        subprocess.run(["git", "apply", "--check", "-"], cwd=checkout, input=patch,
                       check=True, capture_output=True, timeout=10)
    return row


def run(task, source, image, output, *, relay, calls, tools, seconds, selector, write_root):
    import yaml
    from minisweagent.agents.default import DefaultAgent
    from minisweagent.config import builtin_config_dir
    from minisweagent.environments.docker import DockerEnvironment
    from minisweagent.models.litellm_model import LitellmModel

    endpoint = urlsplit(relay)
    if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1"
            or endpoint.username or endpoint.password or not endpoint.port or endpoint.path != "/v1"
            or endpoint.query or endpoint.fragment):
        raise ValueError("Use the experiment's loopback metering relay")
    if not COMMIT.fullmatch(task["base_commit"]) or SECURITY_TERMS.search(task["problem_statement"]):
        raise ValueError("Expected a pinned, eligible software-maintenance task")
    if min(calls, tools, seconds) < 1:
        raise ValueError("Set positive model, tool, and wall-time limits")
    output.mkdir(parents=True, exist_ok=False)
    options = yaml.safe_load((builtin_config_dir / "benchmarks" / "swebench.yaml").read_text(encoding="utf-8"))
    events = []
    deadline = time.monotonic() + seconds

    class MeteredEnvironment(DockerEnvironment):
        def execute(self, action, cwd="", *, timeout=None):
            remaining = deadline - time.monotonic()
            if len(events) >= tools or remaining <= 0:
                raise TimeoutError("Tool or wall-time limit reached")
            start = time.monotonic()
            event = {"action": action, "outcome": "interrupted"}
            events.append(event)
            try:
                result = super().execute(action, cwd=cwd, timeout=min(40, remaining))
                event.update(outcome="returned", result=result)
                return result
            finally:
                event["duration_ms"] = round((time.monotonic() - start) * 1000)
                (output / "tool-events.json").write_text(json.dumps(events, indent=2), encoding="utf-8")

    env = MeteredEnvironment(
        image=image, cwd="/tmp", pull_timeout=25, container_timeout=f"{seconds + 35}s",
        interpreter=["bash", "-c"], env={"PYTHONPATH": "/testbed:/testbed/src", "PAGER": "cat"},
        run_args=["--rm", "--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
                  "--security-opt=no-new-privileges:true", "--user=65532:65532", "--pids-limit=64",
                  "--memory=512m", "--memory-swap=512m", "--cpus=1", "--init",
                  "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=128m",
                  "--tmpfs=/testbed:rw,nosuid,nodev,noexec,size=128m,uid=65532,gid=65532",
                  "--env=HOME=/tmp", "--entrypoint="],
    )
    try:
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "-C", str(source), "archive", task["base_commit"]],
                           check=True, stdout=archive, timeout=20)
            archive.seek(0)
            subprocess.run(["docker", "exec", "-i", env.container_id, "tar", "-xf", "-", "-C", "/testbed"],
                           stdin=archive, check=True, timeout=20)
        setup = ["docker", "exec", "-w", "/testbed", env.container_id, "bash", "-c",
                 "git init -q && git add . && git -c user.email=baseline@local "
                 "-c user.name=baseline commit -qm baseline"]
        subprocess.run(setup, check=True, timeout=20)
        env.config.cwd = "/testbed"
        model_options = options["model"].copy()
        model_options.update(
            model_name="openai/qwen-local", cost_tracking="ignore_errors",
            model_kwargs={"api_base": relay, "api_key": "local-loopback", "num_retries": 0,
                          "timeout": 55, "parallel_tool_calls": False},
        )
        agent_options = options["agent"].copy()
        agent_options["instance_template"] += (
            "\nThe allowed patch directory is {{write_root}}. "
            "The public regression command is python -m pytest -q {{selector}}.\n"
        )
        agent_options.update(step_limit=calls, cost_limit=0, wall_time_limit_seconds=max(
            1, int(deadline - time.monotonic())), output_path=output / "mini-trajectory.json")
        agent = DefaultAgent(LitellmModel(**model_options), env, **agent_options)
        try:
            info = agent.run(task["problem_statement"], write_root=write_root, selector=selector)
        except Exception as error:
            info = {"exit_status": type(error).__name__, "submission": ""}
        patch = info.get("submission", "").encode()
        status = info.get("exit_status")
        if info.get("exit_status") == "Submitted" and patch:
            (output / "submitted.patch").write_bytes(patch)
            try:
                row = candidate_prediction(task, patch, source, write_root)
            except PatchValidationError as error:
                status = error.reason
            except (ValueError, subprocess.CalledProcessError):
                status = "invalid_candidate_patch"
            else:
                (output / "change.patch").write_bytes(patch)
                (output / "predictions.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        result = {"reason": status, "tool_calls": len(events),
                  "patch_emitted": (output / "change.patch").is_file()}
        (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    finally:
        if env.container_id:
            subprocess.run(["docker", "rm", "-f", env.container_id], check=True, timeout=15,
                           stdout=subprocess.DEVNULL)
            env.container_id = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path, help="Single blinded JSON task")
    parser.add_argument("source", type=Path)
    parser.add_argument("image")
    parser.add_argument("output", type=Path)
    parser.add_argument("--calls", type=int, required=True)
    parser.add_argument("--tools", type=int, required=True)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--selector", required=True)
    parser.add_argument("--write-root", required=True)
    args = parser.parse_args()
    task = json.loads(args.task.read_text(encoding="utf-8"))
    run(task, args.source, args.image, args.output, relay=os.environ["AF_MODEL_RELAY"],
        calls=args.calls, tools=args.tools, seconds=args.seconds, selector=args.selector,
        write_root=args.write_root)


if __name__ == "__main__":
    main()
