"""Centralized, typed runtime configuration loaded from environment variables.

Design rules (see DECISIONS.md D-002 and D-008):

* The process environment is the only source of configuration. Compose
  passes it in from `.env`.
* `DATA_MODE=offline` must start with no instructor credentials at all.
* `DATA_MODE=replay` fails fast at startup when a required credential is
  missing. A misconfigured agent should not fail silently in the middle of a
  replay.
* Secrets are wrapped in `Secret`, so they never appear in `repr()`, `str()`,
  f-strings or log records by accident.
* Drift and quality-gate thresholds are intentionally NOT settings. They are
  frozen decision criteria and live in versioned source.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

_MASK: Final = "**********"

BARS_LIMIT_MIN: Final = 1
BARS_LIMIT_MAX: Final = 1500  # From the instructor contract: GET /v1/bars?limit=1..1500
VALID_LOG_LEVELS: Final = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class ConfigError(ValueError):
    """Raised when the runtime configuration is invalid or incomplete."""


class DataMode(StrEnum):
    OFFLINE = "offline"
    REPLAY = "replay"


class Secret:
    """Holds a secret string and keeps it out of every textual representation."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"Secret('{_MASK}')"

    def __str__(self) -> str:
        return _MASK

    def __format__(self, format_spec: str) -> str:
        return _MASK

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(self._value)


def _clean(env: Mapping[str, str], name: str) -> str | None:
    """Return the stripped value of `name`, or None when it is unset or blank."""
    raw = env.get(name)
    if raw is None:
        return None
    value = raw.strip()
    return value or None


def _parse_int(env: Mapping[str, str], name: str, default: int) -> int:
    value = _clean(env, name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {value!r}") from exc


def _parse_float(env: Mapping[str, str], name: str, default: float) -> float:
    value = _clean(env, name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {value!r}") from exc


@dataclass(frozen=True, slots=True)
class Settings:
    roll_no: str
    data_mode: DataMode
    dataset_path: Path
    market_api_url: str | None
    market_api_token: Secret | None
    session_id: str | None
    poll_seconds: float
    bars_limit: int
    evidence_path: Path
    slack_webhook_url: Secret | None
    log_level: str
    config_admin_token: Secret | None = None
    allow_runtime_api_url: bool = True

    @property
    def is_replay(self) -> bool:
        return self.data_mode is DataMode.REPLAY

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build settings from a mapping. Defaults to `os.environ`."""
        source: Mapping[str, str] = os.environ if env is None else env

        roll_no = _clean(source, "ROLL_NO")
        if roll_no is None or roll_no == "CHANGE_ME":
            raise ConfigError("ROLL_NO is required (string; leading zeroes are preserved)")

        mode_raw = (_clean(source, "DATA_MODE") or DataMode.OFFLINE.value).lower()
        try:
            data_mode = DataMode(mode_raw)
        except ValueError as exc:
            allowed = ", ".join(m.value for m in DataMode)
            raise ConfigError(f"DATA_MODE must be one of: {allowed}; got {mode_raw!r}") from exc

        market_api_url = _clean(source, "MARKET_API_URL")
        token_raw = _clean(source, "MARKET_API_TOKEN")
        session_id = _clean(source, "SESSION_ID")
        webhook_raw = _clean(source, "SLACK_WEBHOOK_URL")

        if market_api_url is not None:
            market_api_url = market_api_url.rstrip("/")
            if not market_api_url.startswith(("https://", "http://")):
                raise ConfigError("MARKET_API_URL must start with https:// or http://")
            if market_api_url.endswith("/v1"):
                raise ConfigError("MARKET_API_URL must not include the /v1 suffix")

        if data_mode is DataMode.REPLAY:
            # Report only the variable NAMES, never their values. MARKET_API_URL may be
            # empty: the agent then waits NOT_CONFIGURED until the URL window sets it
            # (owner plan 8.5, D-020).
            missing = [
                name
                for name, value in (
                    ("MARKET_API_TOKEN", token_raw),
                    ("SESSION_ID", session_id),
                )
                if value is None
            ]
            if missing:
                raise ConfigError(f"replay mode requires: {', '.join(missing)}")

        poll_seconds = _parse_float(source, "POLL_SECONDS", 5.0)
        if not poll_seconds > 0:
            raise ConfigError("POLL_SECONDS must be > 0")

        bars_limit = _parse_int(source, "BARS_LIMIT", 750)
        if not BARS_LIMIT_MIN <= bars_limit <= BARS_LIMIT_MAX:
            raise ConfigError(f"BARS_LIMIT must be within {BARS_LIMIT_MIN}..{BARS_LIMIT_MAX}")

        log_level = (_clean(source, "LOG_LEVEL") or "INFO").upper()
        if log_level not in VALID_LOG_LEVELS:
            raise ConfigError(f"LOG_LEVEL must be one of {sorted(VALID_LOG_LEVELS)}")

        return cls(
            roll_no=roll_no,
            data_mode=data_mode,
            dataset_path=Path(_clean(source, "DATASET_PATH") or "/data/nvda.csv"),
            market_api_url=market_api_url,
            market_api_token=Secret(token_raw) if token_raw else None,
            session_id=session_id,
            poll_seconds=poll_seconds,
            bars_limit=bars_limit,
            evidence_path=Path(_clean(source, "EVIDENCE_PATH") or "/evidence"),
            slack_webhook_url=Secret(webhook_raw) if webhook_raw else None,
            log_level=log_level,
            config_admin_token=Secret(admin_raw)
            if (admin_raw := _clean(source, "CONFIG_ADMIN_TOKEN"))
            else None,
            allow_runtime_api_url=(_clean(source, "ALLOW_RUNTIME_API_URL") or "true").lower()
            not in ("false", "0", "no"),
        )
