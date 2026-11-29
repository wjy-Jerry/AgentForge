"""Versioned contracts for the shared Phase 6 experiment runner."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from evaluation.cases import CASES, Case
from harness.repository_profiles import Profile

Mode = Literal["fixture", "scripted", "model"]
Kind = Literal["generation", "repository"]
Split = Literal["development", "holdout"]

DATASET = "agentforge-phase6-v1"
UPSTREAM = "https://github.com/more-itertools/more-itertools"
UPSTREAM_COMMIT = "8c1a6ef241b51ff055e89219f050ccf4f15f37f6"
DATA = Path(__file__).resolve().parent / "phase6_data"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fingerprint(data: dict) -> str:
    return _sha(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


@dataclass(frozen=True)
class Task:
    id: str
    level: int
    split: Split
    kind: Kind
    modes: tuple[Mode, ...]
    version: str
    origin: str
    case: Case | None = None
    profile: Profile | None = None
    holdout: Path | None = None
    feedback: Path | None = None
    issue: str | None = None

    def metadata(self) -> dict:
        row = {
            "dataset": DATASET, "id": self.id, "version": self.version, "level": self.level,
            "split": self.split, "kind": self.kind, "modes": list(self.modes), "origin": self.origin,
        }
        if self.case is not None:
            row.update(spec_sha256=_sha(self.case.specification()), case_sha256=_fingerprint(asdict(self.case)),
                       complexity=self.case.complexity, fault=self.case.fault,
                       independent_assertions=len(self.case.checks))
        else:
            assert self.feedback is not None and self.holdout is not None and self.issue is not None
            row.update(upstream=UPSTREAM, upstream_tag="v10.8.0", upstream_commit=UPSTREAM_COMMIT,
                       upstream_license="MIT", issue_sha256=_sha(self.issue.encode()),
                       feedback_sha256=_sha(self.feedback.read_bytes()), holdout_sha256=_sha(self.holdout.read_bytes()))
        return {**row, "task_sha256": _fingerprint(row)}


@dataclass(frozen=True)
class RepositoryCase:
    id: str
    level: int
    split: Split
    origin: str
    issue: str
    model_calls: int
    model_tokens: int
    wall: int


_REPOSITORY_CASES = (
    RepositoryCase(
        "sliced-size", 1, "development", "phase5-custom-task",
        "Fix more_itertools.sliced in more_itertools/more.py. A nonpositive chunk size must raise "
        "ValueError when sliced is called, for both strict and non-strict mode. Positive sizes must retain "
        "current lazy slice iteration, result sequence type, and strict final-slice validation. Change only "
        "the Python library implementation.",
        6, 22000, 160,
    ),
    RepositoryCase(
        "chunked-exact", 2, "development", "phase5-custom-task",
        "Cross-file API change across modules. Add chunked_exact(iterable, n) to more_itertools/more.py, "
        "a lazy wrapper using the existing chunked implementation with strict=True. Reject n <= 0 eagerly "
        "with ValueError. Empty input produces no chunks, valid full chunks are yielded as lists, and an "
        "incomplete final chunk raises ValueError during iteration. Re-export the identical function explicitly "
        "from more_itertools/__init__.py. Keep the more module's existing wildcard export list unchanged. "
        "Do not modify tests or stubs.",
        7, 26000, 190,
    ),
    RepositoryCase(
        "windowed-offsets", 3, "holdout", "phase6-custom-task",
        "Implement a cross-module extension across modules for complete sliding windows. Extend the existing "
        "recipes.sliding_window(iterable, n) with a keyword-only step=1. Result tuples start at offsets "
        "0, step, 2*step and so on, without padding incomplete windows. n and step must be positive, invalid "
        "values raise ValueError at call time. Retain the existing default behavior for positive n. Add "
        "more.windowed_offsets(iterable, n, *, step=1), which delegates window construction to "
        "recipes.sliding_window and lazily emits (offset, window_tuple) records with zero-based offsets. "
        "Export both functions from the top-level package using the existing public export mechanism. "
        "Support single-pass and unbounded iterables without materializing the input. Change only Python "
        "library sources.",
        8, 30000, 210,
    ),
)


def load_registry(repository: Path | None = None) -> dict[str, Task]:
    """Load portable task definitions and bind an optional local pinned repository."""
    tasks = {
        case.id: Task(
            case.id,
            4 if case.fault else {"basic": 1, "stateful": 2, "extended": 3}[case.complexity],
            case.split, "generation", ("scripted",) if case.fault else ("fixture", "model"),
            "expanded-v2", "phase3-expanded-generation", case=case,
        )
        for case in CASES.values()
    }
    for row in _REPOSITORY_CASES:
        file_prefix = row.id.replace("-", "_")
        feedback = DATA / "feedback" / f"{file_prefix}.py"
        holdout = DATA / "holdout" / f"{file_prefix}.py"
        profile = None
        if repository is not None:
            profile = Profile(
                source=repository.resolve(), commit=UPSTREAM_COMMIT, issue=row.issue, hidden=feedback,
                write_roots=("more_itertools",), require_approval=True, allow_model=True,
                wall_time_seconds=row.wall, test_timeout=35, model_call_limit=row.model_calls,
                model_token_limit=row.model_tokens, repair_limit=1,
            )
        tasks[row.id] = Task(row.id, row.level, row.split, "repository", ("model",),
                             "repo-phase6-v1", row.origin, profile=profile, holdout=holdout,
                             feedback=feedback, issue=row.issue)
    return tasks
