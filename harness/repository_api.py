"""Authenticated operator API for configured repository tasks."""
from __future__ import annotations

import json
from functools import lru_cache
from hmac import compare_digest
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path as PathParam, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from harness.repository_profiles import RepositoryRunRequest, RepositoryRunStore

_MAX_PATCH = 1_048_576
_MAX_MEMORY_SUMMARY = 262_144
_PATCH_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_MEMORY_ARMS = {"memory_off", "memory_fts5", "memory_langgraph"}
_MEMORY_FIELDS = {
    "id", "kind", "topic", "content", "commit", "source_run", "source_task", "evidence", "verification",
    "outcome", "applicability", "strategy", "version", "active", "created_at", "updated_at",
}


class RepositorySubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    profile: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    issue: str | None = Field(default=None, min_length=1, max_length=5000)
    engine: Literal["auto", "hardening", "fixed", "adaptive", "parallel"] = "auto"
    routing_policy: Literal["rules", "assisted"] = "rules"
    memory_enabled: bool = Field(default=False, strict=True)
    memory_policy: Literal["on", "auto"] | None = None


class RepositoryApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool


def _memory_results(path: Path | None):
    if path is None:
        return []
    try:
        with path.open("rb") as stream:
            content = stream.read(_MAX_MEMORY_SUMMARY + 1)
        if len(content) > _MAX_MEMORY_SUMMARY:
            raise ValueError("Summary exceeds limit.")
        summary = json.loads(content)
        if summary["schema"] != "agent-harness-experiment-summary-v1":
            raise ValueError("Unknown summary schema.")
        result = []
        for row in summary["groups"]:
            if (row["study"] != "memory" or row["arm"] not in _MEMORY_ARMS
                    or row["mode"] not in {"model", "fixture", "scripted"}):
                continue
            counts = row["first_attempts"]
            success = counts["task_success"]
            result.append({
                "arm": row["arm"], "mode": row["mode"], "split": row["split"],
                "passed": success["passed"], "attempts": success["total"],
                "model_calls": _complete_sum(counts["model_calls"]),
                "input_tokens": _complete_sum(counts["input_tokens"]),
                "output_tokens": _complete_sum(counts["output_tokens"]),
                "wall_median_ms": counts["wall_ms"]["median_observed"],
            })
        return result
    except (OSError, TypeError, KeyError, ValueError) as error:
        raise HTTPException(503, "Memory comparison summary unavailable.") from error


def _complete_sum(distribution: dict) -> int | float | None:
    if distribution["missing"] or not distribution["observed"]:
        return None
    return distribution["sum_observed"]


