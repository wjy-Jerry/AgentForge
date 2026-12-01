"""Durable admission control for the Phase 6 provider experiment."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from openai import APIConnectionError

from harness.model_gateway import ModelBudgetExceeded


class ExperimentBudgetExceeded(ModelBudgetExceeded):
    def __init__(self, reason: str, **reservation):
        super().__init__(f"Experiment provider admission denied ({reason}).", reason=reason)
        self.reservation = reservation


class ProviderBudget:
    """Reserve prompt bytes, framing, and a provider-enforced output cap before dispatch."""

    def __init__(self, database: Path, *, max_calls=100, max_tokens=200_000, max_output_tokens=2048, input_encoder=None):
        limits = (max_calls, max_tokens, max_output_tokens)
        ceilings = (100, 200_000, 16_384)
        if not all(type(value) is int and 1 <= value <= cap for value, cap in zip(limits, ceilings, strict=True)):
            raise ValueError("Experiment budgets must be positive and within the Phase 6 ceilings.")
        self.database = Path(database).resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.max_calls, self.max_tokens, self.max_output_tokens = limits
        self.input_encoder = input_encoder
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS limits (
                    id INTEGER PRIMARY KEY CHECK (id=1),
                    max_calls INTEGER NOT NULL, max_tokens INTEGER NOT NULL,
                    max_output_tokens INTEGER NOT NULL, stop_reason TEXT
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS reservations (
                    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    finished_at TEXT, input_bound INTEGER NOT NULL, output_bound INTEGER NOT NULL,
                    charge INTEGER NOT NULL, outcome TEXT NOT NULL,
                    input_tokens INTEGER, output_tokens INTEGER, error_class TEXT, provider_status INTEGER
                )
            """)
            db.execute("INSERT OR IGNORE INTO limits VALUES (1, ?, ?, ?, NULL)", limits)
            if tuple(db.execute("SELECT max_calls, max_tokens, max_output_tokens FROM limits").fetchone()) != limits:
                raise ValueError("Cannot resume with a different provider budget.")

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def _prepare(self, kwargs):
        request = dict(kwargs)
        if (("messages" in request) == ("input" in request) or request.get("stream")
                or request.get("background") or request.get("n", 1) != 1):
            raise ExperimentBudgetExceeded("unsupported_provider_request")
        caps = {"max_tokens", "max_completion_tokens", "max_output_tokens"}
        if "messages" in request:
            cap_key = "max_completion_tokens" if "max_completion_tokens" in request else "max_tokens"
        else:
            cap_key = "max_output_tokens"
        if caps & (request.keys() - {cap_key}):
            raise ExperimentBudgetExceeded("unsupported_provider_request")
        requested = request.get(cap_key, self.max_output_tokens)
        if type(requested) is not int or requested < 1:
            raise ExperimentBudgetExceeded("unsupported_provider_request")
        request[cap_key] = output_bound = min(requested, self.max_output_tokens)
        body = {key: value for key, value in request.items() if key != "timeout"}
        content_tokens = 0
        if self.input_encoder is not None:
            # Tokenizer-specific accounting is limited to plain-text chat requests.
            messages = body.get("messages")
            if (not isinstance(messages, list) or not 1 <= len(messages) <= 8
                    or any(not isinstance(message, dict) or set(message) != {"role", "content"}
                           or message["role"] not in {"system", "user", "assistant"}
                           or not isinstance(message["content"], str) for message in messages)
                    or set(body) - {"model", "messages", "response_format", "max_tokens", "max_completion_tokens"}):
                raise ExperimentBudgetExceeded("unsupported_tokenized_chat_request")
            content_tokens = sum(self.input_encoder(message["content"]) for message in messages)
            body["messages"] = [message | {"content": ""} for message in messages]
        try:
            serialized = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as error:
            raise ExperimentBudgetExceeded("unsupported_provider_request") from error
        # Tokenizer-independent bound for a byte-based tokenizer plus undocumented server framing.
        input_bound = content_tokens + len(serialized.encode("utf-8")) + 512
        return request, input_bound, output_bound

    def reserve(self, kwargs, *, run_id, run_token_limit=None):
        """Return a durable ticket and the exact capped request to send."""
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", run_id):
            raise ExperimentBudgetExceeded("missing_experiment_run_id")
        request, input_bound, output_bound = self._prepare(kwargs)
        charge = input_bound + output_bound
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            stop = db.execute("SELECT stop_reason FROM limits WHERE id=1").fetchone()[0]
            if stop:
                raise ExperimentBudgetExceeded(stop)
            if db.execute("SELECT 1 FROM reservations WHERE outcome='in_flight' LIMIT 1").fetchone():
                raise ExperimentBudgetExceeded("provider_call_in_flight_or_interrupted")
            allocated, spent = db.execute(
                "SELECT count(*), coalesce(sum(charge),0) FROM reservations WHERE outcome<>'unsent'"
            ).fetchone()
            if allocated >= self.max_calls or spent + charge > self.max_tokens:
                reason = "global_call_limit" if allocated >= self.max_calls else "global_token_limit"
                db.execute("UPDATE limits SET stop_reason=? WHERE id=1", (reason,))
                db.commit()
                if reason == "global_token_limit":
                    raise ExperimentBudgetExceeded(reason, remaining_tokens=self.max_tokens - spent,
                                                   input_bound=input_bound, output_bound=output_bound)
                raise ExperimentBudgetExceeded(reason)
            if run_token_limit is not None:
                spent_in_run = db.execute(
                    "SELECT coalesce(sum(charge),0) FROM reservations WHERE run_id=?", (run_id,)
                ).fetchone()[0]
                if spent_in_run + charge > run_token_limit:
                    raise ExperimentBudgetExceeded("run_token_limit", remaining_tokens=run_token_limit - spent_in_run,
                                                   input_bound=input_bound, output_bound=output_bound)
            ticket = db.execute("""
                INSERT INTO reservations(run_id,input_bound,output_bound,charge,outcome)
                VALUES (?,?,?,?, 'in_flight')
            """, (run_id, input_bound, output_bound, charge)).lastrowid
        return ticket, request

    def user_content_allowance(self, empty_request, *, run_id, run_token_limit):
        """Advisory space for the escaped user string. Actual dispatch still reserves atomically."""
        _, framing, output = self._prepare(empty_request)
        with closing(self._connect()) as db:
            spent, spent_in_run = db.execute("""
                SELECT coalesce(sum(charge),0), coalesce(sum(CASE WHEN run_id=? THEN charge END),0)
                FROM reservations
            """, (run_id,)).fetchone()
        remaining = self.max_tokens - spent
        if run_token_limit is not None:
            remaining = min(remaining, run_token_limit - spent_in_run)
        return max(0, remaining - framing - output)

    def finish(self, ticket, record, error=None):
        """Reconcile measured usage, or retain the reservation when usage is missing."""
        input_tokens, output_tokens = (record.get(key) for key in ("input_tokens", "output_tokens"))
        status = getattr(error, "status_code", None)
        status = status if type(status) is int and 100 <= status < 600 else None
        stop = _provider_stop(error, status)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            reserved = db.execute(
                "SELECT input_bound, output_bound, charge FROM reservations WHERE id=? AND outcome='in_flight'",
                (ticket,),
            ).fetchone()
            if reserved is None:
                raise RuntimeError("Provider reservation is not in flight.")
            measured = input_tokens is not None and output_tokens is not None
            known_tokens = max((input_tokens or 0) + (output_tokens or 0), record.get("provider_total_tokens", 0))
            charge = known_tokens if measured else max(reserved["charge"], known_tokens)
            if ((input_tokens is not None and input_tokens > reserved["input_bound"])
                    or (output_tokens is not None and output_tokens > reserved["output_bound"])
                    or known_tokens > reserved["charge"]):
                stop = stop or "provider_exceeded_reservation"
            outcome = "error" if error is not None else "measured" if measured else "usage_unknown"
            db.execute("""
                UPDATE reservations SET charge=?, outcome=?, input_tokens=?, output_tokens=?, error_class=?,
                    provider_status=?, finished_at=CURRENT_TIMESTAMP
                WHERE id=?
            """, (charge, outcome, input_tokens, output_tokens, type(error).__name__ if error else None, status, ticket))
            if stop is not None:
                db.execute("UPDATE limits SET stop_reason=coalesce(stop_reason, ?) WHERE id=1", (stop,))

    def unsent(self, ticket):
        """Release a reservation only when the caller knows the transport was never invoked."""
        with closing(self._connect()) as db, db:
            db.execute("""
                UPDATE reservations SET outcome='unsent', charge=0, finished_at=CURRENT_TIMESTAMP
                WHERE id=? AND outcome='in_flight'
            """, (ticket,))

    def recover_interrupted(self):
        """After the exclusive experiment lock is acquired, retain crashed requests at full charge."""
        with closing(self._connect()) as db, db:
            return db.execute("""
                UPDATE reservations SET outcome='interrupted', finished_at=CURRENT_TIMESTAMP
                WHERE outcome='in_flight'
            """).rowcount

    def records(self):
        with closing(self._connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM reservations ORDER BY id")]

    def summary(self):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            stop = db.execute("SELECT stop_reason FROM limits WHERE id=1").fetchone()[0]
            rows = [dict(row) for row in db.execute("SELECT * FROM reservations WHERE outcome<>'unsent'")]
        spent = sum(row["charge"] for row in rows)
        unknown = sum(row["input_tokens"] is None or row["output_tokens"] is None for row in rows)
        known_input = sum(row["input_tokens"] or 0 for row in rows)
        known_output = sum(row["output_tokens"] or 0 for row in rows)
        return {
            "requests_attempted": len(rows), "max_calls": self.max_calls, "max_tokens": self.max_tokens,
            "max_output_tokens": self.max_output_tokens, "remaining_calls": self.max_calls - len(rows),
            "pending_requests": sum(row["outcome"] == "in_flight" for row in rows),
            "known_input_tokens": known_input, "known_output_tokens": known_output,
            "input_tokens": known_input if not unknown else None,
            "output_tokens": known_output if not unknown else None,
            "unknown_usage_calls": unknown, "charged_tokens": spent, "remaining_tokens": max(0, self.max_tokens - spent),
            "stop_reason": stop,
        }


def _provider_stop(error, status):
    if status == 429:
        return "provider_rate_limited"
    if status in (401, 402, 403):
        return "provider_auth_or_quota"
    if status == 408 or (status is not None and status >= 500):
        return "provider_unavailable"
    if isinstance(error, (APIConnectionError, ConnectionError, TimeoutError)):
        return "provider_unavailable"
    return None
