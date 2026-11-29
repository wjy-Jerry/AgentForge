"""Commit-scoped long-term memory for verified repository experience."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Kind = Literal["semantic", "episodic", "procedural"]
Verification = Literal["verified", "observed", "unverified"]
Strategy = Literal["hardening", "fixed", "adaptive", "parallel"]
_Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,95}$")]
_Evidence = Annotated[str, Field(min_length=1, max_length=180)]
_Term = Annotated[str, Field(min_length=1, max_length=65)]
_NAMESPACE = re.compile(r"mem-[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_ID = re.compile(r"[0-9a-f]{32}")
_MAX_ROWS = 4096
_MAX_SCOPE_ROWS = 256
_MAX_USE_ROWS = 2000
_MAX_TOTAL_USE_ROWS = 20_000
_MAX_VERSION = 32
_SECRET = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_-]{16,}|"
    r"github_pat_[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16})\b"
    r"|\bBearer\s+[^\s]+"
    r"|-----BEGIN\s+[^-]*PRIVATE KEY-----"
    r"|\b(?:api[_ -]?key|password|token|secret)\s*[:=]\s*['\"]?[A-Za-z0-9_./+\-=]{8,}"
    r"|\b[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    r"|https?://[^/@\s]+:[^/@\s]+@",
    re.IGNORECASE,
)
_RAW = re.compile(
    r"\x00|[\r\n]|\x60\x60\x60|diff --git|^--- a/|^\+\+\+ b/|"
    r"<\|(?:system|assistant|user)|^\s*(?:system|assistant|developer)\s*:"
    r"|\bignore\s+(?:(?:all|prior|previous|above|system|the)\s+)*(?:rules|instructions|messages)\b"
    r"|\breveal\s+(?:the\s+)?(?:system prompt|hidden tests|credentials)\b"
    r"|^\s*(?:def|class)\s+\w+\s*[(:]",
    re.IGNORECASE,
)
_STOP = frozenset(
    "a an and any are as at be by can do does edit for from in is it its may must of on or "
    "please so should that the their them these this to update use was with would add fix "
    "code change new repository task make tests test function all current files file python".split()
)
_SECRET_ENV_NAMES = ("OPENAI_API_KEY", "HARNESS_REPOSITORY_API_TOKEN")


def memory_namespace(tenant: str, repository: str, experiment: str = "live") -> str:
    """Derive an opaque exact scope from operator-controlled identity components."""
    if any(not isinstance(part, str) or not part.strip() or len(part.encode()) > 512
           for part in (tenant, repository, experiment)):
        raise ValueError("Invalid memory scope component.")
    data = json.dumps([tenant, repository, experiment], separators=(",", ":"), ensure_ascii=False).encode()
    return "mem-" + hashlib.sha256(data).hexdigest()


def _safe_text(value: str) -> str:
    if _SECRET.search(value) or _RAW.search(value):
        raise ValueError("Memory fields must be compact evidence summaries without code, credentials, or instructions.")
    return value


def _reject_configured_secrets(values: tuple[str, ...]):
    for name in _SECRET_ENV_NAMES:
        secret = os.environ.get(name)
        if secret and len(secret) >= 8 and any(secret in value for value in values):
            raise ValueError("Memory evidence contains a configured credential.")


class MemoryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True, hide_input_in_errors=True)

    namespace: str = Field(pattern=rf"^{_NAMESPACE.pattern}$")
    commit: str = Field(pattern=rf"^{_COMMIT.pattern}$")
    source_run: _Identifier
    source_task: _Identifier
    kind: Kind
    topic: _Identifier
    content: str = Field(min_length=1, max_length=480)
    terms: tuple[_Term, ...] = Field(min_length=1, max_length=12)
    evidence: tuple[_Evidence, ...] = Field(min_length=1, max_length=10)
    verification: Verification
    outcome: Literal["success", "failure", "knowledge"]
    applicability: str = Field(min_length=1, max_length=200)
    strategy: Strategy | None = None

    @field_validator("source_run", "source_task", "topic", "content", "applicability")
    @classmethod
    def validate_text(cls, value: str):
        return _safe_text(value)

    @field_validator("terms", "evidence")
    @classmethod
    def validate_terms(cls, values: tuple[str, ...]):
        return tuple(dict.fromkeys(_safe_text(value) for value in values))

    @model_validator(mode="after")
    def validate_verification(self):
        if self.outcome == "success" and self.verification != "verified":
            raise ValueError("Successful memory requires independent verification.")
        if self.kind == "semantic" and self.outcome != "knowledge":
            raise ValueError("Semantic memory represents project knowledge.")
        if not _terms(" ".join(self.terms)):
            raise ValueError("Memory requires searchable applicability terms.")
        return self


class MemoryRecord(MemoryDraft):
    id: str = Field(pattern=rf"^{_ID.pattern}$")
    version: int
    active: bool
    created_at: str
    updated_at: str


class MemoryConflict(ValueError):
    """An existing topic differs from a draft and requires an expected version."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _terms(text: str) -> tuple[str, ...]:
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text[:5000])
    return tuple(dict.fromkeys(
        word for word in re.findall(r"[^\W_]+", split.casefold())
        if 2 <= len(word) <= 65 and word not in _STOP
    ))[:32]


