"""PSI drift, alert episodes, quality gate, promotion and rejection (Gate 7)."""

from __future__ import annotations

import ast
import inspect
import math

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyClassifier

from nvda_market_intelligence.features.build import FEATURE_COLUMNS
from nvda_market_intelligence.lifecycle import policy as P
from nvda_market_intelligence.lifecycle.drift import (
    DRIFT,
    INSUFFICIENT_WINDOW,
    INVALID_DATA,
    OK,
    DriftReport,
    EpisodeState,
    advance_episode,
    check_drift,
    psi,
)
from nvda_market_intelligence.lifecycle.registry import ModelRegistry, sha256_bytes
from nvda_market_intelligence.lifecycle.retrain import (
    BLOCKED,
    PROMOTED,
    REJECTED,
    quality_gate,
    retrain,
)
from nvda_market_intelligence.lifecycle.train import serialize
from nvda_market_intelligence.models.candidates import make_logreg
from nvda_market_intelligence.models.evaluate import make_dataset

pytestmark = pytest.mark.unit


# ---- PSI ----------------------------------------------------------------------------------
def test_psi_matches_hand_computation() -> None:
    ref = np.array([1.0, 2.0, 3.0, 4.0])
    cur = np.array([1.0, 1.0, 1.0, 4.0])
    # 2 bins split at the median 2.5: ref [0.5, 0.5], cur [0.75, 0.25]
    expected = (0.75 - 0.5) * math.log(0.75 / 0.5) + (0.25 - 0.5) * math.log(0.25 / 0.5)
    assert psi(ref, cur, bins=2) == pytest.approx(expected)


def test_psi_is_zero_for_identical_and_uses_epsilon_for_empty_bins() -> None:
    x = np.random.default_rng(0).normal(size=500)
    assert psi(x, x) == pytest.approx(0.0, abs=1e-12)
    assert math.isfinite(psi(x, np.full(60, 100.0)))


def _shifted(bars: pd.DataFrame, factor: float) -> pd.DataFrame:
    """Blow up the last 70 sessions' moves and ranges (a volatility regime change)."""
    out = bars.copy()
    n = len(out)
    rng = np.random.default_rng(9)
    close = out["close"].to_numpy().copy()
    for i in range(n - 70, n):
        close[i] = close[i - 1] * math.exp(rng.normal(0, 0.02 * factor))
    out["close"] = close
    out["open"] = np.r_[close[0], close[:-1]]
    out["high"] = np.maximum(out["open"], out["close"]) * (1 + 0.01 * factor)
    out["low"] = np.minimum(out["open"], out["close"]) * (1 - 0.01 * factor)
    out.loc[n - 70 :, "volume"] = (out["volume"].iloc[n - 70 :] * factor * 3).astype("int64")
    return out


def test_controlled_shift_fires_and_no_shift_stays_quiet(make_bars) -> None:
    bars = make_bars(400, seed=1)
    quiet = check_drift(bars)
    assert quiet.status == OK
    loud = check_drift(_shifted(bars, 6.0))
    assert loud.status == DRIFT
    assert len(loud.drifted_features) >= P.MIN_FEATURES_DRIFTED
    assert loud.n_reference == P.REFERENCE_WINDOW and loud.n_current == P.CURRENT_WINDOW


def test_insufficient_window_reports_no_statistic(make_bars) -> None:
    r = check_drift(make_bars(200, seed=1))
    assert r.status == INSUFFICIENT_WINDOW and r.psi == {}


def test_invalid_data_is_not_drift(make_bars) -> None:
    bars = make_bars(400, seed=1)
    bars.loc[len(bars) - 1, "high"] = -1.0
    assert check_drift(bars).status == INVALID_DATA


# ---- episodes -----------------------------------------------------------------------------
D, Q = DriftReport(DRIFT), DriftReport(OK)


def test_one_retrain_request_per_confirmed_episode() -> None:
    ep = EpisodeState()
    assert advance_episode(ep, D, "e1") == (False, False)  # needs confirmation
    assert advance_episode(ep, D, "e2") == (True, True)
    assert ep.episode_id == "ep-e2" and ep.state == "RETRAIN_REQUESTED"
    assert advance_episode(ep, D, "e3") == (False, False)  # same episode, no duplicate
    ep.state = "REJECTED"
    assert advance_episode(ep, D, "e4") == (False, False)
    assert advance_episode(ep, Q, "e5") == (False, False)
    assert ep.state == "RESOLVED"
    advance_episode(ep, D, "e6")
    assert advance_episode(ep, D, "e7") == (True, True)  # re-crossing opens a new episode
    assert ep.episode_id == "ep-e7"


