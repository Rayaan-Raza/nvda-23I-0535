"""Append-only UTF-8 JSON Lines evidence under EVIDENCE_PATH (README contract).

predictions.jsonl   one line per attempted POST /v1/predictions (incl. failures)
agent_events.jsonl  local decision trace (README action enum)
agent_receipts.jsonl central evidence delivery attempts and receipts
snapshots/          exact raw market responses, one file per fetch that was used
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from nvda_market_intelligence.agent.ledger import utc_now

_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


class EvidenceLog:
    def __init__(self, root: Path | str, *, roll_no: str, forbidden: tuple[str, ...] = ()) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.roll_no = roll_no
        self._forbidden = tuple(s for s in forbidden if s)

    def _append(self, name: str, record: dict[str, Any]) -> dict[str, Any]:
        line = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False)
        for secret in self._forbidden:  # defence in depth: a secret must never reach evidence
            if secret in line:
                raise RuntimeError(f"refusing to write a secret into {name}")
        with (self.root / name).open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return record

    def prediction_attempt(
        self, *, session_id: str | None, event_id: str | None, attempt_no: int,
        payload: dict[str, Any], http_status: int | None, receipt: dict[str, Any] | None,
        error: str | None,
    ) -> dict[str, Any]:  # fmt: skip
        return self._append(
            "predictions.jsonl",
            {
                "timestamp_utc": utc_now(), "roll_no": self.roll_no, "session_id": session_id,
                "event_id": event_id, "attempt_no": attempt_no, "payload": payload,
                "http_status": http_status, "receipt": receipt, "error": error,
            },
        )  # fmt: skip

    def agent_event(
        self, *, session_id: str | None, event_id: str | None, action: str, outcome: str,
        model_version: str | None, details: dict[str, Any],
    ) -> dict[str, Any]:  # fmt: skip
        return self._append(
            "agent_events.jsonl",
            {
                "timestamp_utc": utc_now(), "roll_no": self.roll_no, "session_id": session_id,
                "event_id": event_id, "action": action, "outcome": outcome,
                "model_version": model_version, "details": details,
            },
        )  # fmt: skip

    def evidence_receipt(
        self, *, payload: dict[str, Any], http_status: int | None, receipt: Any, error: str | None
    ) -> dict[str, Any]:
        return self._append(
            "agent_receipts.jsonl",
            {
                "timestamp_utc": utc_now(),
                "payload": payload,
                "http_status": http_status,
                "receipt": receipt,
                "error": error,
            },
        )

    def snapshot(self, session_id: str | None, label: str, raw: bytes) -> Path:
        folder = self.root / "snapshots" / _SAFE.sub("_", session_id or "offline")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{_SAFE.sub('_', label)}.json"
        if not path.exists():  # first snapshot for an event is the one the decision used
            path.write_bytes(raw)
        return path
