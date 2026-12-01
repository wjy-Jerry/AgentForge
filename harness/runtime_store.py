"""SQLite checkpoints and an atomic, metadata-only runtime event log."""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
from time import perf_counter_ns


class RunBusy(RuntimeError):
    pass


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


@contextmanager
def exclusive_run(lock_file):
    """A separate SQLite lock file keeps ownership through an external call."""
    with closing(sqlite3.connect(lock_file, timeout=0)) as lock:
        try:
            lock.execute('BEGIN EXCLUSIVE')
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise RunBusy('Run is owned by another worker') from exc
            raise
        yield


class SQLiteCheckpointStore:
    def __init__(self, directory: Path):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.database = self.directory / 'runtime.sqlite3'
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS checkpoints (id TEXT PRIMARY KEY, state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runtime_events (
                    seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_by_run ON runtime_events(run_id, seq);
            ''')

    def claim(self, run_id):
        key = hashlib.blake2s(run_id.encode(), digest_size=16).hexdigest()
        return exclusive_run(self.directory / f'{key}.lock')

    def load(self, run_id):
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            row = db.execute('SELECT state FROM checkpoints WHERE id=?', (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, run_id, state, events, *, timings=None):
        start = perf_counter_ns()
        payload = encode(state)
        rows = [(run_id, kind, encode(data)) for kind, data in events]
        ready = perf_counter_ns()
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            opened = perf_counter_ns()
            db.execute('BEGIN IMMEDIATE')
            locked = perf_counter_ns()
            db.execute('INSERT INTO checkpoints VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET state=excluded.state',
                       (run_id, payload))
            db.executemany('INSERT INTO runtime_events(run_id, kind, data) VALUES (?, ?, ?)', rows)
            updated = perf_counter_ns()
            db.commit()
            committed = perf_counter_ns()
        if timings is not None:
            timings.update(serialize_ns=ready-start, open_ns=opened-ready, lock_wait_ns=locked-opened,
                           update_ns=updated-locked, commit_ns=committed-updated)

    def events(self, run_id, after=0):
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            return [(seq, kind, json.loads(data)) for seq, kind, data in db.execute(
                'SELECT seq, kind, data FROM runtime_events WHERE run_id=? AND seq>? ORDER BY seq', (run_id, after))]
