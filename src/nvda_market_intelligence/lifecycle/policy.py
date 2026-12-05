"""Frozen drift and quality-gate policy (D-018, plan 5.2-5.4).

These thresholds are fixed in source and deliberately NOT read from the
environment: replay cannot change them. Their hash goes into every candidate
manifest and DRIFT_CHECK record so evidence shows which policy was in force.
"""

from __future__ import annotations

import hashlib
import json
from typing import Final

POLICY_VERSION: Final = "nvda-policy/1.0"

# ---- input drift (PSI) ---------------------------------------------------------------
MONITORED_FEATURES: Final[tuple[str, ...]] = ("ret_1", "vol_20", "range_pct", "rel_volume_20")
PSI_BINS: Final = 10
PSI_EPS: Final = 1e-4
PSI_THRESHOLD: Final = 0.25
MIN_FEATURES_DRIFTED: Final = 2
CURRENT_WINDOW: Final = 60
REFERENCE_WINDOW: Final = 250
CONFIRM_EVENTS: Final = 2

# ---- candidate quality gate ------------------------------------------------------------
MIN_TRAIN_ROWS: Final = 250
EVAL_WINDOW: Final = 60
MIN_BRIER_IMPROVEMENT: Final = 0.001
MAX_BALANCED_ACC_DROP: Final = 0.05


def policy_dict() -> dict[str, object]:
    return {
        "version": POLICY_VERSION,
        "monitored_features": list(MONITORED_FEATURES),
        "psi_bins": PSI_BINS,
        "psi_eps": PSI_EPS,
        "psi_threshold": PSI_THRESHOLD,
        "min_features_drifted": MIN_FEATURES_DRIFTED,
        "current_window": CURRENT_WINDOW,
        "reference_window": REFERENCE_WINDOW,
        "confirm_events": CONFIRM_EVENTS,
        "min_train_rows": MIN_TRAIN_ROWS,
        "eval_window": EVAL_WINDOW,
        "min_brier_improvement": MIN_BRIER_IMPROVEMENT,
        "max_balanced_acc_drop": MAX_BALANCED_ACC_DROP,
    }


def policy_sha256() -> str:
    return hashlib.sha256(json.dumps(policy_dict(), sort_keys=True).encode()).hexdigest()
