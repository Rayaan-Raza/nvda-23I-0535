"""Leakage-safe chronological evaluation (DECISIONS.md D-013).

Protocol:

1. Build causal features and next-session labels from the bars of one ticker.
   Warm-up rows (incomplete features) and the final unlabeled row are removed.
2. Split chronologically. The last `holdout_frac` of labelled rows is the
   **final holdout**. Model selection never sees it.
3. On the earlier "development" rows, run expanding-window walk-forward
   validation. Fold k trains on rows [0, s_k) and tests on [s_k, s_{k+1}).
   Rows are never shuffled. Every training label has matured, meaning its
   label date is at or before the first test date.
4. logreg's regularization C is chosen from a fixed grid by mean fold Brier on
   the same development folds. The tuned logreg's CV score is therefore
   slightly optimistic, which is why step 5 exists. Then select the supervised
   model with the lowest mean fold Brier; ties go to the simpler model (logreg).
5. Only then fit every candidate on all development rows, and report it once
   on the holdout against the instructor's rolling baseline.

All preprocessing lives inside scikit-learn Pipelines, so it is refitted per
fold on training rows only.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Final

import numpy as np
import pandas as pd

from nvda_market_intelligence.features.build import (
    FEATURE_COLUMNS,
    FEATURE_SCHEMA_VERSION,
    build_features,
    feature_schema_hash,
)
from nvda_market_intelligence.features.labels import label_dates, make_labels
from nvda_market_intelligence.models.candidates import (
    CANDIDATES,
    LOGREG_C_GRID,
    SUPERVISED,
    make_logreg,
)
from nvda_market_intelligence.models.metrics import (
    calibration_table,
    classification_metrics,
    rolling_up_rate_baseline,
    skill_vs_baseline,
)

log = logging.getLogger("nvda.models.evaluate")

HOLDOUT_FRAC: Final = 0.20
N_FOLDS: Final = 5
MIN_TRAIN: Final = 250
SELECTION_PREFERENCE: Final = ("logreg", "hgb")  # simpler model first, used for ties


@dataclass(frozen=True, slots=True)
class Fold:
    index: int
    train: np.ndarray  # positional indices into the labelled dataset
    test: np.ndarray


def make_dataset(bars: pd.DataFrame) -> pd.DataFrame:
    """Return `date`, features, `y` and `label_date` for rows usable in supervised fitting."""
    feats = build_features(bars)
    frame = feats.assign(
        close=bars["close"].to_numpy(),
        y=make_labels(bars["close"].reset_index(drop=True)).to_numpy(),
        label_date=label_dates(feats["date"]).to_numpy(),
    )
    usable = frame[list(FEATURE_COLUMNS)].notna().all(axis=1) & frame["y"].notna()
    out = frame.loc[usable].reset_index(drop=True)
    out["y"] = out["y"].astype("int64")
    return out


def chronological_split(
    n: int, holdout_frac: float = HOLDOUT_FRAC
) -> tuple[np.ndarray, np.ndarray]:
    if not 0 < holdout_frac < 1:
        raise ValueError("holdout_frac must be in (0, 1)")
    n_holdout = round(n * holdout_frac)
    cut = n - n_holdout
    return np.arange(cut), np.arange(cut, n)


def walk_forward_folds(
    n_dev: int, n_folds: int = N_FOLDS, min_train: int = MIN_TRAIN
) -> list[Fold]:
    """Expanding-window folds over the development rows. Test blocks are contiguous and disjoint."""
    if n_dev < min_train + n_folds:
        raise ValueError(f"need > {min_train + n_folds} development rows, got {n_dev}")
    boundaries = np.linspace(min_train, n_dev, n_folds + 1).round().astype(int)
    folds = []
    for k in range(n_folds):
        start, stop = boundaries[k], boundaries[k + 1]
        folds.append(Fold(index=k, train=np.arange(0, start), test=np.arange(start, stop)))
    return folds


def _fit_predict(factory: Callable[[], Any], X_tr, y_tr, X_te) -> np.ndarray:
    model = factory()
    model.fit(X_tr, y_tr)
    return model.predict_proba(X_te)[:, 1]


def tune_logreg_c(
    X: np.ndarray,
    y: np.ndarray,
    folds: list[Fold],
    grid: tuple[float, ...] = LOGREG_C_GRID,
) -> tuple[float, dict[str, float]]:
    """Pick C by mean walk-forward Brier. Ties go to the stronger regularization (smaller C)."""
    scores: dict[str, float] = {}
    for c in grid:
        briers = []
        for fold in folds:
            p = _fit_predict(partial(make_logreg, C=c), X[fold.train], y[fold.train], X[fold.test])
            briers.append(float(np.mean((p - y[fold.test]) ** 2)))
        scores[repr(c)] = float(np.mean(briers))
    best = min(grid, key=lambda c: (round(scores[repr(c)], 10), c))
    return best, scores


def _date_range(data: pd.DataFrame, idx: np.ndarray) -> list[str]:
    return [str(data["date"].iloc[idx[0]]), str(data["date"].iloc[idx[-1]])]


def _assert_causal(data: pd.DataFrame, train: np.ndarray, test: np.ndarray) -> str:
    """Every training label must be observable by the first test session's close."""
    max_label_date = str(data["label_date"].iloc[train].max())
    first_test = str(data["date"].iloc[test[0]])
    if not max_label_date <= first_test:
        raise AssertionError(f"leakage: train label date {max_label_date} > test {first_test}")
    return max_label_date


