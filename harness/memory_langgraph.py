"""Store bounded, controller-built experience snapshots with LangGraph SqliteStore."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from langgraph.store.sqlite import SqliteStore

MAX_RECORDS = 256
MAX_SNAPSHOT_BYTES = 1_048_576
_KEY = "controller-snapshot-v1"
_SCOPE_PART = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _namespace(scope: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(scope, tuple) or not 1 <= len(scope) <= 8 or any(
        not isinstance(part, str) or _SCOPE_PART.fullmatch(part) is None for part in scope
    ):
        raise ValueError("Invalid experience namespace.")
    return ("harness-experience", *scope)


def _canonical(records: list[dict]) -> bytes:
    if not isinstance(records, list) or len(records) > MAX_RECORDS or any(
        not isinstance(record, dict) for record in records
    ):
        raise ValueError("Invalid experience snapshot records.")
    content = json.dumps(records, allow_nan=False, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    if len(content) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Experience snapshot exceeds its byte limit.")
    return content


class LangGraphCatalog:
    """Persist each exact namespace as one atomic JSON value.

    The controller owns validation, policy, and retrieval ranking. Indexing is
    disabled for every put so this path never invokes an embedder or a model.
    """

    def __init__(self, database: Path):
        self.database = database

    def replace(self, scope: tuple[str, ...], records: list[dict]) -> None:
        namespace = _namespace(scope)
        content = _canonical(records)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        snapshot = {"records": json.loads(content), "sha256": hashlib.sha256(content).hexdigest()}
        with SqliteStore.from_conn_string(str(self.database)) as store:
            store.put(namespace, _KEY, snapshot, index=False)

    def read(self, scope: tuple[str, ...]) -> list[dict]:
        namespace = _namespace(scope)
        if not self.database.is_file():
            return []
        with SqliteStore.from_conn_string(str(self.database)) as store:
            item = store.get(namespace, _KEY)
        if item is None:
            return []
        records = item.value["records"]
        if hashlib.sha256(_canonical(records)).hexdigest() != item.value.get("sha256"):
            raise ValueError("Experience snapshot digest mismatch.")
        return records
