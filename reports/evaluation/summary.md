# Gate 3 evaluation summary (generated, do not edit)

Selected model (by walk-forward Brier, holdout unseen): **logreg**

| Model | CV mean Brier (±sd) | Holdout Brier | Holdout acc | Holdout bal. acc | Coverage | Skill vs rolling baseline |
|---|---|---|---|---|---|---|
| baseline_up_rate | 0.2509 (±0.0062) | 0.2455 | 0.5685 | 0.5000 | 1.00 | +0.0175 |
| logreg | 0.2487 (±0.0014) | 0.2463 | 0.5685 | 0.5000 | 1.00 | +0.0144 |
| hgb | 0.2621 (±0.0133) | 0.2608 | 0.5161 | 0.4787 | 1.00 | -0.0438 |
| instructor_rolling_baseline | 0.2517 (±0.0051) | 0.2499 | 0.5403 | 0.4887 | 1.00 | — |

Rows: 1238 labelled usable (670 UP / 568 DOWN); development 990, holdout 248 (2017-02-13 → 2018-02-06).