def select_model(cv_summary: dict[str, dict[str, Any]]) -> str:
    best = min(
        SUPERVISED, key=lambda n: (cv_summary[n]["mean_brier"], SELECTION_PREFERENCE.index(n))
    )
    return best


def run_evaluation(
    bars: pd.DataFrame,
    *,
    holdout_frac: float = HOLDOUT_FRAC,
    n_folds: int = N_FOLDS,
    min_train: int = MIN_TRAIN,
) -> dict[str, Any]:
    data = make_dataset(bars)
    X = data[list(FEATURE_COLUMNS)].to_numpy()
    y = data["y"].to_numpy()
    # The instructor's baseline uses ALL matured labels before each row, so it
    # is computed on the full labelled series (warm-up rows included).
    full_y = make_labels(bars["close"].reset_index(drop=True))
    full_baseline = rolling_up_rate_baseline(full_y)
    baseline_by_date = dict(zip(bars["date"].astype(str), full_baseline, strict=True))
    data_baseline = data["date"].map(baseline_by_date).to_numpy(dtype=float)

    dev_idx, hold_idx = chronological_split(len(data), holdout_frac)
    folds = walk_forward_folds(len(dev_idx), n_folds, min_train)
    best_c, c_scores = tune_logreg_c(X, y, folds)  # folds index development rows only
    factories: dict[str, Callable[[], Any]] = {
        **CANDIDATES,
        "logreg": partial(make_logreg, C=best_c),
    }

    # ---- walk-forward validation on development rows only ----------------------
    fold_reports: list[dict[str, Any]] = []
    oof: dict[str, list[np.ndarray]] = {name: [] for name in CANDIDATES}
    oof_idx: list[np.ndarray] = []
    for fold in folds:
        max_label = _assert_causal(data, fold.train, fold.test)
        entry: dict[str, Any] = {
            "fold": fold.index,
            "train_rows": len(fold.train),
            "test_rows": len(fold.test),
            "train_dates": _date_range(data, fold.train),
            "test_dates": _date_range(data, fold.test),
            "max_train_label_date": max_label,
            "metrics": {},
        }
        for name in CANDIDATES:
            p = _fit_predict(factories[name], X[fold.train], y[fold.train], X[fold.test])
            oof[name].append(p)
            entry["metrics"][name] = classification_metrics(y[fold.test], p)
        entry["metrics"]["instructor_rolling_baseline"] = classification_metrics(
            y[fold.test], data_baseline[fold.test]
        )
        oof_idx.append(fold.test)
        fold_reports.append(entry)

    oof_rows = np.concatenate(oof_idx)
    cv_summary: dict[str, dict[str, Any]] = {}
    for name in [*CANDIDATES, "instructor_rolling_baseline"]:
        briers = [f["metrics"][name]["brier"] for f in fold_reports]
        preds = data_baseline[oof_rows] if name not in oof else np.concatenate(oof[name])
        pooled = classification_metrics(y[oof_rows], preds)
        cv_summary[name] = {
            "mean_brier": float(np.mean(briers)),
            "std_brier": float(np.std(briers, ddof=1)),
            "fold_briers": briers,
            "pooled": pooled,
        }
    selected = select_model(cv_summary)

    # ---- final holdout: touched once, after selection --------------------------
    hold_report: dict[str, Any] = {
        "rows": len(hold_idx),
        "dates": _date_range(data, hold_idx),
        "train_rows": len(dev_idx),
        "train_dates": _date_range(data, dev_idx),
        "max_train_label_date": _assert_causal(data, dev_idx, hold_idx),
        "metrics": {},
    }
    hold_preds: dict[str, np.ndarray] = {}
    for name in CANDIDATES:
        hold_preds[name] = _fit_predict(factories[name], X[dev_idx], y[dev_idx], X[hold_idx])
        hold_report["metrics"][name] = classification_metrics(y[hold_idx], hold_preds[name])
    hold_preds["instructor_rolling_baseline"] = data_baseline[hold_idx]
    hold_report["metrics"]["instructor_rolling_baseline"] = classification_metrics(
        y[hold_idx], hold_preds["instructor_rolling_baseline"]
    )
    base_brier = hold_report["metrics"]["instructor_rolling_baseline"]["brier"]
    hold_report["skill_vs_instructor_baseline"] = {
        name: skill_vs_baseline(hold_report["metrics"][name]["brier"], base_brier)
        for name in CANDIDATES
    }
    hold_report["calibration_selected"] = calibration_table(y[hold_idx], hold_preds[selected])

    # Interpretability: logistic-regression coefficients on standardized features.
    lr = factories["logreg"]()
    lr.fit(X[dev_idx], y[dev_idx])
    coefs = dict(
        zip(FEATURE_COLUMNS, lr.named_steps["clf"].coef_[0].round(4).tolist(), strict=True)
    )

    return {
        "protocol": {
            "split": "chronological; no shuffling",
            "holdout_frac": holdout_frac,
            "walk_forward": "expanding window",
            "n_folds": n_folds,
            "min_train_rows": min_train,
            "selection_metric": "mean walk-forward Brier (lower is better); ties -> logreg",
            "logreg_c_grid": list(LOGREG_C_GRID),
            "logreg_c_cv_mean_brier": c_scores,
            "logreg_selected_c": best_c,
            "caveat": "tuned-logreg CV score is optimistic (C chosen on the same folds); "
            "the untouched holdout is the unbiased estimate",
            "holdout_used_for_selection": False,
            "preprocessing": "sklearn Pipeline fitted per fold on training rows only",
        },
        "data": {
            "bars": len(bars),
            "bar_dates": [str(bars["date"].iloc[0]), str(bars["date"].iloc[-1])],
            "labelled_usable_rows": len(data),
            "excluded_warmup_rows": int(len(bars) - 1 - len(data)),
            "excluded_unlabeled_final_row": 1,
            "up_labels": int(y.sum()),
            "down_labels": int(len(y) - y.sum()),
            "development_rows": len(dev_idx),
            "holdout_rows": len(hold_idx),
        },
        "features": {
            "schema_version": FEATURE_SCHEMA_VERSION,
            "schema_sha256": feature_schema_hash(),
            "columns": list(FEATURE_COLUMNS),
        },
        "folds": fold_reports,
        "cv_summary": cv_summary,
        "selected_model": selected,
        "holdout": hold_report,
        "logreg_coefficients_standardized": coefs,
    }