def test_blocked_episode_retries_automatically_and_invalid_is_ignored() -> None:
    ep = EpisodeState(consecutive=2, episode_id="ep-x", state="BLOCKED_INSUFFICIENT_LABELS")
    assert advance_episode(ep, D, "e9") == (False, True)
    assert advance_episode(ep, DriftReport(INVALID_DATA), "e10") == (False, False)
    assert ep.consecutive == 3


# ---- quality gate and promotion -------------------------------------------------------------
def test_quality_gate_rules() -> None:
    y = np.array([0, 1] * 30)
    good = np.where(y == 1, 0.7, 0.3)
    bad = np.full(60, 0.5)
    assert quality_gate(y, good, bad)[0] is True
    ok, reasons, _ = quality_gate(y, bad, good)
    assert not ok and "Brier" in reasons[0]
    assert quality_gate(y, np.full(60, np.nan), bad)[0] is False
    almost = good.copy()
    assert quality_gate(y, almost, good)[0] is False  # equal Brier is not an improvement


def _registry_with(tmp_path, model, trained_through="2000-01-01") -> ModelRegistry:
    reg = ModelRegistry(tmp_path / "models")
    art = serialize(model)
    reg.register(
        "nvda-v1",
        art,
        {
            "model_version": "nvda-v1",
            "model_sha256": sha256_bytes(art),
            "trained_through": trained_through,
            "feature_columns": list(FEATURE_COLUMNS),
            "model": {"model_family": "logreg", "C": 1e-2},
        },
    )
    reg.activate("nvda-v1", reason="test")
    return reg


def test_passing_candidate_is_promoted_and_served(tmp_path, make_bars) -> None:
    bars = make_bars(400, seed=4)
    data = make_dataset(bars)
    # A deliberately poor incumbent: fitted to the INVERTED labels of every row.
    X, y = data[list(FEATURE_COLUMNS)].to_numpy(), data["y"].to_numpy()
    bad = make_logreg(10.0).fit(X, 1 - y)
    reg = _registry_with(tmp_path, bad)
    as_of = str(bars["date"].iloc[-1])
    result = retrain(bars, reg, reg.load_active(), as_of=as_of)
    assert result.outcome == PROMOTED, result.reasons
    assert reg.active_version() == "nvda-v2"
    m = reg.manifest("nvda-v2")
    assert m["trained_through"] <= as_of
    assert m["policy_sha256"] == P.policy_sha256()
    # The last training label is the first eval row's own close; every eval TARGET is later.
    assert m["training"]["eval_window"][0] >= m["trained_through"]
    assert reg.load("nvda-v2").model is not None


def test_failing_candidate_is_rejected_and_incumbent_keeps_serving(tmp_path, make_bars) -> None:
    bars = make_bars(400, seed=4)
    data = make_dataset(bars)
    # A strong incumbent: fitted on every row, evaluation window included.
    strong = make_logreg(1e-2).fit(data[list(FEATURE_COLUMNS)].to_numpy(), data["y"].to_numpy())
    reg = _registry_with(tmp_path, strong)
    result = retrain(bars, reg, reg.load_active(), as_of=str(bars["date"].iloc[-1]))
    assert result.outcome == REJECTED
    assert reg.active_version() == "nvda-v1"
    assert "nvda-v2" in reg.list_versions()  # rejected candidates stay as immutable evidence


def test_insufficient_labels_block_retraining(tmp_path, make_bars) -> None:
    bars = make_bars(250, seed=4)
    reg = _registry_with(tmp_path, DummyClassifier().fit([[0]], [1]))
    result = retrain(bars, reg, None, as_of=str(bars["date"].iloc[-1]))
    assert result.outcome == BLOCKED
    assert reg.list_versions() == ["nvda-v1"]


def test_policy_is_frozen_in_source() -> None:
    tree = ast.parse(inspect.getsource(P))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "environ" not in attrs and "getenv" not in attrs and "os" not in names
    assert P.policy_sha256() == P.policy_sha256()
    assert len(P.policy_sha256()) == 64
