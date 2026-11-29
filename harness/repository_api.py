"""Authenticated operator API for configured repository tasks."""
from __future__ import annotations

from hmac import compare_digest
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from harness.repository_profiles import RepositoryRunRequest, RepositoryRunStore

_MAX_PATCH = 1_048_576
_PATCH_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class RepositorySubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    profile: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    issue: str | None = Field(default=None, min_length=1, max_length=5000)
    engine: Literal["auto", "hardening", "fixed", "adaptive", "parallel"] = "auto"
    routing_policy: Literal["rules", "assisted"] = "rules"


class RepositoryApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool


def repository_router(root: Path, profiles, token: str) -> APIRouter:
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
                                           require_approval=profile.require_approval, profile_revision=profile.revision())
        except ValueError as exc:
            raise HTTPException(422, "Invalid repository task or routing settings.") from exc
        try:
            return {"id": store.create(request, idempotency_key)}
        except ValueError as exc:
            raise HTTPException(409, "Idempotency key already belongs to another request.") from exc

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
