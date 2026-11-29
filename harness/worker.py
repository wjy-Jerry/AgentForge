from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from harness.persistence import RunStore
from harness.runtime import execute
from harness.sandbox import DockerExecutor


def work_once(store: RunStore, docker: bool = False) -> bool:
    for run_id in store.pending():
        with store.workspace_claim(run_id) as claim:
            if claim is None:
                continue
            request, active_seconds, approval = claim
            preparation_started = time.perf_counter()

            def cancelled():
                return store.cancel_requested(run_id)

            try:
                if cancelled():
                    result = {"completed": False}
                else:
                    sandbox = DockerExecutor(cancelled=cancelled) if docker else None
                    model_history = store.model_calls(run_id)
                    remaining = request.wall_time_seconds - active_seconds - (time.perf_counter() - preparation_started)
                    result = execute(
                        request, store.root / run_id, lambda kind, data: store.emit(run_id, kind, data),
                        sandbox=sandbox, remaining_seconds=remaining,
                        cancelled=cancelled, model_history=model_history, approval=approval,
                    )
            except Exception as exc:
                message = str(exc) if type(exc) in (ValueError, RuntimeError, TimeoutError) else "Execution failed."
                result = {"completed": False, "error": f"{type(exc).__name__}: {message[:400]}"}
            store.finish(run_id, result)
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Run the Agent Harness worker.")
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("HARNESS_ROOT", "runtime/harness")))
    parser.add_argument("--once", action="store_true", help="Claim at most one run.")
    parser.add_argument("--docker", action="store_true", help="Use Docker for offline fixtures as well.")
    args = parser.parse_args()
    store = RunStore(args.root)
    from harness.repository_cli import work_repository_once
    from harness.repository_profiles import RepositoryRunStore, load_profiles

    profiles = load_profiles()
    repository = RepositoryRunStore(args.root / "repository") if profiles else None
    while True:
        worked = work_once(store, args.docker)
        if repository is not None and (not worked or not args.once):
            worked = work_repository_once(repository, profiles) or worked
        if args.once:
            return
        if not worked:
            time.sleep(0.3)


if __name__ == "__main__":
    main()
