"""Instructor contract schemas shared by the API (Gate 5) and the agent (Gate 6).

The rules mirror the assignment README:
* direction is UP iff probability_up > 0.5, otherwise DOWN;
* probability_up is finite and within [0, 1];
* ABSTAINED has null direction and probability and one of four reason codes;
* hashes are lowercase SHA-256 hex; data_sha256 may be null only for an
  INVALID_DATA abstention;
* trained_through never exceeds as_of; drift_detected is a real boolean.
Unknown fields are rejected so a payload cannot drift from the contract.
"""

from __future__ import annotations

import math
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
IsoDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class Status(StrEnum):
    PREDICTED = "PREDICTED"
    ABSTAINED = "ABSTAINED"


class Direction(StrEnum):
    UP = "UP"
    DOWN = "DOWN"


class ReasonCode(StrEnum):
    OK = "OK"
    INVALID_DATA = "INVALID_DATA"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    DRIFT_UNSAFE = "DRIFT_UNSAFE"


class AgentState(StrEnum):
    """Agent states reported by /agent/status (documented in README)."""

    STARTING = "STARTING"
    NOT_CONFIGURED = "NOT_CONFIGURED"  # replay without a market API URL (plan 8.5)
    WAITING = "WAITING"
    PROCESSING = "PROCESSING"
    CLOSED = "CLOSED"
    FINISHED = "FINISHED"
    ERROR = "ERROR"


class AgentAction(StrEnum):
    """The README's agent action enum, also used for /agent/status last_action."""

    FETCH = "FETCH"
    VALIDATE = "VALIDATE"
    DRIFT_CHECK = "DRIFT_CHECK"
    RETRAIN_REQUESTED = "RETRAIN_REQUESTED"
    TRAIN = "TRAIN"
    QUALITY_CHECK = "QUALITY_CHECK"
    PROMOTE = "PROMOTE"
    REJECT = "REJECT"
    PREDICT = "PREDICT"
    SUBMIT = "SUBMIT"
    ABSTAIN = "ABSTAIN"
    ERROR = "ERROR"


def _valid_date(value: str, field: str) -> None:
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} is not a calendar date: {value}") from exc


class PredictionEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0"]
    roll_no: Annotated[str, Field(min_length=1)]
    session_id: str | None
    event_id: str | None
    symbol: Literal["NVDA"]
    as_of: IsoDate
    target_date: IsoDate | None
    status: Status
    direction: Direction | None
    probability_up: float | None
    model_version: str | None
    model_sha256: Sha256 | None
    trained_through: IsoDate | None
    data_sha256: Sha256 | None
    drift_detected: StrictBool
    reason_code: ReasonCode

    @model_validator(mode="after")
    def _rules(self) -> Self:
        _valid_date(self.as_of, "as_of")
        if self.target_date is not None:
            _valid_date(self.target_date, "target_date")
            if self.target_date <= self.as_of:
                raise ValueError("target_date must be after as_of")
        if self.trained_through is not None:
            _valid_date(self.trained_through, "trained_through")
            if self.trained_through > self.as_of:
                raise ValueError("trained_through must not exceed as_of")
        if self.status is Status.PREDICTED:
            p = self.probability_up
            if p is None or not math.isfinite(p) or not 0.0 <= p <= 1.0:
                raise ValueError("PREDICTED needs a finite probability_up in [0, 1]")
            expected = Direction.UP if p > 0.5 else Direction.DOWN
            if self.direction is not expected:
                raise ValueError(f"direction must be {expected} for probability_up={p}")
            if self.reason_code is not ReasonCode.OK:
                raise ValueError("PREDICTED requires reason_code OK")
            if None in (
                self.model_version,
                self.model_sha256,
                self.trained_through,
                self.data_sha256,
            ):
                raise ValueError(
                    "PREDICTED requires model_version, model_sha256, trained_through, data_sha256"
                )
        else:
            if self.direction is not None or self.probability_up is not None:
                raise ValueError("ABSTAINED requires direction and probability_up to be null")
            if self.reason_code is ReasonCode.OK:
                raise ValueError("ABSTAINED requires a non-OK reason_code")
            if self.data_sha256 is None and self.reason_code is not ReasonCode.INVALID_DATA:
                raise ValueError("data_sha256 may be null only for INVALID_DATA")
        return self


class AgentStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roll_no: str
    last_event_id: str | None = None
    state: AgentState | None = None
    last_action: AgentAction | None = None
    model_version: str | None = None
    drift_detected: StrictBool | None = None
    last_receipt_id: str | None = None
