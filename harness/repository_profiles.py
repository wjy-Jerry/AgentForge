"""Operator-owned filesystem profiles for repository tasks."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from harness.persistence import RunStore
from harness.repository import MAX_FILES, MAX_PROFILE_FILES
from harness.retrievalforge_client import RetrievalForgeBinding

ProfileId = str
MAX_ISSUE_CHARS = 64 * 1024


class RepositoryRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    task: ProfileId = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    issue: str | None = Field(default=None, min_length=1, max_length=MAX_ISSUE_CHARS)
    engine: Literal["auto", "hardening", "fixed", "adaptive", "parallel"] = "auto"
    routing_policy: Literal["rules", "assisted"] = "rules"
    require_approval: bool = True
    memory_enabled: bool = False
    memory_policy: Literal["on", "auto"] | None = None
    profile_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @property
    def uses_memory(self) -> bool:
        return self.memory_enabled or self.memory_policy is not None


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source: Path
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    issue: str = Field(min_length=1, max_length=MAX_ISSUE_CHARS)
    hidden: Path
    write_roots: tuple[str, ...] = Field(min_length=1, max_length=12)
    test_selector: str | None = Field(default=None, max_length=240)
    require_approval: bool = True
    require_baseline_rejection: bool = True
    allow_create: bool = False
    allow_delete: bool = False
    allow_model: bool = False
    wall_time_seconds: int = Field(default=180, ge=10, le=900)
    test_timeout: int = Field(default=45, ge=3, le=180)
    container_runtime: Literal["runc", "runsc"] | None = None
    source_file_limit: int = Field(default=MAX_FILES, ge=1, le=MAX_PROFILE_FILES)
    model_call_limit: int = Field(default=8, ge=2, le=22)
    model_token_limit: int = Field(default=30000, ge=512, le=100000)
    context_token_limit: int = Field(default=11000, ge=512, le=48000)
    context_order: Literal["priority", "fifo"] = "priority"
    context_mode: Literal["focused", "legacy"] = "focused"
    context_allocation: Literal['priority', 'balanced'] = 'priority'
    skills_root: Path | None = None
    skills_mode: Literal['off', 'all', 'selected'] = 'off'
    retrieval: Literal["auto", "structural", "fts5", "none"] = "auto"
    retrievalforge: RetrievalForgeBinding | None = None
    retrieval_rounds: Literal[1, 2, 3] = 1
    workflow_backend: Literal['langgraph', 'native'] = 'langgraph'
    review_mode: Literal["strategy", "serial", "parallel", "inline"] = "strategy"
    memory_namespace: str | None = Field(default=None, pattern=r"^mem-[0-9a-f]{64}$")
    memory_context_limit: int = Field(default=1200, ge=128, le=4000)
    repair_limit: int = Field(default=2, ge=0, le=4)
    repair_admission: Literal['fixed', 'budgeted'] = 'fixed'
    repair_edit_in_place: bool = False
    tool_call_limit: int = Field(default=24, ge=4, le=80)
    fault_localization: bool = False
    reproduce_bug: bool = False
    candidate_limit: Literal[1, 2] = 1

    def revision(self) -> str:
        exclude = set()
        if self.container_runtime is None:
            exclude.add("container_runtime")
        if self.source_file_limit == MAX_FILES:
            exclude.add("source_file_limit")
        if self.workflow_backend == 'langgraph':
            exclude.add('workflow_backend')
        if self.retrievalforge is None:
            exclude.add("retrievalforge")
        if self.retrieval_rounds == 1:
            exclude.add('retrieval_rounds')
        if self.memory_namespace is None and self.memory_context_limit == 1200:
            exclude.update(("memory_namespace", "memory_context_limit"))
        if self.context_mode == "focused":
            exclude.add("context_mode")
        if self.context_allocation == 'priority':
            exclude.add('context_allocation')
        if self.skills_mode == 'off':
            exclude.update(('skills_root', 'skills_mode'))
        if self.repair_admission == 'fixed':
            exclude.add('repair_admission')
        if not self.repair_edit_in_place:
            exclude.add("repair_edit_in_place")
        if not self.fault_localization:
            exclude.add("fault_localization")
        if not self.reproduce_bug:
            exclude.add("reproduce_bug")
        if self.candidate_limit == 1:
            exclude.add("candidate_limit")
        return hashlib.sha256(self.model_dump_json(exclude=exclude).encode()).hexdigest()


class RepositoryRunStore(RunStore):
    request_type = RepositoryRunRequest


def load_profiles(path: Path | None = None) -> dict[str, Profile]:
    if path is None:
        configured = os.environ.get("HARNESS_REPOSITORY_PROFILES")
        if not configured:
            return {}
        path = Path(configured)
    path = path.resolve(strict=True)
    with path.open("rb") as stream:
        data = stream.read(128_001)
    if len(data) > 128_000:
        raise ValueError("Repository profiles file exceeds the size limit.")
    rows = json.loads(data)
    if not isinstance(rows, dict) or len(rows) > 40:
        raise ValueError("Expected at most 40 operator profiles.")
    profiles = {}
    for key, row in rows.items():
        RepositoryRunRequest(task=key)
        profile = Profile.model_validate(row)
        profiles[key] = profile.model_copy(update={
            "source": (path.parent / profile.source).resolve(),
            "hidden": (path.parent / profile.hidden).resolve(),
            "skills_root": (path.parent / profile.skills_root).resolve() if profile.skills_root else None,
        })
    return profiles