def repository_router(root: Path, profiles, token: str, *,
                      memory_db: Path | None = None, memory_summary: Path | None = None) -> APIRouter:
    if not token.strip():
        raise ValueError("The repository operator token is empty.")
    store = RepositoryRunStore(root)
    token_bytes = token.encode("utf-8")

    def authorize(response: Response, authorization: Annotated[str | None, Header()] = None):
        if (authorization is None or not authorization.startswith("Bearer ")
                or not compare_digest(authorization[7:].encode("utf-8"), token_bytes)):
            raise HTTPException(401, "Repository operator authentication required.",
                                headers={"WWW-Authenticate": "Bearer"})
        response.headers["Cache-Control"] = "no-store"

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])

    def require_run(run_id: str):
        # Stored IDs are server-generated hex strings, also used as workspace names.
        if len(run_id) != 32 or any(char not in "0123456789abcdef" for char in run_id):
            raise HTTPException(404, "Repository run not found.")
        run = store.get(run_id)
        if run is None:
            raise HTTPException(404, "Repository run not found.")
        return run

    def require_memory_profile(profile_id: str):
        profile = profiles.get(profile_id)
        if profile is None or memory_db is None or not profile.memory_namespace:
            raise HTTPException(404, "Repository memory profile not found.")
        return profile

    @lru_cache(maxsize=1)
    def memory_store():
        from harness.experience import ExperienceStore

        return ExperienceStore(memory_db)

    def patch_file(run_id: str, name: str) -> Path:
        workspace = store.root / run_id
        patch = workspace / name
        if (workspace.is_symlink() or patch.is_symlink() or not patch.is_file()
                or patch.resolve() != patch or patch.stat().st_size > _MAX_PATCH):
            raise HTTPException(404, "Repository patch unavailable.")
        return patch

    @router.get("/repository-profiles")
    def list_profiles():
        return [{"id": key, "commit": profile.commit, "issue": profile.issue,
                 "require_approval": profile.require_approval}
                | ({"memory_available": True} if profile.memory_namespace and memory_db is not None else {})
                for key, profile in sorted(profiles.items())]

    @router.post("/repository-runs", status_code=202)
    def create_run(submission: RepositorySubmission,
                   idempotency_key: Annotated[str | None, Header(max_length=120)] = None):
        profile = profiles.get(submission.profile)
        if profile is None:
            raise HTTPException(404, "Repository profile not found.")
        try:
            request = RepositoryRunRequest(task=submission.profile, issue=submission.issue,
                                           engine=submission.engine, routing_policy=submission.routing_policy,
                                           require_approval=profile.require_approval, profile_revision=profile.revision(),
                                           memory_enabled=submission.memory_enabled,
                                           memory_policy=submission.memory_policy)
        except ValueError as exc:
            raise HTTPException(422, "Invalid repository task or routing settings.") from exc
        if request.uses_memory and (memory_db is None or not profile.memory_namespace):
            raise HTTPException(422, "Repository memory is unavailable for this profile.")
        try:
            return {"id": store.create(request, idempotency_key)}
        except ValueError as exc:
            raise HTTPException(409, "Idempotency key already belongs to another request.") from exc

    @router.get("/repository-profiles/{profile_id}/memory")
    def list_memory(profile_id: str, kind: Literal["semantic", "episodic", "procedural"] | None = None,
                    include_inactive: bool = False):
        profile = require_memory_profile(profile_id)
        records = memory_store().list(profile.memory_namespace, kind=kind, include_inactive=include_inactive)
        return [{field: value for field, value in record.model_dump(mode="json").items() if field in _MEMORY_FIELDS}
                for record in records]

    @router.post("/repository-profiles/{profile_id}/memory/{memory_id}/invalidate", status_code=204)
    def invalidate_memory(profile_id: str, memory_id: Annotated[str, PathParam(pattern=r"^[0-9a-f]{32}$")]):
        profile = require_memory_profile(profile_id)
        if not memory_store().deactivate(profile.memory_namespace, memory_id):
            raise HTTPException(404, "Repository memory record not found or already inactive.")
        return Response(status_code=204, headers=_PATCH_HEADERS)

    @router.delete("/repository-profiles/{profile_id}/memory/{memory_id}", status_code=204)
    def delete_memory(profile_id: str, memory_id: Annotated[str, PathParam(pattern=r"^[0-9a-f]{32}$")]):
        profile = require_memory_profile(profile_id)
        if not memory_store().delete(profile.memory_namespace, memory_id):
            raise HTTPException(404, "Repository memory record not found.")
        return Response(status_code=204, headers=_PATCH_HEADERS)

    @router.get("/repository-memory-results")
    def memory_results():
        return _memory_results(memory_summary)

    @router.get("/repository-runs")
    def list_runs():
        return store.list()

    @router.get("/repository-runs/{run_id}")
    def get_run(run_id: str):
        return require_run(run_id)

    @router.get("/repository-runs/{run_id}/events")
    def get_events(run_id: str, after: Annotated[int, Query(ge=0)] = 0):
        require_run(run_id)
        return store.events(run_id, after)

    @router.post("/repository-runs/{run_id}/approve", status_code=202)
    def approve(run_id: str, decision: RepositoryApproval):
        require_run(run_id)
        if not store.resume(run_id, decision.approved):
            raise HTTPException(409, "Repository run is not awaiting approval.")
        return {"id": run_id, "status": "accepted"}

    @router.post("/repository-runs/{run_id}/cancel", status_code=202)
    def cancel(run_id: str):
        require_run(run_id)
        if not store.cancel(run_id):
            raise HTTPException(409, "Repository run is terminal or cancellation is already pending.")
        return {"id": run_id, "status": "accepted"}

    @router.get("/repository-runs/{run_id}/preview")
    def preview(run_id: str):
        if require_run(run_id)["status"] != "paused":
            raise HTTPException(404, "Repository patch preview unavailable.")
        return FileResponse(patch_file(run_id, "draft.patch"), media_type="text/plain", headers=_PATCH_HEADERS)

    @router.get("/repository-runs/{run_id}/patch")
    def download(run_id: str):
        run = require_run(run_id)
        if run["status"] != "succeeded" or (run["result"] or {}).get("artifact") != "change.patch":
            raise HTTPException(404, "Repository patch unavailable.")
        return FileResponse(patch_file(run_id, "change.patch"), filename="change.patch",
                            media_type="text/plain", headers=_PATCH_HEADERS)

    return router
