from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from harness.persistence import RunStore
from harness.runtime import execute
from harness.sandbox import DockerExecutor


def work_once(store: RunStore, docker: bool = False) -> bool:
    claimed = store.claim()
    if claimed is None:
        return False
    run_id, request = claimed
    try:
        result = execute(request, store.root / run_id, lambda kind, data: store.emit(run_id, kind, data),
                         sandbox=DockerExecutor() if docker else None)
    except Exception as exc:
        # Provider exceptions can include request details. Keep worker errors bounded and public-safe.
        message = str(exc) if type(exc) in (ValueError, RuntimeError) else "See worker logs for details."
        result = {"completed": False, "error": f"{type(exc).__name__}: {message[:400]}"}
    store.finish(run_id, result)
    return True


def main():
    parser = argparse.ArgumentParser(description="Run the Agent Harness worker.")
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("HARNESS_ROOT", "runtime/harness")))
    parser.add_argument("--once", action="store_true", help="Claim at most one run.")
    parser.add_argument("--docker", action="store_true", help="Use Docker for offline fixtures as well.")
    args = parser.parse_args()
    store = RunStore(args.root)
    while True:
        worked = work_once(store, args.docker)
        if args.once:
            return
        if not worked:
            time.sleep(0.3)


if __name__ == "__main__":
    main()