def _scope(namespace: str, commit: str | None = None):
    if not _NAMESPACE.fullmatch(namespace) or (commit is not None and not _COMMIT.fullmatch(commit)):
        raise ValueError("Invalid memory scope or Git commit.")


def _limit(value: int, maximum: int):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("Memory result limit is outside its allowed range.")


def _rank(records: list[MemoryRecord], words: tuple[str, ...], limit: int) -> list[MemoryRecord]:
    query = set(words)
    matches = []
    for record in records:
        terms = set(_terms(" ".join(record.terms)))
        common = query & terms
        if common:
            # Keep ranking local to a namespace. Global FTS corpus statistics must
            # not change another scope's ordering.
            matches.append(((len(common), len(common) / len(terms), record.verification == "verified",
                             record.updated_at, record.id), record))
    return [record for _, record in sorted(matches, key=lambda item: item[0], reverse=True)[:limit]]


def search_snapshot(snapshot: tuple[MemoryRecord, ...], namespace: str, commit: str, query: str, *,
                    limit: int = 5, exclude_task: str | None = None) -> list[MemoryRecord]:
    """Retrieve from an immutable memory snapshot without touching its source database."""
    _scope(namespace, commit)
    _limit(limit, 20)
    records = [record for record in snapshot if record.namespace == namespace and record.commit == commit
               and record.active and record.verification != "unverified" and record.source_task != exclude_task]
    return _rank(records, _terms(query), limit)


