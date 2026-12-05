"""Durable agent ledger: prediction outbox, evidence outbox, runtime config (D-016, D-017).

SQLite in WAL mode on the persistent state volume. The exact payload bytes are
committed BEFORE the first send, and the UNIQUE(session_id, roll_no, event_id)
constraint makes a second decision for the same event impossible, including
after a restart.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS outbox (
    session_id     TEXT NOT NULL,
    roll_no        TEXT NOT NULL,
    event_id       TEXT NOT NULL,
    payload        BLOB NOT NULL,
    payload_sha256 TEXT NOT NULL,
    base_url       TEXT NOT NULL,
    state          TEXT NOT NULL CHECK (state IN ('PENDING','ACCEPTED','CLOSED_UNSENT','FAILED')),
    attempts       INTEGER NOT NULL DEFAULT 0,
    receipt        TEXT,
    last_error     TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE (session_id, roll_no, event_id)
);
CREATE TABLE IF NOT EXISTS evidence_outbox (
    session_id     TEXT NOT NULL,
    evidence_id    TEXT NOT NULL,
    payload        BLOB NOT NULL,
    base_url       TEXT NOT NULL,
    state          TEXT NOT NULL CHECK (state IN ('PENDING','ACCEPTED','FAILED')),
    attempts       INTEGER NOT NULL DEFAULT 0,
    receipt        TEXT,
    last_error     TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE (session_id, evidence_id)
);
CREATE TABLE IF NOT EXISTS config_changes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    key            TEXT NOT NULL,
    old_value      TEXT,
    new_value      TEXT,
    set_at_utc     TEXT NOT NULL,
    set_by         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runtime_config (
    key            TEXT PRIMARY KEY,
    value          TEXT,
    set_at_utc     TEXT NOT NULL,
    set_by         TEXT NOT NULL,
    previous_value TEXT
);
"""


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class OutboxRow:
    session_id: str
    roll_no: str
    event_id: str
    payload: bytes
    payload_sha256: str
    base_url: str
    state: str
    attempts: int
    receipt: dict[str, Any] | None
    last_error: str | None


