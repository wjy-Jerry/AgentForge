from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from harness.contracts import RunRequest


_CANCELLED_RESULT = {"completed": False, "reason": "cancelled"}


class RunStore:
    request_type = RunRequest

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "runs.sqlite"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, request TEXT NOT NULL, status TEXT NOT NULL,
                    created REAL NOT NULL, started REAL, finished REAL, result TEXT, idempotency TEXT UNIQUE,
                    cancel_requested INTEGER NOT NULL DEFAULT 0, approval INTEGER,
                    active_seconds REAL NOT NULL DEFAULT 0, active_since REAL
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id),
                    kind TEXT NOT NULL, data TEXT NOT NULL, time REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS run_events ON events(run_id, seq);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
            if "cancel_requested" not in columns:
                db.execute("ALTER TABLE runs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
            if "approval" not in columns:
                db.execute("ALTER TABLE runs ADD COLUMN approval INTEGER")
            if "active_seconds" not in columns:
                db.execute("ALTER TABLE runs ADD COLUMN active_seconds REAL NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE runs ADD COLUMN active_since REAL")
                db.execute("UPDATE runs SET active_since=started WHERE status='running'")
                db.execute("""UPDATE runs SET active_seconds=max(0, coalesce(
                               finished, (SELECT max(time) FROM events WHERE run_id=runs.id AND kind='paused'), started
                               )-started) WHERE started IS NOT NULL AND status<>'running'""")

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
                    if self.request_type.model_validate_json(row["request"]) != request:
                        raise ValueError("Idempotency key already belongs to another payload.")
                    return row["id"]
            run_id = uuid4().hex
            db.execute("INSERT INTO runs(id, request, status, created, idempotency) VALUES (?, ?, 'queued', ?, ?)",
                       (run_id, payload, time.time(), key))
            self._event(db, run_id, "queued", {"engine": request.engine, "task": request.task})
        return run_id

    def pending(self) -> list[str]:
        with self.connect() as db:
            return [row["id"] for row in db.execute(
                "SELECT id FROM runs WHERE status IN ('queued', 'running') ORDER BY created"
            )]

    @contextmanager
    def workspace_claim(self, run_id: str):
        """Hold an OS-backed SQLite write lock for the duration of execution."""
        target = self.root / run_id
        target.mkdir(parents=True, exist_ok=True)
        lock = sqlite3.connect(target / ".worker.sqlite", timeout=0)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    yield None
                    return
                raise
            yield self._claim(run_id)
        finally:
            lock.close()

    def _claim(self, run_id: str):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            row = db.execute("""
                UPDATE runs SET status='running', started=coalesce(started, ?), active_since=coalesce(active_since, ?)
                WHERE id=? AND status IN ('queued', 'running')
                RETURNING request, active_seconds, active_since, approval
            """, (now := time.time(), now, run_id)).fetchone()
            if row:
                kind = "recovered" if previous["status"] == "running" else "running"
                self._event(db, run_id, kind, {})
                active = row["active_seconds"] + max(0, now - row["active_since"])
                return self.request_type.model_validate_json(row["request"]), active, (
                    bool(row["approval"]) if row["approval"] is not None else None
                )
        return None

    def emit(self, run_id: str, kind: str, data: dict):
        with self.connect() as db:
            self._event(db, run_id, kind, data)

    def finish(self, run_id: str, result: dict):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT cancel_requested FROM runs WHERE id=?", (run_id,)).fetchone()
            if row["cancel_requested"]:
                status = "cancelled"
                result = _CANCELLED_RESULT
            else:
                status = "paused" if result.get("waiting_approval") else ("succeeded" if result.get("completed") else "failed")
            now = time.time()
            changed = db.execute("""UPDATE runs SET status=?, result=?, finished=?, approval=NULL,
                                  active_seconds=active_seconds+max(0, ?-coalesce(active_since, ?)), active_since=NULL
                                  WHERE id=? AND status='running'""",
                                 (status, json.dumps(result, ensure_ascii=False), None if status == "paused" else now,
                                  now, now, run_id))
            if changed.rowcount:
                self._event(db, run_id, status, {"result": result})

    def cancel_requested(self, run_id: str) -> bool:
        with self.connect() as db:
            return bool(db.execute("SELECT cancel_requested FROM runs WHERE id=?", (run_id,)).fetchone()[0])

    def cancel(self, run_id: str) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("""
                UPDATE runs SET cancel_requested=1,
                    finished=CASE WHEN status IN ('queued','paused') THEN ? ELSE finished END,
                    result=CASE WHEN status IN ('queued','paused') THEN ? ELSE result END,
                    approval=CASE WHEN status IN ('queued','paused') THEN NULL ELSE approval END,
                    status=CASE WHEN status IN ('queued','paused') THEN 'cancelled' ELSE status END
                WHERE id=? AND status IN ('queued','running','paused') AND cancel_requested=0
                RETURNING status
            """, (time.time(), json.dumps(_CANCELLED_RESULT), run_id)).fetchone()
            if changed:
                if changed["status"] == "cancelled":
                    self._event(db, run_id, "cancelled", {"result": _CANCELLED_RESULT})
                else:
                    self._event(db, run_id, "cancel_requested", {})
                return True
        return False

    def resume(self, run_id: str, approved: bool) -> bool:
        with self.connect() as db:
            changed = db.execute("UPDATE runs SET status='queued', approval=?, result=NULL WHERE id=? AND status='paused'",
                                 (int(approved), run_id))
            if changed.rowcount:
                self._event(db, run_id, "approval", {"approved": approved})
                return True
        return False

    def model_calls(self, run_id: str):
        with self.connect() as db:
            attempts = {}
            for row in db.execute("SELECT data FROM events WHERE run_id=? "
                                  "AND kind IN ('model_call_started','model_call') ORDER BY seq", (run_id,)):
                data = json.loads(row[0])
                attempts[data["ordinal"]] = data
            return list(attempts.values())

    @staticmethod
    def _entry(row):
        data = dict(row)
        data["request"] = json.loads(data["request"])
        data["result"] = json.loads(data["result"]) if data["result"] else None
        return data

    def get(self, run_id: str):
        with self.connect() as db:
            row = db.execute("SELECT id,request,status,created,started,finished,result,active_seconds,active_since FROM runs WHERE id=?",
                             (run_id,)).fetchone()
        return self._entry(row) if row else None

    def list(self):
        with self.connect() as db:
            return [self._entry(row) for row in db.execute(
                "SELECT id,request,status,created,started,finished,result,active_seconds,active_since FROM runs ORDER BY created DESC LIMIT 100"
            )]

    def events(self, run_id: str, after: int):
        with self.connect() as db:
            rows = db.execute(
                "SELECT seq,kind,data,time FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 100",
                (run_id, after),
            )
            return [dict(row) | {"data": json.loads(row["data"])} for row in rows]

    def trace(self, run_id: str):
        with self.connect() as db:
            rows = db.execute("""SELECT seq,kind,data,time FROM events WHERE run_id=?
                AND (kind LIKE 'execution_%' OR kind LIKE 'tool_%' OR kind LIKE 'model_call%')
                ORDER BY seq""", (run_id,))
            return [dict(row) | {"data": json.loads(row["data"])} for row in rows]
