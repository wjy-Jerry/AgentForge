"""Common evidence contract for locally anchored repository retrieval."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from typing import Protocol


@dataclass(frozen=True)
class DependencyEvidence:
    target: str
    relation: str

    def __post_init__(self):
        if not isinstance(self.target, str) or not isinstance(self.relation, str):
            raise ValueError('Invalid dependency edge')


@dataclass(frozen=True)
class RetrievalEvidence:
    repository_id: str
    commit_sha: str
    snapshot_id: str | None
    entity_id: str | None
    file_path: str
    symbol: str | None
    start_line: int
    end_line: int
    code: str
    score: float | None
    dependencies: tuple[DependencyEvidence, ...]
    retrieval_backend: str
    provenance: str

    def __post_init__(self):
        if not 1 <= self.start_line <= self.end_line or (self.score is not None and not math.isfinite(self.score)):
            raise ValueError('Invalid line range or ranking score')

    @property
    def code_digest(self):
        return hashlib.sha256(self.code.encode()).hexdigest()

    def annotations(self):
        return {'repository_id': self.repository_id, 'commit_sha': self.commit_sha, 'snapshot': self.snapshot_id,
                'entity_id': self.entity_id, 'retrieval_backend': self.retrieval_backend, 'provenance': self.provenance,
                'code_digest': self.code_digest, 'score': self.score,
                'dependencies': [{'target': edge.target, 'relation': edge.relation} for edge in self.dependencies]}


class RetrievalProvider(Protocol):
    def search(self, repo, query: str, limit: int, *, remaining: float) -> list[dict]: ...


def annotate_local(rows, *, repository_id, commit, method):
    return [row | RetrievalEvidence(repository_id, commit, None, None, row['path'], row.get('symbol'),
                                    row['start'], row['end'], row['text'], None, (), method,
                                    'pinned_git_blob').annotations() for row in rows]
