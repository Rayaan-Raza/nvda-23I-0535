"""Canonical input snapshot hash (README reference algorithm).

JSON array of the received bars sorted by date (stable for duplicate dates),
recursively sorted keys, UTF-8, compact separators, no NaN:
json.dumps(bars, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_bytes(bars: list[dict[str, Any]]) -> bytes:
    ordered = sorted(bars, key=lambda b: str(b.get("date")))  # sorted() is stable
    text = json.dumps(
        ordered, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return text.encode("utf-8")


def data_sha256(bars: list[dict[str, Any]]) -> str | None:
    """Lowercase SHA-256 hex, or None when the snapshot cannot be serialized."""
    try:
        return hashlib.sha256(canonical_bytes(bars)).hexdigest()
    except (TypeError, ValueError):
        return None