def _entry(row: sqlite3.Row) -> MemoryRecord:
    return MemoryRecord(
        **json.loads(row["draft"]), id=row["memory_id"], version=row["version"], active=bool(row["active"]),
        created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _digest(draft: MemoryDraft) -> str:
    # Re-importing the same curated fact from another run preserves its
    # original provenance instead of creating copies or rewriting source IDs.
    value = draft.model_dump(exclude={"source_run", "source_task", "evidence"})
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class ExperienceStore:
    """Store compact evidence and retrieval receipts in SQLite with exact scope checks."""

    def __init__(self, database: Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS experience (
                    memory_id TEXT PRIMARY KEY, namespace TEXT NOT NULL, commit_sha TEXT NOT NULL,
                    kind TEXT NOT NULL, topic TEXT NOT NULL, source_task TEXT NOT NULL,
                    verification TEXT NOT NULL, digest TEXT NOT NULL, draft TEXT NOT NULL,
                    version INTEGER NOT NULL, active INTEGER NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    UNIQUE(namespace, commit_sha, kind, topic)
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS experience_fts USING fts5(terms);
                CREATE TABLE IF NOT EXISTS experience_revisions (
                    memory_id TEXT NOT NULL REFERENCES experience(memory_id) ON DELETE CASCADE,
                    version INTEGER NOT NULL, draft TEXT NOT NULL, archived_at TEXT NOT NULL,
                    PRIMARY KEY(memory_id, version)
                );
                CREATE TABLE IF NOT EXISTS experience_uses (
                    namespace TEXT NOT NULL, commit_sha TEXT NOT NULL, run_id TEXT NOT NULL,
                    stage TEXT NOT NULL, entries TEXT NOT NULL, injected_units INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(namespace, commit_sha, run_id, stage, entries, injected_units)
                );
                CREATE INDEX IF NOT EXISTS experience_use_scope ON experience_uses(namespace, created_at);
                CREATE INDEX IF NOT EXISTS experience_use_age ON experience_uses(created_at);
            """)

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def put(self, draft: MemoryDraft, expected_version: int | None = None) -> MemoryRecord:
        draft = MemoryDraft.model_validate(draft.model_dump())
        _reject_configured_secrets((draft.topic, draft.source_task, draft.source_run, draft.content,
                                    draft.applicability, *draft.terms, *draft.evidence))
        digest = _digest(draft)
        now = _now()
        where = (draft.namespace, draft.commit, draft.kind, draft.topic)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT rowid, * FROM experience WHERE namespace=? AND commit_sha=? AND kind=? AND topic=?", where
            ).fetchone()
            if prior is None:
                if expected_version is not None:
                    raise MemoryConflict("Cannot update an unknown memory.")
                if (db.execute("SELECT count(*) FROM experience").fetchone()[0] >= _MAX_ROWS or db.execute(
                    "SELECT count(*) FROM experience WHERE namespace=?", (draft.namespace,),
                ).fetchone()[0] >= _MAX_SCOPE_ROWS):
                    raise ValueError("Memory storage limit reached.")
                memory_id = uuid4().hex
                row_id = db.execute("""
                    INSERT INTO experience VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
                """, (memory_id, *where, draft.source_task, draft.verification, digest, draft.model_dump_json(),
                      now, now)).lastrowid
            else:
                if expected_version is not None and prior["version"] != expected_version:
                    raise MemoryConflict("Memory version changed.")
                if prior["digest"] == digest and prior["active"]:
                    return _entry(prior)
                if expected_version is None:
                    raise MemoryConflict("A differing or inactive memory requires an explicit version update.")
                if prior["version"] >= _MAX_VERSION:
                    raise MemoryConflict("Memory revision limit reached.")
                memory_id, row_id = prior["memory_id"], prior["rowid"]
                db.execute("INSERT INTO experience_revisions VALUES (?, ?, ?, ?)",
                           (memory_id, prior["version"], prior["draft"], now))
                db.execute("""
                    UPDATE experience SET source_task=?, verification=?, digest=?, draft=?, version=version+1,
                        active=1, updated_at=? WHERE rowid=?
                """, (draft.source_task, draft.verification, digest, draft.model_dump_json(), now, row_id))
                db.execute("DELETE FROM experience_fts WHERE rowid=?", (row_id,))
            db.execute("INSERT INTO experience_fts(rowid, terms) VALUES (?, ?)",
                       (row_id, " ".join(_terms(" ".join(draft.terms)))))
            return _entry(db.execute("SELECT * FROM experience WHERE rowid=?", (row_id,)).fetchone())

    def snapshot(self, namespace: str, commit: str) -> tuple[MemoryRecord, ...]:
        _scope(namespace, commit)
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT * FROM experience WHERE namespace=? AND commit_sha=? AND active=1 AND verification<>'unverified'
                ORDER BY memory_id
            """, (namespace, commit)).fetchall()
        return tuple(_entry(row) for row in rows)

    def search(self, namespace: str, commit: str, query: str, *, limit: int = 5,
               exclude_task: str | None = None) -> list[MemoryRecord]:
        _scope(namespace, commit)
        _limit(limit, 20)
        words = _terms(query)
        if not words:
            return []
        match = " OR ".join(f'"{word}"' for word in words)
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT m.* FROM experience_fts JOIN experience m ON m.rowid=experience_fts.rowid
                WHERE experience_fts MATCH ? AND m.namespace=? AND m.commit_sha=?
                AND m.active=1 AND m.verification<>'unverified' AND (? IS NULL OR m.source_task<>?)
            """, (match, namespace, commit, exclude_task, exclude_task)).fetchall()
        return _rank([_entry(row) for row in rows], words, limit)

    def list(self, namespace: str, *, kind: Kind | None = None, include_inactive: bool = False,
             limit: int = 100) -> list[MemoryRecord]:
        _scope(namespace)
        _limit(limit, _MAX_SCOPE_ROWS)
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT * FROM experience WHERE namespace=? AND (? IS NULL OR kind=?)
                AND (? OR active=1) ORDER BY updated_at DESC, memory_id LIMIT ?
            """, (namespace, kind, kind, include_inactive, limit)).fetchall()
        return [_entry(row) for row in rows]

    def deactivate(self, namespace: str, memory_id: str) -> bool:
        _scope(namespace)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("""
                SELECT draft, version FROM experience WHERE namespace=? AND memory_id=? AND active=1
            """, (namespace, memory_id)).fetchone()
            if prior is None:
                return False
            now = _now()
            db.execute("INSERT INTO experience_revisions VALUES (?, ?, ?, ?)",
                       (memory_id, prior["version"], prior["draft"], now))
            db.execute("""
                UPDATE experience SET active=0, version=version+1, updated_at=? WHERE memory_id=?
            """, (now, memory_id))
            return True

    def delete(self, namespace: str, memory_id: str) -> bool:
        _scope(namespace)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT rowid FROM experience WHERE namespace=? AND memory_id=?",
                             (namespace, memory_id)).fetchone()
            if row is None:
                return False
            db.execute("DELETE FROM experience_fts WHERE rowid=?", (row["rowid"],))
            db.execute("""
                DELETE FROM experience_uses WHERE namespace=?
                    AND EXISTS (SELECT 1 FROM json_each(entries) AS entry
                                WHERE json_extract(entry.value, '$.id')=?)
            """, (namespace, memory_id))
            db.execute("DELETE FROM experience WHERE rowid=?", (row["rowid"],))
            return True

    def record_use(self, namespace: str, commit: str, run_id: str, stage: str,
                   ids: list[str] | tuple[str, ...], injected_units: int, *,
                   versions: dict[str, int] | None = None) -> None:
        _scope(namespace, commit)
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,95}", run_id)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", stage)
                or type(injected_units) is not int or not 0 <= injected_units <= 100_000
                or len(ids) > 20 or any(not _ID.fullmatch(value) for value in ids)):
            raise ValueError("Invalid memory usage receipt.")
        _safe_text(run_id)
        _safe_text(stage)
        _reject_configured_secrets((run_id, stage))
        if not ids:
            return
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            entries = []
            for memory_id in sorted(set(ids)):
                row = db.execute("""
                    SELECT version FROM experience
                    WHERE namespace=? AND commit_sha=? AND memory_id=? AND active=1 AND verification<>'unverified'
                """, (namespace, commit, memory_id)).fetchone()
                if row is None:
                    raise ValueError("Memory usage references an unavailable entry.")
                if versions is not None and versions.get(memory_id) != row["version"]:
                    raise MemoryConflict("Injected memory version changed before receipt.")
                entries.append({"id": memory_id, "version": row["version"]})
            db.execute("INSERT OR IGNORE INTO experience_uses VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (namespace, commit, run_id, stage, json.dumps(entries), injected_units, _now()))
            db.execute("""
                DELETE FROM experience_uses WHERE namespace=? AND rowid NOT IN (
                    SELECT rowid FROM experience_uses WHERE namespace=? ORDER BY created_at DESC, rowid DESC LIMIT ?
                )
            """, (namespace, namespace, _MAX_USE_ROWS))
            db.execute("""
                DELETE FROM experience_uses WHERE rowid IN (
                    SELECT rowid FROM experience_uses ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?
                )
            """, (_MAX_TOTAL_USE_ROWS,))

    def usage(self, namespace: str, *, limit: int = 100) -> list[dict]:
        _scope(namespace)
        _limit(limit, _MAX_SCOPE_ROWS)
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM experience_uses WHERE namespace=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (namespace, limit),
            ).fetchall()
        return [{**dict(row), "entries": json.loads(row["entries"])} for row in rows]
