from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from harness.contracts import RunRequest


class RunStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "runs.sqlite"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, request TEXT NOT NULL, status TEXT NOT NULL,
                    created REAL NOT NULL, started REAL, finished REAL, result TEXT, idempotency TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id),
                    kind TEXT NOT NULL, data TEXT NOT NULL, time REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS run_events ON events(run_id, seq);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _event(db, run_id: str, kind: str, data: dict):
        db.execute("INSERT INTO events(run_id, kind, data, time) VALUES (?, ?, ?, ?)",
                   (run_id, kind, json.dumps(data, ensure_ascii=False), time.time()))

    def create(self, request: RunRequest, key: str | None = None) -> str:
        payload = request.model_dump_json()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if key is not None:
                row = db.execute("SELECT id, request FROM runs WHERE idempotency = ?", (key,)).fetchone()
                if row:
                    if row["request"] != payload:
                        raise ValueError("Idempotency key already belongs to another payload.")
                    return row["id"]
            run_id = uuid4().hex
            db.execute("INSERT INTO runs(id, request, status, created, idempotency) VALUES (?, ?, 'queued', ?, ?)",
                       (run_id, payload, time.time(), key))
            self._event(db, run_id, "queued", {"engine": request.engine, "task": request.task})
        return run_id

    def claim(self):
        with self.connect() as db:
            row = db.execute("""
                UPDATE runs SET status='running', started=?
                WHERE id=(SELECT id FROM runs WHERE status='queued' ORDER BY created LIMIT 1)
                RETURNING id, request
            """, (time.time(),)).fetchone()
            if row:
                self._event(db, row["id"], "running", {})
                return row["id"], RunRequest.model_validate_json(row["request"])
        return None

    def emit(self, run_id: str, kind: str, data: dict):
        with self.connect() as db:
            self._event(db, run_id, kind, data)

    def finish(self, run_id: str, result: dict):
        status = "succeeded" if result.get("completed") else "failed"
        with self.connect() as db:
            changed = db.execute("UPDATE runs SET status=?, result=?, finished=? WHERE id=? AND status='running'",
                                 (status, json.dumps(result, ensure_ascii=False), time.time(), run_id))
            if changed.rowcount:
                self._event(db, run_id, status, {"result": result})

    @staticmethod
    def _entry(row):
        data = dict(row)
        data["request"] = json.loads(data["request"])
        data["result"] = json.loads(data["result"]) if data["result"] else None
        return data

    def get(self, run_id: str):
        with self.connect() as db:
            row = db.execute("SELECT id,request,status,created,started,finished,result FROM runs WHERE id=?",
                             (run_id,)).fetchone()
        return self._entry(row) if row else None

    def list(self):
        with self.connect() as db:
            return [self._entry(row) for row in db.execute(
                "SELECT id,request,status,created,started,finished,result FROM runs ORDER BY created DESC LIMIT 100"
            )]

    def events(self, run_id: str, after: int):
        with self.connect() as db:
            rows = db.execute(
                "SELECT seq,kind,data,time FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 100",
                (run_id, after),
            )
            return [dict(row) | {"data": json.loads(row["data"])} for row in rows]