class Ledger:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()  # the retrain thread shares this connection
        self._x("PRAGMA journal_mode=WAL")
        self._x("PRAGMA synchronous=FULL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _x(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, params)

    # ---- prediction outbox ---------------------------------------------------------
    @staticmethod
    def _row(r: sqlite3.Row | None) -> OutboxRow | None:
        if r is None:
            return None
        return OutboxRow(
            r["session_id"], r["roll_no"], r["event_id"], bytes(r["payload"]),
            r["payload_sha256"], r["base_url"], r["state"], r["attempts"],
            json.loads(r["receipt"]) if r["receipt"] else None, r["last_error"],
        )  # fmt: skip

    def get_prediction(self, session_id: str, roll_no: str, event_id: str) -> OutboxRow | None:
        cur = self._x(
            "SELECT * FROM outbox WHERE session_id=? AND roll_no=? AND event_id=?",
            (session_id, roll_no, event_id),
        )
        return self._row(cur.fetchone())

    def add_prediction(
        self, session_id: str, roll_no: str, event_id: str, payload: bytes, base_url: str
    ) -> OutboxRow:
        """Persist the exact envelope before it is sent.

        Raises sqlite3.IntegrityError on a second decision for the same event.
        """
        now = utc_now()
        self._x(
            "INSERT INTO outbox (session_id, roll_no, event_id, payload, payload_sha256,"
            " base_url, state, created_at_utc, updated_at_utc)"
            " VALUES (?,?,?,?,?,?, 'PENDING', ?, ?)",
            (
                session_id,
                roll_no,
                event_id,
                payload,
                hashlib.sha256(payload).hexdigest(),
                base_url,
                now,
                now,
            ),
        )
        row = self.get_prediction(session_id, roll_no, event_id)
        if row is None:  # pragma: no cover - the INSERT above committed it
            raise RuntimeError("outbox row vanished after insert")
        return row

    def update_prediction(
        self,
        row: OutboxRow,
        *,
        state: str,
        attempts: int,
        receipt: dict[str, Any] | None,
        error: str | None,
    ) -> None:
        self._x(
            "UPDATE outbox SET state=?, attempts=?, receipt=COALESCE(?, receipt),"
            " last_error=?, updated_at_utc=?"
            " WHERE session_id=? AND roll_no=? AND event_id=?",
            (
                state, attempts, json.dumps(receipt) if receipt else None, error, utc_now(),
                row.session_id, row.roll_no, row.event_id,
            ),
        )  # fmt: skip

    def pending_predictions(self) -> list[OutboxRow]:
        cur = self._x("SELECT * FROM outbox WHERE state='PENDING' ORDER BY created_at_utc")
        return [r for r in (self._row(x) for x in cur.fetchall()) if r is not None]

    def last_receipt_id(self) -> str | None:
        cur = self._x(
            "SELECT receipt FROM outbox WHERE state='ACCEPTED'"
            " ORDER BY updated_at_utc DESC, rowid DESC LIMIT 1"
        )
        r = cur.fetchone()
        return json.loads(r["receipt"])["receipt_id"] if r else None

    # ---- evidence outbox -------------------------------------------------------------
    def add_evidence(
        self, session_id: str, evidence_id: str, payload: bytes, base_url: str
    ) -> bool:
        """Queue evidence for delivery. Returns False if this evidence_id already exists."""
        now = utc_now()
        try:
            self._x(
                "INSERT INTO evidence_outbox (session_id, evidence_id, payload, base_url,"
                " state, created_at_utc, updated_at_utc)"
                " VALUES (?,?,?,?, 'PENDING', ?, ?)",
                (session_id, evidence_id, payload, base_url, now, now),
            )
        except sqlite3.IntegrityError:
            return False
        return True

    def pending_evidence(self, limit: int = 50) -> list[sqlite3.Row]:
        cur = self._x(
            "SELECT * FROM evidence_outbox WHERE state='PENDING' ORDER BY rowid LIMIT ?", (limit,)
        )
        return cur.fetchall()

    def update_evidence(
        self,
        session_id: str,
        evidence_id: str,
        *,
        state: str,
        attempts: int,
        receipt: Any,
        error: str | None,
    ) -> None:
        self._x(
            "UPDATE evidence_outbox SET state=?, attempts=?, receipt=?, last_error=?,"
            " updated_at_utc=? WHERE session_id=? AND evidence_id=?",
            (
                state,
                attempts,
                json.dumps(receipt) if receipt else None,
                error,
                utc_now(),
                session_id,
                evidence_id,
            ),
        )

    # ---- runtime config (plan 8.5) ------------------------------------------------------
    def get_config(self, key: str) -> str | None:
        r = self._x("SELECT value FROM runtime_config WHERE key=?", (key,)).fetchone()
        return None if r is None else r["value"]

    def set_config(self, key: str, value: str | None, *, set_by: str) -> str | None:
        previous = self.get_config(key)
        self._x(
            "INSERT INTO runtime_config (key, value, set_at_utc, set_by, previous_value)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value, set_at_utc=excluded.set_at_utc,"
            " set_by=excluded.set_by, previous_value=excluded.previous_value",
            (key, value, utc_now(), set_by, previous),
        )
        self._x(
            "INSERT INTO config_changes (key, old_value, new_value, set_at_utc, set_by)"
            " VALUES (?,?,?,?,?)",
            (key, previous, value, utc_now(), set_by),
        )
        return previous

    def config_row(self, key: str) -> dict[str, Any] | None:
        r = self._x("SELECT * FROM runtime_config WHERE key=?", (key,)).fetchone()
        return None if r is None else dict(r)

    def config_change_count(self, key: str) -> int:
        return int(self._x("SELECT COUNT(*) FROM config_changes WHERE key=?", (key,)).fetchone()[0])
