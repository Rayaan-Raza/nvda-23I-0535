"""PSI input-drift monitor and alert episodes (D-018).

Invalid data is reported as INVALID_DATA and never counted as drift. With fewer
rows than the windows need the status is INSUFFICIENT_WINDOW: no statistic is
invented.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from nvda_market_intelligence.data.validate import validate_bars
from nvda_market_intelligence.features.build import build_features
from nvda_market_intelligence.lifecycle import policy as P

OK, DRIFT, INSUFFICIENT_WINDOW, INVALID_DATA = "OK", "DRIFT", "INSUFFICIENT_WINDOW", "INVALID_DATA"


def psi(reference: np.ndarray, current: np.ndarray, bins: int = P.PSI_BINS) -> float:
    """Population stability index with quantile bins from the reference sample."""
    ref = np.asarray(reference, dtype=float)
    cur = np.asarray(current, dtype=float)
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)[1:-1]))
    ref_counts = np.bincount(np.searchsorted(edges, ref, side="right"), minlength=len(edges) + 1)
    cur_counts = np.bincount(np.searchsorted(edges, cur, side="right"), minlength=len(edges) + 1)
    r = np.maximum(ref_counts / ref.size, P.PSI_EPS)
    c = np.maximum(cur_counts / cur.size, P.PSI_EPS)
    return float(np.sum((c - r) * np.log(c / r)))


@dataclass(frozen=True)
class DriftReport:
    status: str
    psi: dict[str, float] = field(default_factory=dict)
    drifted_features: tuple[str, ...] = ()
    n_reference: int = 0
    n_current: int = 0
    policy_sha256: str = field(default_factory=P.policy_sha256)

    @property
    def drift(self) -> bool:
        return self.status == DRIFT

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["drifted_features"] = list(self.drifted_features)
        d["threshold"] = P.PSI_THRESHOLD
        return d


def check_drift(bars: pd.DataFrame) -> DriftReport:
    report = validate_bars(bars)
    if not report.ok:
        return DriftReport(INVALID_DATA)
    feats = build_features(bars.reset_index(drop=True))
    rows = feats.loc[feats[list(P.MONITORED_FEATURES)].notna().all(axis=1)]
    need = P.REFERENCE_WINDOW + P.CURRENT_WINDOW
    if len(rows) < need:
        return DriftReport(INSUFFICIENT_WINDOW, n_reference=max(0, len(rows) - P.CURRENT_WINDOW))
    window = rows.iloc[-need:]
    ref, cur = window.iloc[: P.REFERENCE_WINDOW], window.iloc[P.REFERENCE_WINDOW :]
    scores = {f: round(psi(ref[f].to_numpy(), cur[f].to_numpy()), 6) for f in P.MONITORED_FEATURES}
    drifted = tuple(f for f, v in scores.items() if v >= P.PSI_THRESHOLD)
    status = DRIFT if len(drifted) >= P.MIN_FEATURES_DRIFTED else OK
    return DriftReport(status, scores, drifted, len(ref), len(cur))


# ---- alert episodes ----------------------------------------------------------------------
EPISODE_OPEN_STATES = ("RETRAIN_REQUESTED", "BLOCKED_INSUFFICIENT_LABELS")


@dataclass
class EpisodeState:
    consecutive: int = 0
    episode_id: str | None = None
    state: str | None = None  # RETRAIN_REQUESTED, BLOCKED_..., PROMOTED, REJECTED, RESOLVED

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> EpisodeState:
        return cls(**raw) if raw else cls()


def advance_episode(ep: EpisodeState, report: DriftReport, event_id: str) -> tuple[bool, bool]:
    """Update the episode for one valid event.

    Returns (new_episode, should_retrain). A new episode opens only when drift is
    confirmed on CONFIRM_EVENTS consecutive events and no episode is active; a
    blocked episode asks for retraining again on every later event.
    """
    if report.status in (INVALID_DATA, INSUFFICIENT_WINDOW):
        return False, False  # neither evidence of drift nor of its absence
    if not report.drift:
        ep.consecutive = 0
        if ep.episode_id is not None and ep.state != "RESOLVED":
            ep.state = "RESOLVED"
        return False, False
    ep.consecutive += 1
    active = ep.episode_id is not None and ep.state != "RESOLVED"
    if not active and ep.consecutive >= P.CONFIRM_EVENTS:
        ep.episode_id, ep.state = f"ep-{event_id}", "RETRAIN_REQUESTED"
        return True, True
    return False, active and ep.state == "BLOCKED_INSUFFICIENT_LABELS"
