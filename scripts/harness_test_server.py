"""Serve the built console with an isolated worker for Playwright."""
import sys
import tempfile
import threading
from pathlib import Path

import uvicorn

from harness.api import create_app
from harness.persistence import RunStore
from harness.worker import work_once


def main():
    with tempfile.TemporaryDirectory(prefix="harness-browser-") as folder:
        root = Path(folder)
        store = RunStore(root)
        stopped = threading.Event()

        def worker():
            while not stopped.is_set():
                if not work_once(store):
                    stopped.wait(0.2)

        background = threading.Thread(target=worker, daemon=True)
        background.start()
        try:
            uvicorn.run(create_app(root), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning",
                        timeout_graceful_shutdown=2)
        finally:
            stopped.set()
            background.join(timeout=2)


if __name__ == "__main__":
    main()
