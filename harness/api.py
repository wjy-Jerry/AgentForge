from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from harness.contracts import RunRequest
from harness.persistence import RunStore


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool


def create_app(root: Path, benchmark: Path | None = None):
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

    @app.get("/api/v1/runs/{run_id}/trace")
    def trace(run_id: str):
        require_run(run_id)
        return store.trace(run_id)

    @app.post("/api/v1/runs/{run_id}/cancel", status_code=202)
    def cancel_run(run_id: str):
        require_run(run_id)
        if not store.cancel(run_id):
            raise HTTPException(409, "Run is already terminal or cancellation is already pending.")
        return {"id": run_id, "status": "accepted"}

    @app.post("/api/v1/runs/{run_id}/resume", status_code=202)
    def resume_run(run_id: str, decision: Approval):
        require_run(run_id)
        if not store.resume(run_id, decision.approved):
            raise HTTPException(409, "Run is not awaiting approval.")
        return {"id": run_id, "status": "accepted"}

    @app.get("/api/v1/benchmark")
    def latest_benchmark():
        if benchmark is None or not (benchmark / "summary.json").is_file():
            return None
        return {key: json.loads((benchmark / f"{key}.json").read_text(encoding="utf-8"))
                for key in ("manifest", "summary")}

    @app.get("/api/v1/runs/{run_id}/events")
    async def events(run_id: str, request: Request, last_event_id: int = Header(0, ge=0)):
        require_run(run_id)

        async def stream():
            cursor = last_event_id
            while not await request.is_disconnected():
                run, rows = await asyncio.to_thread(lambda: (store.get(run_id), store.events(run_id, cursor)))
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

    operator_token = os.environ.get("HARNESS_REPOSITORY_API_TOKEN")
    if operator_token and os.environ.get("HARNESS_REPOSITORY_PROFILES"):
        from harness.repository_api import repository_router
        from harness.repository_profiles import load_profiles

        memory_summary = os.environ.get("HARNESS_REPOSITORY_MEMORY_SUMMARY")
        app.include_router(repository_router(root / "repository", load_profiles(), operator_token,
                                             memory_db=root / "experience.sqlite3",
                                             memory_summary=Path(memory_summary) if memory_summary else None))

    frontend = Path(__file__).resolve().parents[1] / "web" / "dist"
    if (frontend / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="console")
    return app


app = create_app(
    Path(os.environ.get("HARNESS_ROOT", "runtime/harness")),
    Path(os.environ["HARNESS_BENCHMARK"]) if os.environ.get("HARNESS_BENCHMARK") else None,
)
