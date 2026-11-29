from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from harness.contracts import RunRequest
from harness.persistence import RunStore


def create_app(root: Path):
    app = FastAPI(title="Agent Harness")
    store = RunStore(root)

    def require_run(run_id: str):
        run = store.get(run_id)
        if run is None:
            raise HTTPException(404, "Run not found.")
        return run

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/v1/runs", status_code=202)
    def create_run(payload: RunRequest, idempotency_key: str | None = Header(None, max_length=120)):
        try:
            run_id = store.create(payload, idempotency_key)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"id": run_id}

    @app.get("/api/v1/runs")
    def list_runs():
        return store.list()

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str):
        return require_run(run_id)

    @app.get("/api/v1/runs/{run_id}/events")
    async def events(run_id: str, request: Request, last_event_id: int = Header(0, ge=0)):
        require_run(run_id)

        async def stream():
            cursor = last_event_id
            while not await request.is_disconnected():
                run = store.get(run_id)
                rows = store.events(run_id, cursor)
                for item in rows:
                    cursor = item["seq"]
                    yield f"id: {cursor}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
                if not rows and run["status"] in {"succeeded", "failed", "cancelled"}:
                    return
                if not rows:
                    yield ": heartbeat\n\n"
                    await asyncio.sleep(0.5)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/v1/runs/{run_id}/artifact")
    def artifact(run_id: str):
        result = require_run(run_id)["result"] or {}
        package = store.root / run_id / "application.zip"
        if result.get("artifact") != package.name or not package.is_file() or package.is_symlink():
            raise HTTPException(404, "Application package not available.")
        return FileResponse(package, filename="application.zip")

    frontend = Path(__file__).resolve().parents[1] / "web" / "dist"
    if (frontend / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="console")
    return app


app = create_app(Path(os.environ.get("HARNESS_ROOT", "runtime/harness")))