def summary_markdown(report: dict[str, Any]) -> str:
    cv, hold = report["cv_summary"], report["holdout"]["metrics"]
    skill = report["holdout"]["skill_vs_instructor_baseline"]

    def fmt(v: Any) -> str:
        return "n/a" if v is None else f"{v:.4f}"

    lines = [
        "# Gate 3 evaluation summary (generated, do not edit)",
        "",
        f"Selected model (by walk-forward Brier, holdout unseen): **{report['selected_model']}**",
        "",
        "| Model | CV mean Brier (±sd) | Holdout Brier | Holdout acc | Holdout bal. acc | "
        "Coverage | Skill vs rolling baseline |",
        "|---|---|---|---|---|---|---|",
    ]
    for name in [*CANDIDATES, "instructor_rolling_baseline"]:
        h = hold[name]
        sk = skill.get(name, {}).get("brier_skill")
        lines.append(
            f"| {name} | {cv[name]['mean_brier']:.4f} (±{cv[name]['std_brier']:.4f}) | "
            f"{h['brier']:.4f} | {h['accuracy']:.4f} | {fmt(h['balanced_accuracy'])} | "
            f"{h['coverage']:.2f} | {'—' if sk is None else f'{sk:+.4f}'} |"
        )
    d = report["data"]
    lines += [
        "",
        f"Rows: {d['labelled_usable_rows']} labelled usable ({d['up_labels']} UP / "
        f"{d['down_labels']} DOWN); development {d['development_rows']}, holdout "
        f"{d['holdout_rows']} ({report['holdout']['dates'][0]} → {report['holdout']['dates'][1]}).",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chronological evaluation of candidate models")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--metrics", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    bars = pd.read_csv(args.data, dtype={"date": str})
    report = run_evaluation(bars)
    selected = report["selected_model"]
    hold = report["holdout"]["metrics"]
    metrics = {
        "selected_model": selected,
        "cv_mean_brier": {k: round(v["mean_brier"], 6) for k, v in report["cv_summary"].items()},
        "holdout_brier": {k: round(v["brier"], 6) for k, v in hold.items()},
        "holdout_accuracy": {k: round(v["accuracy"], 6) for k, v in hold.items()},
    }
    for path, text in (
        (args.report, json.dumps(report, indent=2) + "\n"),
        (args.metrics, json.dumps(metrics, indent=2) + "\n"),
        (args.summary, summary_markdown(report)),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    log.info("selected=%s holdout_brier=%s", selected, metrics["holdout_brier"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
