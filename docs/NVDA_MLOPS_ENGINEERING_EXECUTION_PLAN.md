# NVDA Market Intelligence — MLOps Engineering Execution Plan

**Purpose:** Turn the instructor's *NVDA Market Intelligence, Student pack v2.0* into an implementable, testable engineering plan while preserving every mandatory contract requirement.  
**Assessment constraints:** Four-hour individual build; 100 marks plus up to 5 Kubernetes bonus marks; Docker Compose is the required deployment; later instructor-controlled replay; source, thresholds and quality criteria freeze at the end of the four-hour window.  
**Stock:** NVIDIA (NVDA) only.  
**Prediction:** Probability that the next trading session closes above the current session's close.  
**Status:** Planning document only. No code has been merged or deployed by this document.

---

## 0. How to use this plan

This document separates three types of statements:

1. **Assignment requirements** — requirements stated in the supplied README/student pack. These are not optional unless the instructor explicitly approves a substitution.
2. **Recommended engineering decisions** — concrete defaults proposed to fill gaps the assignment leaves to the student. They are designed for a small CPU-only dataset, a four-hour build window, repeatable evidence and a one-week deployment.
3. **Questions / assumptions to confirm** — points where the contract, infrastructure or your account details are not enough to make a safe final decision. The plan can proceed using the proposed defaults, but these should be resolved before the relevant gate is approved.

### Human-in-the-loop rule

**Do not move from one gate to the next until the review for the current gate is complete and explicitly approved.** The automated pipeline may report a gate as passed, but the human review is still required. A failed gate must stop the sequence. Show the failure, evidence, likely root cause and ranked alternatives; do not silently weaken a test, disable a check, change a threshold, or move on.

Use these review responses:

- `APPROVE GATE <N>` — proceed using the reviewed design and evidence.
- `REJECT GATE <N>: <reason>` — stop and fix the issue or choose an alternative.
- `APPROVE WITH DEVIATION: <description>` — proceed only after recording why the deviation is safe and how it affects marks or reproducibility.

For each review, show: changed files, a concise diff summary, commands run, test results, data/model hashes where relevant, service state, logs, security findings, known limitations and the exact decision being requested.

### Non-negotiable working rules

- One task per branch and one pull request per task. Do not combine unrelated work to save time.
- No PR merges before the relevant gate has both passing automated checks and human approval.
- Preserve the commit history. Prefer a normal merge commit (not squash) so incremental task commits remain visible, unless the repository's rules force a different strategy.
- **Do not add AI co-author trailers.** In particular, do not add `Co-authored-by:` lines naming an AI assistant. Commits must use the real Git identity configured by the repository owner; never impersonate the user or invent their email.
- Do not commit `.env`, API tokens, Slack webhooks, cloud private keys, GitHub tokens, personal information or other secrets.
- Do not use future market observations, external stock-data APIs or public replay outcomes during graded replay.
- Keep the original instructor CSV immutable. Create new, versioned, derived datasets rather than editing the source file.
- Do not fabricate AI prompts, responses, tests, model metrics, alerts or receipts. Log only what actually happened.
- Do not submit hidden model chain-of-thought. The assignment asks for prompts and responses or transcript references, not private reasoning.
- Keep the mandatory Docker Compose deployment as the primary deliverable. Kubernetes is an additional bonus, not a replacement.

---

## 1. Executive recommendation

Build **one small, portable Python service stack** with two application processes and supporting services:

- `api`: FastAPI local inspection API on container port 8000.
- `agent`: unattended event poller, prediction submitter, drift monitor and retraining orchestrator. It starts automatically in replay mode.
- `postgres`: durable state and MLflow metadata.
- `mlflow`: experiment tracking and model artifact access.
- `prometheus`: real metrics scraping.
- `grafana`: operational dashboards.
- `alertmanager`: alert routing to Slack.

Use Docker Compose with named volumes and explicit health checks. Keep the service CPU-friendly. Use scikit-learn and a small set of interpretable engineered features. Use a local contract mock for development; never call the instructor's central API until the later replay session and never call it from offline mode.

### Hosting recommendation

**Primary free-hosting option:** an Oracle Cloud Infrastructure (OCI) Always Free Ampere A1 VM, if an account and capacity are available in the selected home region. Oracle's current Always Free documentation describes up to **2 OCPUs and 12 GB RAM** for the Always Free A1 allocation. That is a materially better fit for this small Compose stack than free serverless or sleep-on-idle web services. A1 is ARM64, so all application images and pinned Python dependencies must be tested for ARM64 before deployment. OCI documents that Always Free instance provisioning can fail temporarily with an out-of-host-capacity condition.

**Fallback with exactly zero hosting spend:** run the same Compose project on the Windows laptop using Docker Desktop for the one-week period, with sleep/hibernate disabled, the machine powered and internet available. The assignment says the student machine does not need a public inbound connection: the agent initiates outbound HTTPS polling and submission. Keep inspection endpoints private and use localhost/SSH tunnelling where possible.

**Budget fallback if OCI is unavailable:** use a small paid VM for one week with a spending cap and delete it after the replay. This is more reliable than trying to force the whole stack onto a free serverless tier. Get explicit approval before creating any paid resource.

### Vercel + Render decision

- **Vercel:** not suitable for the agent process. Vercel Functions handle individual invocations and have maximum execution durations; they are not a continuously running Docker Compose host. Vercel is unnecessary because the assignment explicitly says not to spend time on a customer UI.
- **Render Free:** not suitable for the complete unattended stack. Render says free web services spin down after 15 minutes without inbound traffic; they have ephemeral filesystems, do not support persistent disks, and cannot run background workers or cron jobs on the free compute plan. Your agent must poll the instructor API even when no one opens a browser. A sleeping web service with ephemeral local storage is therefore a poor fit.
- **Render paid:** could host a web service, worker and persistent disk, but the cost is no longer zero and each component has its own resource/cost implications. Use it only if a small paid budget is approved and a VM is not practical.
- **Koyeb Free:** unsuitable for this full stack: its free web instance has very small CPU/RAM, scales to zero after inactivity, cannot be a worker service and cannot use persistent volumes.
- **Google Cloud Free Tier e2-micro:** useful for a very small test service, but the free VM is only an e2-micro in specified US regions and has a small resource envelope; it is not my first choice for running Postgres, MLflow, Prometheus, Grafana, Alertmanager, API and agent together. New-user trial credits may support a larger temporary VM, but that is a credit-funded deployment rather than an always-free guarantee. Set billing alerts and delete all resources if using trial credits.

**No public inbound service is required for replay according to the assignment.** The agent calls the instructor API over outbound HTTPS. Do not publicly expose Prometheus, Grafana, Postgres, MLflow or the local student API unless the instructor explicitly asks for that. Prefer SSH access and local port forwarding.

---

## 2. Assignment requirements translated into implementation work

### 2.1 Business and model objective

At the close of session `t`, estimate:

\[
P( Close_{t+1} > Close_t \mid \text{information available through session } t )
\]

Label definition:

```python
# Sort bars in ascending session date first.
next_close = close.shift(-1)
y_t = pd.Series(pd.NA, index=close.index, dtype="Int64")
known = next_close.notna()
y_t.loc[known] = (next_close.loc[known] > close.loc[known]).astype("int64")
```

- `UP = 1` only when the next valid session's close is strictly greater.
- `DOWN = 0` when the next close is less than or equal to the current close. Ties are DOWN.
- The final visible row has no next-session outcome and must remain unlabeled.
- Direction is UP if `probability_up > 0.5`; otherwise DOWN.
- `probability_up` is a finite probability in `[0, 1]`, not a percentage or price forecast.
- This is a simulated research service, not an order-execution system or investment advice product.

### 2.2 Required technologies and deliverables

| Area | Required behaviour | Implementation decision |
|---|---|---|
| Git/GitHub | Initial plan, meaningful incremental commits, traceable final commit | Protected `main`; one focused branch and PR per task; PR checks; human approval; final SHA recorded outside the commit |
| ML | Genuine CPU supervised model; time-correct evaluation; probabilities | scikit-learn; logistic regression baseline plus one challenger; walk-forward/chronological evaluation; Brier score and classification metrics |
| DVC | Initial and changed data snapshots; hashes; reproducible retrieval | DVC-track raw/clean snapshots; persistent local remote on the VM plus packaged cache or accessible remote for evaluator |
| MLflow | Initial and subsequent real runs; params, metrics, data version, artifacts; deployed-model identity | MLflow tracking server with Postgres backend and persistent artifact volume; record run ID in manifest and promotion trace |
| REST API | Required five local endpoints | FastAPI; health/readiness/status; model loaded from promoted model pointer; Prometheus exposition |
| Docker/Compose | One-command build/start; networking, configuration, persistence | Compose with health checks, named volumes, restart policy, internal network and `.env.example` |
| GitHub Actions | Tests + image build on push; versioned GHCR/Docker Hub publication | PR CI; push image to GHCR on approved `main`/release; multi-architecture `amd64` + `arm64` image |
| Operational agent | Observe and call actual fetch/validate/predict/submit/drift/retrain tools; persist traces | Deterministic policy-driven agent; LLM not required; explicit state machine and durable event ledger |
| Monitoring | Prometheus, Grafana, Alertmanager-to-Slack; real alert evidence | Dashboard, configured actionable alerts, test delivery to an approved Slack channel, redacted evidence |
| Testing | Data quality, leakage, payload, duplicates, promotion/fallback | pytest unit, contract, integration and fault-injection tests |
| Kubernetes bonus | Working deployment, health probes, demonstrated scaling | Minikube manifests and a short scaling demonstration only after all core gates pass |

### 2.3 Runtime modes

Implement two explicit modes, configured only by environment:

**Offline mode**

- Uses only the supplied local development CSV and locally generated fixtures.
- Does not call the instructor API under any condition.
- Allows data preparation, training, evaluation, API testing, drift simulation, retraining, promotion/rejection and alert tests.
- Starts without central credentials.

**Replay mode**

- Requires instructor-issued `MARKET_API_URL`, `MARKET_API_TOKEN`, `SESSION_ID` and the student's `ROLL_NO`.
- Agent starts automatically with Compose; no manual button or shell command is required for a new event.
- Polls `GET /v1/session`, then fetches the authoritative bars snapshot for a new OPEN event.
- Verifies session/event/as-of identity, validates snapshot, checks drift, predicts or abstains, persists the exact submission payload, posts it and stores the receipt.
- Does not call public stock services or use future data.
- Continues evidence delivery after FINISHED until the announced evidence cutoff.

Guard this boundary in code, not merely in documentation. The offline HTTP client should be a mock/fixture client selected by dependency injection; a unit test must prove that offline mode makes zero instructor-network calls.

---

## 3. Dataset profile and data plan

### 3.1 Uploaded CSV profile

The uploaded file is `all_stocks_5yr.csv`. It is a multi-ticker file, not a file already restricted to NVDA.

| Finding | Observed value |
|---|---:|
| Total rows | 619,040 |
| Columns | 7: `date, open, high, low, close, volume, Name` |
| Unique tickers | 505 |
| NVDA rows | 1,259 |
| NVDA first date | 2013-02-08 |
| NVDA last date | 2018-02-07 |
| NVDA missing values | 0 |
| NVDA duplicate dates | 0 |
| NVDA invalid OHLC relationships | 0 |
| NVDA known next-session labels | 1,258 |
| NVDA UP labels | 680 (54.05%) |
| NVDA DOWN labels | 578 (45.95%) |

Across the full multi-ticker CSV there are 11 incomplete OHLC rows (missing values: 11 `open`, 8 `high`, 8 `low`; some rows can have more than one missing field) and 12 complete rows that violate the OHLC relationship checks. Those rows are not in the NVDA subset checked above. Do not treat anomalies in other tickers as NVDA data defects, but do not feed the other tickers into the assignment's NVDA model.

The CSV has no separate target column, no ticker-specific replay labels, no news, no timestamp, no model predictions and no technical indicators. `Name` is the ticker field. The assignment's target must be derived from successive NVDA closes.

### 3.2 Data ingestion steps

1. Copy the original CSV to an immutable raw location, e.g. `data/raw/all_stocks_5yr.csv`.
2. Compute and record SHA-256 of the exact original file before processing.
3. Parse `date` strictly as a date; reject invalid values.
4. Filter `Name == "NVDA"` before any rolling calculation, target shift or feature engineering.
5. Sort ascending by date using a stable sort.
6. Validate uniqueness and chronology. Do not interpret weekends/market holidays as missing rows.
7. Retain only the six contractual columns: `date, open, high, low, close, volume`.
8. Validate finite/positive OHLC, `low <= open <= high`, `low <= close <= high`, `low <= high`, and nonnegative integer volume. The API contract permits zero volume.
9. Write a clean versioned file such as `data/processed/nvda_bars.csv`.
10. Generate labels and features in code from the six canonical columns. Do not store a fabricated label for the final row.
11. DVC-track the initial raw and clean snapshots, then make a second changed snapshot (for example, a version with an explicitly documented, deterministic quality-normalization or a later fixture version). The changed snapshot must be real and reproducible, not a random edit made merely to create a second version.
12. Record a manifest with source hash, output hash, row counts, date range, schema version, transformation code version, DVC revision and validation results.

**Important:** Never calculate `shift(-1)` on the original multi-ticker file without first filtering to NVDA (or grouping by ticker). Otherwise the final row of one stock can accidentally receive the first row of another stock as its label.

### 3.3 DVC storage choice

For a single-week deployment, use:

- DVC metadata (`.dvc` files / `dvc.yaml`) committed to Git.
- A local DVC remote under a persistent mounted directory, not inside the ephemeral container layer.
- A documented export/archive of the required DVC cache and snapshots under `evidence/` or an accessible authenticated remote so the evaluator can reconstruct the versioned data.
- A dataset manifest with SHA-256 values and exact commands.

If OCI Object Storage or another accessible object store is used as the DVC remote, keep credentials in runtime secrets and confirm that the evaluator has read access. A DVC pointer without a retrievable cache is not reproducible. If an accessible remote cannot be provisioned, package the DVC cache and document the retrieval command; do not claim an inaccessible laptop-only path is evaluator-accessible.

### 3.4 Feature engineering proposal

Start with a compact feature set that is causal, numerically stable and explainable. Calculate every feature using the current row and earlier rows only.

| Feature family | Example features | Why it is useful | Leakage control |
|---|---|---|---|
| Returns | `ret_1`, `ret_2`, `ret_5`, `ret_10` | Recent direction/momentum | Derived from current and lagged closes only |
| Intraday structure | `(close-open)/open`, `(high-low)/close`, close location within range | Captures session move and range | Same-session OHLC is available after close |
| Gap | `(open - prior_close)/prior_close` | Captures overnight repricing | Uses prior close and today's open |
| Volatility | Rolling std of returns over 5/10/20 sessions | Measures recent variability | Rolling windows are trailing; no centered windows |
| Trend | Close / trailing SMA(5, 10, 20) - 1 | Relative trend without raw price scale | SMA must be trailing and include only dates <= t |
| Volume | `log1p(volume)`, volume / trailing median(20) | Relative activity | No future rows; trailing baseline only |
| Calendar | Day of week / month if justified | Captures weak calendar effects | Derived from current session date |

Avoid raw `date` ordinal as a predictor and avoid highly complex indicators that do not add out-of-sample value. Do not use `bfill`, interpolation from future rows, centered rolling windows or full-dataset scaling. Use `shift` intentionally and inspect a feature-to-date audit sample.

Warm-up rows with insufficient lags/rolling history may be removed from model fitting, but retain them in the immutable source and document the effective sample count. Do not impute a future value. For model pipelines, use a scikit-learn `Pipeline` so scalers/imputers are fitted inside each chronological training fold only.

### 3.5 Data-versioning and replay corrections

The replay API's latest snapshot is authoritative for the dates it covers. It may repair an earlier bar. Therefore:

- Save every exact received raw snapshot before validation.
- Do not blindly append the entire snapshot to an ever-growing CSV.
- Maintain a canonical date-keyed view; when a later snapshot corrects an earlier date, upsert the corrected value in the current view and recompute any affected features/labels.
- Preserve previous immutable snapshots for audit. Never overwrite or erase the raw version that triggered an earlier decision.
- Duplicate dates in one received snapshot are an invalid-data condition for that event; do not silently deduplicate and predict.
- If the snapshot is unsafe, abstain with the appropriate reason code, retain the evidence and continue polling for the next event.

---

## 4. Model strategy and leakage-safe evaluation

### 4.1 Model choices

Use a deliberately small CPU-friendly model portfolio:

1. **Baseline:** a prior/majority probability model or a rolling historical UP-rate model, used as a sanity baseline, not as the only model.
2. **Champion candidate:** `LogisticRegression` inside a preprocessing pipeline. It is fast, compact, easy to reload and gives probabilities.
3. **Challenger:** `HistGradientBoostingClassifier` or `RandomForestClassifier` with conservative depth/leaf settings. Choose one challenger, not a large model zoo.

The initial deployed model can be logistic regression if it has the best stable chronological Brier score. Do not assert that any model is predictive before running the actual evaluation. A higher in-sample accuracy is not sufficient evidence to promote a model.

### 4.2 Evaluation protocol

- Sort all labeled examples by target session date.
- Keep the final chronological segment untouched for a final development report. A practical default is the final 15–20% of labeled examples, subject to enough examples remaining for training.
- Use expanding-window / rolling-origin validation on earlier observations. Never shuffle rows for the primary evaluation.
- Ensure the model is fitted only on examples whose labels had matured by the simulated prediction date.
- Fit feature scaling and all preprocessing separately inside each fold.
- Record fold-by-fold metrics and sample counts, not only one aggregate number.
- The last row is never labeled during training until the following bar becomes visible.

Metrics to report:

- Brier score (primary probability-quality metric).
- Accuracy and balanced accuracy (when both classes exist).
- Precision/recall/F1 if useful, but do not optimize them at the expense of probability quality.
- Coverage: accepted predictions / eligible events.
- Calibration summary: probability bins and observed frequencies if sample size permits.
- Confusion matrix, class counts and confidence intervals/caveat about the small sample.

The instructor's scoring rule uses a common baseline UP fraction over up to the latest 60 valid canonical labeled transitions, clipped to `[0.05, 0.95]`. The grading objective includes Brier score. Preserve raw probabilities and do not distort probabilities merely to maximize hard classification accuracy.

### 4.3 Small-sample warning

The uploaded NVDA subset provides only 1,258 labeled transitions before feature warm-up and any holdout. Daily equity direction is noisy. An apparent 55–60% accuracy on a short holdout may not be statistically robust. The deliverable is a valid, reproducible, calibrated and auditable system, not a claim that the stock market can be reliably predicted.

### 4.4 Model training record

Each training run must log to MLflow:

- model family and parameters;
- feature schema/version;
- train start/end dates and label maturity cutoff;
- validation strategy and fold ranges;
- data SHA-256 / DVC revision;
- metrics by fold and aggregate;
- serialized model and preprocessing pipeline;
- feature importance or coefficients where meaningful;
- environment/package versions;
- Git commit SHA;
- run ID and model artifact location.

Keep a `model_manifest.json` or equivalent with `model_version`, artifact path, artifact SHA-256, source data SHA-256, DVC revision, MLflow run ID, training cutoff, validation metrics and feature schema hash.

---

## 5. Model lifecycle, drift and automatic retraining

The assignment intentionally leaves drift statistics, sample requirements, retraining and quality gates to the student. The defaults below are a defensible initial policy. They must be implemented, tested and frozen before replay. Do not tune them after replay begins.

### 5.1 Monitor transformed features, not raw price levels

Raw stock prices trend over time and can trigger false alerts simply because the price level changed. Prefer distribution monitoring on relatively stable transformations:

- one-day returns;
- intraday range percentage;
- overnight gap percentage;
- rolling volatility;
- log volume or relative volume;
- prediction probabilities;
- matured Brier loss / signed error.

Keep separate labels for **data-quality failure** (malformed bar) and **statistical drift** (valid but changed distribution). Invalid input is not, by itself, evidence of concept drift.

### 5.2 Proposed drift policy

Use a simple, inspectable PSI-based monitor for input drift and a matured-outcome performance monitor for prediction degradation.

**Input drift proposal**

- Reference distribution: training/reference window stored with the deployed model.
- Current window: most recent 60 valid sessions, if available.
- Compute PSI for each selected engineered feature using fixed training-derived bins; handle zero bins with a small documented epsilon.
- Raise an actionable input-drift alert when at least two monitored features have `PSI >= 0.25` in the current window and the threshold is confirmed on the next valid event. Record every statistic, bin definition, window, sample count and threshold.
- If fewer than 60 valid observations exist, report `INSUFFICIENT_WINDOW`; do not invent a statistic.

**Performance/bias proposal**

- Track matured Brier loss and signed calibration error `mean(y - p)` only once the next bar makes the target observable.
- Require at least 30 matured outcomes before performance degradation can be called actionable.
- Raise a performance/bias alert if rolling 30-event Brier exceeds the stored reference Brier by both an absolute margin of `0.02` and a relative margin of `25%`; log both values. The dual threshold reduces alerts from tiny random fluctuations.
- Also report mean signed error. A persistently positive value means the model has underpredicted UP on average; a persistently negative value means it has overpredicted UP. Do not call a small noisy deviation systematic without the sample requirement.

These are proposed engineering thresholds, not facts from the assignment and not proven optimal thresholds. During development, simulate controlled shifts to verify that the detector responds; do not use a synthetic shift as evidence of real market predictability.

### 5.3 Alert episodes and retraining requests

The requirement says every **new actionable** drift/bias alert must automatically initiate retraining. Implement alert episodes so the same continuously active condition does not create a new duplicate training request on every poll.

- Each crossing creates a unique `alert_episode_id`.
- The episode state is `OPEN`, `RETRAIN_REQUESTED`, `BLOCKED_INSUFFICIENT_LABELS`, `CANDIDATE_TRAINED`, `PROMOTED`, `REJECTED` or `RESOLVED`.
- Exactly one `RETRAIN_REQUESTED` event is created per new episode.
- If labels are insufficient, persist the blocked attempt and schedule automatic re-evaluation after each newly matured label / event. Do not require manual intervention.
- A new episode may be created only after the old condition has resolved and later re-crossed or after a documented cooldown/reset rule.
- Training runs in a separate worker/thread/process so the event poller and event-deadline handling are not blocked.

### 5.4 Proposed candidate quality gate

Compare a candidate and incumbent on the exact same recent chronological evaluation window. The candidate must not be evaluated on examples it trained on.

Initial proposed rules:

1. At least 250 valid labeled observations available for fitting (including the documented warm-up effect).
2. At least 60 matured observations in the candidate-vs-incumbent evaluation window.
3. Same feature schema, same evaluation dates and same preprocessing protocol for both models.
4. Candidate probabilities are finite and in `[0,1]` for every evaluation example.
5. Candidate Brier score must improve over incumbent by at least `0.001` absolute (candidate Brier `<= incumbent Brier - 0.001`).
6. Candidate balanced accuracy must not be more than 0.05 below the incumbent, provided both classes exist in the window.
7. Candidate artifact loads successfully, hash matches, smoke prediction succeeds, and MLflow lineage exists.
8. No promotion when the input data snapshot is invalid, labels have not matured, or the comparison window is not comparable.

This is a conservative, measurable proposed policy. Validate that the initial data supports the sample requirements and that the gate can demonstrate both pass and fail in deterministic fixtures. If the candidate cannot beat the incumbent, reject it; do not lower the gate during replay. A candidate can be rejected because evidence is insufficient, not only because the model is poor.

### 5.5 Safe promotion and rollback

Promotion must update the actual model serving predictions, not merely create an MLflow registry entry.

1. Save candidate artifact under an immutable versioned path.
2. Verify its SHA-256 and metadata.
3. Load it in an isolated smoke-test process.
4. Run the frozen quality gate.
5. Persist old and new model version/hash, comparison metrics and evidence IDs.
6. Atomically update the active model pointer / registry alias only after all checks pass.
7. API reloads the active version and reports its actual version in `/ready`, `/agent/status` and prediction envelopes.
8. Verify one smoke prediction from the newly active model.
9. If load or inference fails, atomically restore the previous model pointer and record `REJECT`/rollback with the reason.
10. Retain the previous champion artifact for the full replay and evidence period.

Do not overwrite the incumbent artifact. The serving model's version must remain stable until a candidate is genuinely promoted.

---

## 6. Runtime architecture and repository structure

### 6.1 Proposed logical architecture

```text
                         Instructor Central API
                          /v1/session, /v1/bars
                         /v1/predictions, /v1/agent-events
                                     ^
                                     | outbound HTTPS only
                                     |
+-------------------------------------------------------------------+
| Docker Compose host                                               |
|                                                                   |
|  +-----------------+       +-------------------+                  |
|  | FastAPI `api`   |       | Agent `worker`    |                  |
|  | :8000 local     |       | poll / validate   |                  |
|  | health/ready    |       | predict / submit  |                  |
|  | status/metrics  |       | drift / retrain   |                  |
|  +--------+--------+       +---------+---------+                  |
|           |                          |                            |
|           +------------+-------------+                            |
|                        |                                          |
|                +-------v--------+                                 |
|                | PostgreSQL     |                                 |
|                | event ledger   |                                 |
|                | receipts/state |                                 |
|                | MLflow backend |                                 |
|                +-------+--------+                                 |
|                        |                                          |
|                +-------v--------+       +-------------------+     |
|                | MLflow server  |       | Model/data volume |     |
|                | runs/artifacts |       | immutable files   |     |
|                +----------------+       +-------------------+     |
|                                                                   |
|  Prometheus ---> FastAPI/worker metrics                            |
|       |                                                           |
|       v                                                           |
|  Grafana dashboard     Alertmanager ---> Slack webhook             |
+-------------------------------------------------------------------+
```

The API and worker may be two separate containers from the same code image. This is recommended so a long retraining job cannot block the event polling loop or user inspection endpoints. Use the database as the source of truth for event state, receipts and active model metadata. Use a shared persistent artifact volume for MLflow and model files.

### 6.2 Suggested repository layout

```text
nvda-<ROLL_NO>/
├── README.md
├── PLAN.md
├── DECISIONS.md
├── challenge.md
├── submission.json
├── .env.example
├── .gitignore
├── .dockerignore
├── pyproject.toml                 # dependencies, Ruff, pytest config
├── uv.lock                        # or a pinned requirements lock file
├── Makefile                       # make test / make train / make lint
├── compose.yaml
├── Dockerfile
├── data/
│   ├── raw/.gitkeep
│   ├── processed/.gitkeep
│   └── fixtures/
├── dvc.yaml
├── .dvc/
├── src/nvda_market_intelligence/
│   ├── __init__.py
│   ├── config.py
│   ├── logging_config.py
│   ├── data/
│   │   ├── ingest.py
│   │   ├── validate.py
│   │   ├── transform.py
│   │   └── snapshots.py
│   ├── features/
│   │   └── build.py
│   ├── models/
│   │   ├── train.py
│   │   ├── evaluate.py
│   │   ├── registry.py
│   │   └── predict.py
│   ├── lifecycle/
│   │   ├── drift.py
│   │   ├── policy.py
│   │   ├── retrain.py
│   │   └── promotion.py
│   ├── api/
│   │   ├── main.py
│   │   ├── routes.py
│   │   └── schemas.py
│   ├── agent/
│   │   ├── runner.py
│   │   ├── state_machine.py
│   │   ├── market_client.py
│   │   ├── submission.py
│   │   └── evidence.py
│   ├── persistence/
│   │   ├── database.py
│   │   └── repositories.py
│   └── monitoring/
│       └── metrics.py
├── tests/
│   ├── unit/
│   ├── contract/
│   ├── integration/
│   ├── fixtures/
│   └── chaos/
├── monitoring/
│   ├── prometheus.yml
│   ├── alert_rules.yml
│   ├── alertmanager.yml
│   └── grafana/provisioning/
├── k8s/                            # bonus only
│   ├── namespace.yaml
│   ├── configmap.yaml
│   ├── secret.example.yaml
│   ├── api-deployment.yaml
│   ├── agent-deployment.yaml
│   ├── services.yaml
│   ├── pvc.yaml
│   └── hpa.yaml
├── evidence/
│   ├── manifests/
│   ├── mlflow-export/
│   ├── predictions.jsonl
│   ├── agent_events.jsonl
│   └── receipts/
├── prompts.jsonl
└── .github/
    ├── workflows/
    │   ├── ci.yml
    │   ├── image-publish.yml
    │   └── deploy.yml
    └── pull_request_template.md
```

Do not commit large model binaries to ordinary Git. Use DVC for data and MLflow/evidence artifacts for models. If the assessment needs evidence inside the repository, export an appropriately sized and sanitized evidence bundle or provide the evaluator an authenticated path.

### 6.3 Container and state boundaries

- `api`: stateless process except read access to persistent state/model artifacts; exposes port 8000 to localhost only by default.
- `agent`: owns polling and orchestration. One active worker per `session_id + roll_no`; use a database lease/advisory lock to prevent duplicate pollers.
- `postgres`: stores event ledger, prediction envelopes, receipts, agent state, model registry pointer and MLflow backend metadata.
- `mlflow`: tracking UI/server; artifacts written to persistent volume.
- `prometheus`: scrapes API/agent metrics; persistent TSDB volume.
- `grafana`: provisioned dashboards/datasources; persistent volume if dashboard edits are retained.
- `alertmanager`: Slack receiver; configuration contains an environment substitution or secret file, never a literal webhook in Git.

Add health checks and `depends_on: condition: service_healthy` where supported. Use explicit resource limits so an accidental training job cannot exhaust the VM. Give containers non-root users where practical. Pin base image tags and dependency versions.

---

## 7. Instructor API contract implementation

### 7.1 Instructor-hosted endpoints

The base URL is supplied later as `MARKET_API_URL` and must not include `/v1`. In deployment the instructor can also enter it at runtime through the API URL window (section 8.5), which overrides the env var.

| Method/path | Purpose | Student behaviour |
|---|---|---|
| `GET /v1/session` | Session phase, current event and deadline | Poll at server-provided interval; default 5 seconds; respect `WAITING`, `OPEN`, `CLOSED`, `FINISHED` |
| `GET /v1/bars?limit=750` | Authoritative visible market snapshot | Fetch for new OPEN event; validate `session_id`, `event_id`, `as_of`, dates and bars |
| `POST /v1/predictions` | Submit one prediction or abstention | Persist exact envelope before send; retry only identical bytes; retain returned receipt |
| `POST /v1/agent-events` | Central operational evidence | Send required evidence events; retry using same evidence ID/payload; persist receipt separately |

All central requests carry `Authorization: Bearer <MARKET_API_TOKEN>`. POST requests also carry `Content-Type: application/json`. Treat tokens as secrets. Never print the authorization header.

### 7.2 Event state machine

| Phase | Required behaviour |
|---|---|
| WAITING | No prediction. Optional bars warm-up; load offline-trained model and prepare state. |
| OPEN | For each new event, fetch bars; check identity; validate; drift-check; predict or abstain; persist envelope; submit before deadline; persist receipt. Exactly one accepted record per event. |
| CLOSED | Do not create a new submission. An identical retry may recover the original receipt. Wait for the next OPEN event. |
| FINISHED | No new forecast. Final visible bar can mature prior labels; settle local performance metrics, flush logs and stop prediction polling. Continue evidence delivery until evidence cutoff. |

A repeated poll is not a new event. Use `(session_id, authenticated roll_no, event_id)` as the unique prediction key. Use a stable unique `evidence_id` for each agent evidence event.

### 7.3 Snapshot verification and hash

For every OPEN event:

1. Read session response and store it exactly.
2. Fetch bars.
3. Require returned `session_id`, `event_id` and `as_of` to match the session response. If they mismatch, discard that response and re-poll.
4. Preserve the original received snapshot even when it contains malformed rows.
5. Canonical input hash must follow the README algorithm: bars sorted by date (stable for duplicate dates), recursively sorted keys, UTF-8, compact separators and no NaN. Reference Python form:

```python
canonical = json.dumps(
    bars,
    sort_keys=True,
    separators=(",", ":"),
    ensure_ascii=False,
    allow_nan=False,
).encode("utf-8")
data_sha256 = hashlib.sha256(canonical).hexdigest()
```

The list must be sorted stably by `date` before serializing. Preserve duplicate-date order so the hash represents the received snapshot according to the specified stable sort. If canonical serialization fails, `data_sha256` may be null only for an `INVALID_DATA` abstention.

### 7.4 Prediction envelope

Send the exact contract fields:

```json
{
  "schema_version": "1.0",
  "roll_no": "<string; preserve leading zeroes>",
  "session_id": "<current session>",
  "event_id": "<current event>",
  "symbol": "NVDA",
  "as_of": "<visible session date>",
  "target_date": "<server-provided next_session>",
  "status": "PREDICTED",
  "direction": "UP",
  "probability_up": 0.63,
  "model_version": "<immutable model version>",
  "model_sha256": "<actual model artifact SHA-256>",
  "trained_through": "<latest date of any observation used in fitting, as clarified>",
  "data_sha256": "<canonical input snapshot SHA-256>",
  "drift_detected": false,
  "reason_code": "OK"
}
```

For an unsafe event, use the same envelope with `status: ABSTAINED`, `direction: null`, `probability_up: null` and an allowed reason code: `INVALID_DATA`, `INSUFFICIENT_DATA`, `MODEL_UNAVAILABLE` or `DRIFT_UNSAFE`. `drift_detected` remains boolean. Ordinary predictive uncertainty is not a reason to abstain.

**Important contract ambiguity to resolve:** the README's worked example has `as_of = 2025-03-06` and `trained_through = 2025-03-05`, while the prose says `trained_through` is the latest date of any observation used in fitting, including labels. The label for the March 5 example requires the March 6 close. Those interpretations differ. Proposed safe implementation: store both `max_feature_date` and `max_label_observation_date` in the internal manifest, never use a target later than `as_of`, and ask the instructor which one the central validator expects in `trained_through`. Do not silently assume.

### 7.5 Durable submission and retry behaviour

Use a transactional outbox pattern:

1. Construct prediction envelope once.
2. Serialize and save exact payload bytes plus payload hash in Postgres before making the HTTP request.
3. Mark record `PENDING` and commit.
4. Submit the saved payload.
5. On 201 or identical-retry 200, persist receipt and mark `ACCEPTED`.
6. On timeout/connection reset/503/429, retry the same payload, with exponential backoff and jitter, honouring `Retry-After` and the event deadline.
7. On 401/403, record configuration/identity failure and do not blind retry.
8. On 422, record a contract failure and do not mutate/resubmit a different payload for that event.
9. On 409, treat as stale/closed/conflicting; only retry the exact previously accepted payload if applicable.
10. Never mark accepted without receipt. Never generate a new probability after an ambiguous timeout.

Persist a durable uniqueness constraint on `(session_id, roll_no, event_id)`. If the process restarts, it reloads the same pending envelope and retries it. Do not submit `MISSED`; the instructor records missed events.

### 7.6 Central evidence events

At minimum, send `DRIFT_CHECK` for each processed event and send every validation failure, actionable alert, retraining request/result, quality check, promotion and rejection that occurs. Keep local JSONL logs too.

Evidence events require all contract keys: `schema_version`, `roll_no`, `session_id`, `event_id` (nullable only for session-level actions), `evidence_id`, `timestamp_utc`, `action`, `outcome`, `model_version` and `details` object. Use actual measurements and actual artifact references. Maximum body size is 64 KiB. Do not send secrets or binary artifacts.

Store delivery receipts separately in `agent_receipts.jsonl` with the payload, HTTP status, receipt, timestamp and error. Evidence delivery must not delay an on-time prediction. Continue retrying evidence only until the announced `evidence_deadline_utc`/cutoff.

### 7.7 Required local JSONL evidence

`predictions.jsonl` fields:

- `timestamp_utc`
- `roll_no`
- `session_id`
- `event_id`
- `attempt_no`
- `payload` (exact POST object)
- `http_status` (integer or null on transport error)
- `receipt` (object or null)
- `error` (string or null)

`agent_events.jsonl` fields:

- `timestamp_utc`
- `roll_no`
- `session_id`
- `event_id` (nullable offline)
- `action` (`FETCH`, `VALIDATE`, `DRIFT_CHECK`, `RETRAIN_REQUESTED`, `TRAIN`, `QUALITY_CHECK`, `PROMOTE`, `REJECT`, `PREDICT`, `SUBMIT`, `ABSTAIN`, `ERROR`)
- `outcome`
- `model_version` (nullable)
- `details` object containing the actual values/thresholds/reasons/references

`agent_receipts.jsonl` stores central evidence delivery attempts and receipts. Persist all logs and snapshots in named volumes or mounted persistent paths. Keep tokens out of every log.

---

## 8. Student API, metrics and dashboards

### 8.1 Required student endpoints

| Endpoint | Minimum behaviour |
|---|---|
| `GET /health` | 200 while process is alive; `{ "status": "ok", "roll_no": "..." }` |
| `GET /ready` | 200 only if model and local dependencies are ready, otherwise 503; include `ready` and `model_version` |
| `GET /prediction/latest` | Most recent attempted envelope or 404 before any attempt; never expose instructor secret |
| `GET /metrics` | Prometheus text exposition |
| `GET /agent/status` | `roll_no`, `last_event_id`, `state`, `last_action`, `model_version`, `drift_detected`, `last_receipt_id` |

Use Pydantic schemas for payload contracts. Unknown additive instructor fields should be ignored as required by the contract; required fields must still be validated.

### 8.2 Required Prometheus metrics

Expose the exact metric names:

- `nvda_predictions_total{status="PREDICTED"|"ABSTAINED"}` — accepted records, not merely local attempts.
- `nvda_data_validation_failures_total` — invalid snapshots/rows.
- `nvda_drift_detected` — gauge 0/1.
- `nvda_model_retrains_total{outcome="promoted"|"rejected"|"failed"}` — completed retraining lifecycle outcome.
- `nvda_prediction_latency_seconds` — histogram of event processing duration excluding polling.
- `nvda_submission_failures_total` — failed submission attempts.

Add useful metrics for polling errors, current event phase, label maturity, outbox backlog, evidence upload failures, training duration, candidate-gate decisions, active model version info and model load failures. Avoid high-cardinality labels such as event IDs or dates.

### 8.3 Grafana dashboard panels

Provision the dashboard from files so it is reproducible:

1. Event listener: current phase, last successful poll, last event ID, polling errors.
2. Data quality: validation failures, duplicate-date failures, missing/invalid bars, most recent snapshot hash.
3. Drift: PSI per monitored feature, threshold lines, current alert episode and matured sample count.
4. Predictions: predicted vs abstained counts, direction distribution, probability histogram and latency.
5. Submissions: accepted count, receipts, retry backlog, failures by HTTP status (never token values).
6. Model lifecycle: active version, training attempts, candidate outcomes, incumbent/candidate Brier, promotion and rollback times.
7. Performance: matured Brier, accuracy/balanced accuracy, coverage and signed calibration error.

### 8.4 Slack alerting

Alertmanager must send a real message to an approved Slack destination/workspace. Configure alerts for actionable data-quality and drift conditions plus critical service failures. A test alert must be sent and its delivery evidence retained (timestamp, alert fingerprint, sanitized response or screenshot). The webhook itself must never be committed or printed.

If the user does not have a Slack destination, obtain the instructor-approved Slack test access before lab day or ask whether a personal test workspace is acceptable. Slack is mandatory; do not replace it with email or console logs without instructor approval.

### 8.5 Instructor API URL entry window (deployment)

When the instructor opens the deployed student service in a browser, a small modal window must pop up asking for the instructor API URL. The URL the instructor enters becomes the base URL the agent uses for every central call: `GET /v1/session`, `GET /v1/bars`, `POST /v1/predictions` and `POST /v1/agent-events`. This lets the instructor point a running deployment at their own market server without SSH access, editing `.env` or restarting containers.

This is a single-purpose configuration window, not a customer UI; it does not change the "no UI" scope in Gate 5.

**Behaviour:**

1. `GET /` serves one small static HTML page. On load it calls `GET /config/market-api`. If no URL is configured, the modal opens automatically; if one is configured, the page shows the active URL with a **Change** button that reopens the modal.
2. The modal has one field, **Instructor API URL**, plus **Save** and **Cancel**. Placeholder text: `https://<instructor-host>` (base URL, without `/v1`).
3. **Save** sends `PUT /config/market-api` with `{ "market_api_url": "<url>" }`.
4. The server normalises and validates the URL before accepting it:
   - scheme must be `https` (`http` allowed only for `localhost`/`127.0.0.1` in offline/mock testing);
   - strip trailing `/` and reject a URL that ends in `/v1` (the contract in 7.1 says the base URL excludes it);
   - no credentials, query string or fragment in the URL;
   - reachability probe: `GET <url>/v1/session` with the bearer token must return 200 and a parseable session body within a short timeout. On failure, the modal shows the error (HTTP status or "unreachable") and the old URL stays active.
5. On success the URL is stored in Postgres (`runtime_config` table: `key`, `value`, `set_at_utc`, `set_by`, `previous_value`), so it survives container restarts. The modal closes and shows "Saved — agent will use this URL from the next poll."
6. The agent reads the active URL from `runtime_config` at the start of every poll cycle. Precedence: value saved through the window > `MARKET_API_URL` env var > unset (replay mode then waits in a `NOT_CONFIGURED` state, reported by `/ready` as 503 and by `/agent/status`, instead of crashing).
7. **No switch mid-event.** If an event is `OPEN` and its envelope is already persisted in the outbox, the change takes effect after that event's submission finishes. A pending envelope is always retried against the URL it was first sent to, so one event never has receipts from two servers.
8. Every change is written as an evidence event (`action: CONFIG_CHANGE`, details: old URL, new URL, probe result) to `agent_events.jsonl` and, once the new URL works, to the central `/v1/agent-events`. Add metric `nvda_market_api_config_changes_total`.

**Token handling:** the bearer token stays in `MARKET_API_TOKEN` (env/secret). The modal never displays it, and `GET /config/market-api` never returns it. If the instructor also needs to supply a token, add an optional password-type field that is write-only: it is stored encrypted or in the secret store, never logged and never echoed back.

**Security (this endpoint can redirect the agent's predictions):**

- `PUT /config/market-api` requires an admin token (`CONFIG_ADMIN_TOKEN` env var, shared with the instructor out of band) or HTTP basic auth in front of the API; `GET /` and the read-only `GET /config/market-api` may stay open.
- Serve it only over TLS when exposed beyond localhost (see 16.2); rate-limit the `PUT`.
- Never log the full request headers.

**Environment additions** (`.env.example`): `CONFIG_ADMIN_TOKEN=` and `ALLOW_RUNTIME_API_URL=true` (set `false` to disable the window and use only `MARKET_API_URL`).

**Tests:** modal page loads; `PUT` without admin token → 401; `/v1`-suffixed, non-https, and unreachable URLs rejected with the old URL kept; a valid URL persists across `docker compose restart`; the agent's next poll goes to the new URL; a pending outbox envelope is still retried against its original URL; config changes appear in `agent_events.jsonl`.

---

## 9. Docker Compose and environment configuration

### 9.1 Required command

The evaluator must be able to execute from repository root:

```bash
docker compose up --build -d
```

Also document:

```bash
docker compose ps
docker compose logs -f agent
docker compose logs -f api
docker compose down
make test
make train
```

`docker compose down` must not delete named volumes. Do not use `-v` in normal stop instructions because it destroys persistent evidence.

### 9.2 Required environment variables

Include all assignment variables in `.env.example`:

```dotenv
ROLL_NO=CHANGE_ME
DATA_MODE=offline
DATASET_PATH=/data/nvda.csv
MARKET_API_URL=
MARKET_API_TOKEN=
SESSION_ID=
POLL_SECONDS=5
BARS_LIMIT=750
EVIDENCE_PATH=/evidence
SLACK_WEBHOOK_URL=
```

You may add `DATABASE_URL`, `MLFLOW_TRACKING_URI`, `MODEL_DIR`, `DRIFT_WINDOW`, `LOG_LEVEL`, etc. Document each one. `.env` must be ignored by Git. Offline must run with empty market credentials. Replay must fail fast and clearly if required credentials are missing.

### 9.3 Compose service and volume rules

- Health checks for Postgres, MLflow, API and agent readiness.
- Restart policies for unattended operation.
- Named persistent volumes for Postgres, MLflow artifacts, model store, evidence, Prometheus and Grafana.
- Internal Compose network for services; publish only API port to `127.0.0.1:8000` by default.
- Never put Slack webhook, instructor token or DB password in the image layer or committed config.
- Do not store operational state solely in container filesystem.
- Verify persistence by restarting containers and confirming model pointer, outbox, receipts and logs survive.
- Keep model training asynchronous relative to polling; the listener must continue polling while a retrain runs.

---

## 10. CI/CD design

### 10.1 Pull-request CI (required)

Every PR should run:

1. Checkout and Python setup from pinned version.
2. Install locked dependencies.
3. Ruff lint/format check.
4. Type/import checks as time allows.
5. pytest unit and contract suites.
6. Data schema and label leakage tests using the supplied dataset/fixtures.
7. Test offline mode cannot call instructor API.
8. Validate Compose config (`docker compose config --quiet`).
9. Build application image.
10. Run a minimal Compose integration smoke test where CI capacity allows.
11. Secret scan (`gitleaks`) and dependency vulnerability scan (`pip-audit`); do not treat unreviewed false positives as a reason to silently skip scanning.

The PR is not mergeable until all required checks pass and a human reviewer approves the gate.

### 10.2 Main/release image publication

On approved merge to `main` and/or version tag:

- Build the container using Docker Buildx.
- Publish to GitHub Container Registry (GHCR), avoiding a separate Docker Hub secret where practical.
- Tag with immutable commit SHA and a human-readable version/release tag; `latest` may be a convenience pointer but must not be the sole reproducible identifier.
- Publish a multi-architecture image for `linux/amd64` and `linux/arm64` to support normal laptops and OCI Ampere.
- Use GitHub's short-lived `GITHUB_TOKEN` with least-privilege permissions (`contents: read`, `packages: write`).
- Never put a PAT or registry secret in the repository.
- Retain the build URL, image digest and source commit SHA in release evidence.

### 10.3 Deployment workflow

Deployment should be a separate, explicitly approved workflow. It must not deploy on every arbitrary branch push.

Recommended flow:

1. CI passes on PR.
2. Human approves and merges PR.
3. Main/release build publishes immutable image.
4. Human reviews release SHA, image digest, changelog and migration impact.
5. A manually approved deployment job connects to the VM using GitHub Actions secrets (SSH host/user/key and deployment directory).
6. VM pulls the exact image digest, validates Compose config, starts the new version and waits for health checks.
7. Smoke test `/health`, `/ready`, `/agent/status`.
8. If the service fails, revert to the previous image digest and verify health.
9. Record deployment SHA, image digest, previous version, new version and result.

For this assignment, publishing a versioned image is explicitly required; fully automatic deployment is a recommended extension, not permission to remove the human release approval step.

### 10.4 Branch protection and PR policy

Protect `main`:

- Require PRs.
- Require all CI checks.
- Require one human approval (yourself as repository owner if solo workflow rules allow, or instructor/peer if required).
- Disallow force-push to `main`.
- Require branches to be up to date before merge where practical.
- Keep release tags immutable.
- Delete merged task branches after confirming the PR is merged.

GitHub closes a PR automatically when it is merged. Verify the PR is in `MERGED` state; do not separately create an empty close action. If a task is abandoned, close its PR with a written reason and keep the branch only if it contains useful work.

---

## 11. Branch and PR execution plan

Use one task branch per task. The sequence below is deliberately dependency-ordered; do not start later branches until their inputs/gates are accepted.

| Order | Branch name | Scope | Expected PR result |
|---:|---|---|---|
| 1 | `docs/plan-decisions` | PLAN, DECISIONS, README setup, initial risk register | Approved plan committed; PR merged/closed |
| 2 | `feat/data-validation-dvc` | CSV extraction, schema validation, DVC initial and changed snapshots, manifest | Reproducible NVDA dataset; PR merged/closed |
| 3 | `feat/features-model-evaluation` | Feature builder, labels, causal evaluation, baseline/challenger | Out-of-sample report with no leakage; PR merged/closed |
| 4 | `feat/mlflow-lifecycle` | MLflow runs, artifacts, model manifest, champion pointer | Reproducible runs and reloadable model; PR merged/closed |
| 5 | `feat/fastapi-contract` | Student API endpoints, Pydantic schemas, Prometheus metrics endpoint | Local API contract passes tests; PR merged/closed |
| 6 | `feat/replay-agent` | Poller, event state machine, mock client, submission/outbox/idempotence, evidence sender | Mock replay survives duplicate polls/restarts; PR merged/closed |
| 7 | `feat/drift-retraining` | PSI/performance monitor, alert episodes, retraining, quality gate, promotion/rollback | Both candidate promotion and rejection demonstrated; PR merged/closed |
| 8 | `feat/observability-slack` | Prometheus config, Grafana dashboard, Alertmanager, real Slack test | Real alert delivery evidence; PR merged/closed |
| 9 | `ci/docker-compose-ghcr` | Dockerfiles, Compose, volumes, GitHub Actions, GHCR publishing | Clean Compose start and published versioned image; PR merged/closed |
| 10 | `test/chaos-acceptance` | Failure injection, final evidence, docs, challenge response | Full acceptance suite and fresh-build pass; PR merged/closed |
| 11 | `feat/kubernetes-bonus` | Minikube deployment, probes, service, PVC, scaling demonstration | Bonus deployment/scaling evidence; PR merged/closed |

### 11.1 Per-branch Git procedure

For each task:

```bash
git switch main
git pull --ff-only
git switch -c <branch-name>
# Make one coherent task change.
git status --short
git diff --check
git add <specific-files>
git commit -m "<type>(<scope>): <specific change>"
git push -u origin <branch-name>
# Open exactly one PR for this task; paste gate evidence in the PR body.
# Wait for CI and human gate review.
# Merge using the repository's approved merge strategy.
# Verify PR state is MERGED, then delete the remote task branch.
```

Use meaningful incremental commits within a branch. Suggested commit subjects:

- `docs(plan): add implementation plan and risk register`
- `feat(data): validate and version NVDA snapshots`
- `feat(ml): add leakage-safe walk-forward evaluation`
- `feat(mlflow): track runs and register model artifacts`
- `feat(api): implement student inspection endpoints`
- `feat(agent): add event polling and idempotent submissions`
- `feat(lifecycle): add drift-triggered retraining and promotion gate`
- `feat(observability): add Grafana dashboards and Slack alerts`
- `ci: build and publish multi-arch images to GHCR`
- `test: add replay fault-injection acceptance suite`
- `feat(k8s): add Minikube deployment and scaling demo`

No AI co-author trailer. Verify `git log --format=fuller -n 5` before pushing. Use the repository owner's actual configured identity; do not fabricate the email.

### 11.2 PR template

Every PR description should contain:

```markdown
## Task and gate
What assignment requirement does this PR satisfy?

## Scope
What changed, and what deliberately did not change?

## Engineering decisions
What alternatives were considered? Why was this selected?

## Tests and evidence
- [ ] Unit/contract tests
- [ ] Integration tests, where relevant
- [ ] Fresh-build/Compose check, where relevant
- [ ] Logs/screenshots/metrics attached or linked

## Data/model provenance
Dataset hash, DVC revision, MLflow run ID, model hash, image digest (as applicable).

## Security review
Secrets scan, permissions, exposed ports, log redaction.

## Failure alternatives
What happens if this gate fails? What is the fallback?

## Human gate review
- [ ] Automated checks passed
- [ ] Human reviewed the diff and evidence
- [ ] Human approved this gate
```

---

## 12. Gate plan with automated checks, human review and failure alternatives

**A gate passes only when all of its automated checks pass and the human review is explicitly approved.** A green CI badge alone is not approval.

### Gate 0 — Scope, constraints and environment readiness

**Deliverables:** this plan, requirements checklist, risk register, roll number placeholder, repository target, hosting decision and environment inventory.

**Automated checks:**
- Confirm Git version and repository access.
- Confirm Python 3.12 runtime available.
- Confirm Docker Engine and Compose plugin available.
- Confirm the CSV file exists and its SHA is recorded.
- Confirm GitHub Actions is enabled for the target repository.

**Human review:**
- Approve model target and no-future-data rule.
- Approve the proposed architecture and hosting path.
- Confirm repository name, owner and instructor read access.
- Confirm the assessment deadline and four-hour timing.

**If it fails:**
- Docker unavailable: install Docker Desktop or use the approved Linux VM; do not improvise with an untested substitute.
- GitHub access missing: work locally and prepare PR content, but do not claim remote commits or PRs were created.
- OCI unavailable: run Compose on the laptop for the one-week duration; paid VM only after budget approval.

### Gate 1 — Repository hygiene and secure skeleton

**Deliverables:** base repo structure, `.gitignore`, `.dockerignore`, `.env.example`, initial PLAN/DECISIONS, PR template, dependency lock and first meaningful commit.

**Automated checks:**
- `git diff --check`.
- Secret scan passes.
- `.env` is ignored and absent from Git index.
- `submission.json` schema is valid or has documented placeholders.
- CI workflow parses and runs on a trivial test.

**Human review:** inspect every new file; verify no tokens, personal identifiers or unrelated files; check the plan matches the README.

**Failure alternatives:** remove leaked credentials immediately, rotate them if committed, purge them from repository history if necessary, then rerun secret scanning. Do not simply add a secret to `.gitignore` after it has already been committed.

### Gate 2 — NVDA-only data pipeline and DVC

**Deliverables:** immutable raw CSV, NVDA-only normalized CSV, validation report, initial DVC snapshot, changed DVC snapshot, data manifest.

**Automated checks:**
- Exactly six output columns in specified order.
- All records are NVDA after source filtering.
- Dates parse, are unique and ascending.
- OHLC and volume constraints pass.
- Final row target remains null.
- Dataset hash and DVC version recorded.
- `dvc pull` or documented packaged-cache restore reconstructs data.

**Human review:** inspect raw/processed row counts, first/last dates, target distribution, excluded records, transformation diff and DVC remote access. Confirm the data adjustment basis is taken as provided and no second adjustment was applied.

**Failure alternatives:**
- NVDA ticker missing: stop and ask instructor for correct file; do not fetch online market data.
- Duplicate/invalid NVDA rows: preserve raw snapshot, produce validation evidence and ask whether instructor expects rejection or repair. Never silently drop malformed live bars.
- DVC remote inaccessible: create a documented packaged cache and confirm evaluator retrieval before claiming DVC reproducibility.

### Gate 3 — Features, labels and leakage-safe evaluation

**Deliverables:** feature builder, label builder, fold generator, baseline report, champion/challenger comparison.

**Automated checks:**
- `y_t` aligns with next session and ties are DOWN.
- Last row is unlabeled.
- Features use no future dates.
- No `bfill`, centered rolling statistics or global-fit transforms.
- Train/test dates are chronological.
- Preprocessing is fitted within training folds.
- Metrics include Brier score, accuracy, balanced accuracy where meaningful and sample counts.

**Human review:** inspect a hand-worked example (at least 5 consecutive sessions), fold boundaries, date cutoffs, feature calculation, probability output and model report. Check the final test segment was not used to select model hyperparameters.

**Failure alternatives:**
- Leakage found: discard metrics and retrain from a clean split; do not patch test results.
- Model worse than simple prior baseline: keep the simpler baseline/logistic model or report the limitation honestly; do not claim good predictive skill.
- Too little training data after warm-up: reduce unnecessary features/window lengths, not the leakage protections.

### Gate 4 — MLflow and model artifact lifecycle

**Deliverables:** real initial run, subsequent run, model artifacts, manifests and active model pointer.

**Automated checks:**
- Two genuine MLflow runs exist with parameters, metrics, data version and artifacts.
- Model loads from saved artifact in a fresh process.
- SHA-256 matches the manifest.
- Training cutoff and data hash are populated.
- `/ready` can identify the serving model version.

**Human review:** open MLflow UI; inspect run lineage, metrics, data revision and artifacts; verify model can be reloaded without the training process.

**Failure alternatives:**
- MLflow backend unavailable: use its configured persistent local tracking store only as a temporary development fallback, then restore the required persistent MLflow server before acceptance.
- Artifact reload fails: reject artifact, preserve incumbent and fix serialization/environment mismatch.

### Gate 5 — Student REST API

**Deliverables:** all five required endpoints, Pydantic schemas, Prometheus exposition and local docs.

**Automated checks:**
- `/health` returns 200 when process is alive.
- `/ready` returns 503 before model/dependencies are ready and 200 after.
- `/prediction/latest` returns 404 before any attempt, then exact last envelope.
- `/agent/status` contains required fields.
- `/metrics` contains every required metric name.
- No endpoint exposes instructor credentials.

**Human review:** manually call each endpoint, inspect JSON schema and API logs, restart API, and verify model version consistency.

**Failure alternatives:** keep the API minimal; do not spend time on a UI. Fix contract/schema correctness before adding optional endpoints.

### Gate 6 — Replay listener, mock server and idempotent submission

**Deliverables:** local API mock/fixtures; poller; event state machine; session/bars identity verification; outbox; exact payload hashing; receipt persistence; offline no-network guard.

**Automated checks:**
- WAITING causes no submission.
- OPEN processes one new event.
- Repeated same OPEN poll does not create a second prediction.
- Mismatched event/as-of snapshot is discarded and re-polled.
- CLOSED creates no new payload.
- FINISHED stops prediction polling and settles matured metrics.
- Same payload is retried after timeout/503/429.
- 401/403/422/409 are handled as contract/configuration failures.
- Restart with pending payload reuses exactly the same bytes.
- Accepted event is never resubmitted with a new payload.
- Offline mode produces zero central API calls.

**Human review:** inspect mock request log, state transitions, JSONL evidence, receipt record and DB row before/after restart. Verify the event uniqueness constraint.

**Failure alternatives:**
- Polling blocks while training: move training to a separate worker/process.
- Duplicate predictions: add DB uniqueness and transactional outbox; do not rely on in-memory flags.
- Timeout ambiguity: retry exact saved payload, never recompute.
- Instructor mock unclear: implement only the published contract and document the assumption; do not invent new endpoints.

### Gate 7 — Drift, retraining and model promotion/rejection

**Deliverables:** drift statistic, episode state machine, retraining trigger, blocked retry, candidate quality gate, actual promotion, rejection and fallback evidence.

**Automated checks:**
- `DRIFT_CHECK` is recorded for each processed event.
- Data-quality errors are not mislabeled as statistical drift.
- New actionable alert initiates retraining automatically.
- Insufficient label count creates a blocked attempt and later retries automatically.
- Passing fixture promotes candidate into actual serving pointer.
- Failing fixture rejects candidate and incumbent continues serving.
- Model pointer switch is atomic and rollback works.
- Candidate/incumbent are evaluated on identical chronological data.

**Human review:** inspect fixed thresholds in code and DECISIONS.md; review actual measured values in both promotion and rejection traces; make one API prediction after promotion and one after rollback.

**Failure alternatives:**
- Drift false positives: use transformed features, minimum sample windows and alert episodes; do not simply turn the detector off.
- Candidate never passes: keep incumbent; demonstrate rejection as required and document the result.
- Insufficient labels: persist blocked state and retry on maturation; do not train on unlabeled outcomes.
- Model reload breaks serving: rollback pointer to last known-good artifact.

### Gate 8 — Prometheus, Grafana, Alertmanager and Slack

**Deliverables:** real scraping, dashboard, alert rules, Alertmanager route, real test alert and redacted evidence.

**Automated checks:**
- Prometheus target is UP.
- All required metric names are present.
- Grafana dashboard loads from provisioning files.
- Alert rule fires under a controlled fixture.
- Alertmanager delivers to configured Slack destination.

**Human review:** inspect dashboard panels and labels; confirm alert arrived in the correct Slack channel; verify webhook is absent from Git, logs and screenshots.

**Failure alternatives:**
- Slack webhook missing: ask instructor for approved test access or use an approved personal test workspace; do not substitute a console log.
- Alert not firing: verify Prometheus rule evaluation, label matching, grouping and Alertmanager route.
- Grafana memory pressure: reduce retention/scrape frequency; retain the required data and panels.

### Gate 9 — Docker Compose and end-to-end persistence

**Deliverables:** Dockerfiles, Compose file, health checks, volumes, resource limits, environment config and operating instructions.

**Automated checks:**
- Fresh `docker compose up --build -d` succeeds.
- All required services reach healthy state.
- `make test` and `make train` work as documented.
- Restart preserves model, database ledger, pending outbox, receipts, evidence and metrics state as configured.
- Compose uses no committed secrets.
- Clean shutdown with `docker compose down` keeps named volumes.
- Instructor API URL window (section 8.5): modal opens on `GET /` when no URL is set; an unauthenticated `PUT` is rejected; a valid URL survives restart and the agent's next poll goes to it.

**Human review:** open the deployed `GET /` in a browser, enter the mock server URL in the modal, and confirm the agent switches to it; run the exact evaluator commands; inspect `docker compose ps`, service logs and volume list; reboot/restart test; verify port exposure.

**Failure alternatives:**
- Memory exhaustion: cap Grafana/Prometheus retention, reduce worker concurrency, lower Postgres buffers and disable nonessential services only after documenting an approved fallback. Do not remove mandatory components.
- ARM image incompatibility: use Buildx multi-platform images or switch to local x86 host; verify every image architecture.
- Startup race: use health checks and bounded retries, not arbitrary long sleeps.

### Gate 10 — GitHub Actions, GHCR and release

**Deliverables:** PR CI, main/release image publication, version tags, image digest, deployment procedure and final repository evidence.

**Automated checks:**
- PR CI runs tests, security scans, Compose validation and image build.
- Main/release workflow publishes versioned image to GHCR.
- Image supports `amd64` and `arm64` if using OCI A1.
- No registry secret is committed.
- Published digest maps to exact Git SHA.

**Human review:** inspect workflow permissions, run logs, GHCR package, tags/digest, repository visibility and instructor read access. Approve production deployment explicitly.

**Failure alternatives:**
- GHCR denied: check package permissions and `GITHUB_TOKEN` scopes; Docker Hub is an approved alternative if configured securely.
- ARM build fails: fix dependency/platform incompatibility or deploy on x86; do not push an untested tag.
- CI flakes: reproduce locally and isolate; do not mark the job `continue-on-error` to force a green badge.

### Gate 11 — Kubernetes bonus

**Deliverables:** Minikube deployment, Services, readiness/liveness probes, config/secret references, persistent storage strategy and a scaling demonstration.

**Automated checks:**
- `kubectl apply` succeeds.
- Pods become Ready.
- Liveness/readiness probes work.
- Service can reach API.
- Scale deployment from 1 to 2 replicas and show both Ready; if using HPA, metrics-server is installed and scaling is demonstrated with a controlled load.

**Human review:** inspect `kubectl get deployments,pods,svc,hpa`, pod events, health probes and scaling evidence. Confirm Kubernetes is not replacing or breaking the mandatory Compose deployment.

**Failure alternatives:**
- Local RAM/CPU insufficient: use a smaller Minikube profile or perform the bonus on the OCI VM only if safe. Do not jeopardize core acceptance.
- HPA metrics not available: demonstrate manual scaling for the deployment bonus if accepted by rubric, and state that autoscaling was not demonstrated. Ask instructor whether manual replica scaling satisfies the scaling points.
- Persistent storage incomplete: do not claim stateful replay suitability; keep Compose as authoritative deployment.

### Gate 12 — Final submission and freeze

**Deliverables:** repository URL, final commit SHA, `submission.json`, model manifest, `challenge.md`, DVC state, MLflow exports, JSONL evidence, prompt log and reproducible commands.

**Automated checks:**
- Fresh build and tests pass from final commit.
- `submission.json` validates and all paths resolve.
- Evidence contains no secrets.
- All mandatory checklist entries have explicit pass/fail evidence.
- Source, thresholds and quality criteria are frozen.

**Human review:** inspect final commit and SHA, run quickstart from a clean environment, verify instructor read access and ensure all evidence can be opened.

**Failure alternatives:** if any mandatory gate is still red, document the failure explicitly and prioritize a truthful operationally safe submission; never fabricate a passing screenshot, prediction receipt or metric.

---

## 13. Test matrix and failure-injection catalogue

Use local mock responses only during development. The mock must implement the documented contract sufficiently to test the student client; it must not be confused with the instructor's real API.

### Data and feature tests

- Required columns missing/extra; wrong types; invalid ISO dates.
- Duplicate dates; unsorted dates; legitimate weekend/holiday gaps.
- NaN/Inf prices; zero or negative OHLC; high below open/close; low above open/close; negative/fractional volume.
- Zero volume accepted, because the contract explicitly permits it.
- NVDA filter performed before target shift and rolling features.
- Feature row `t` unchanged when rows after `t` are appended to the input data.
- Last target is null; ties map to DOWN.
- No scaler/imputer fitted across train and test.

### API and event tests

- WAITING, OPEN, CLOSED and FINISHED phases.
- Polling interval from server and fallback to configured poll interval.
- Unknown additive session response keys ignored.
- Identity mismatch and stale event rejected.
- Duplicate event and same event poll idempotence.
- Same event conflicting payload blocked.
- 201 accepted; identical 200 retry returns original receipt.
- 401, 403, 409, 422, 429 with Retry-After, 503 and transport timeout.
- Deadline reached while retrying.
- Restart before submit; restart after submit timeout; restart after central acceptance but before receipt persistence.
- No accepted state without receipt.

### Model lifecycle tests

- PSI below and above threshold.
- Too-small drift window.
- Data validation failure does not count as drift.
- Performance metric unavailable before minimum matured labels.
- Alert episode does not create duplicate retraining requests.
- Insufficient labels blocks and auto-retries later.
- Candidate fails Brier gate and incumbent remains active.
- Candidate passes all gates and becomes serving model.
- Artifact hash mismatch fails promotion.
- Model load error rolls back to prior champion.

### Monitoring and persistence tests

- Prometheus scrapes API/worker and sees required metric names.
- Test data-quality alert fires.
- Test drift alert fires.
- Slack receives one test alert; no token appears in logs.
- `docker compose restart` preserves Postgres rows, pending outbox, MLflow artifact and JSONL evidence.
- `docker compose down` preserves named volumes; a destructive volume removal is not used in acceptance.

### Acceptance test scenarios

1. Clean offline startup, train, log MLflow run and serve a local prediction.
2. Offline run while central client is patched to fail on any network access; run still succeeds.
3. Replay mock WAITING warm-up, followed by a valid OPEN event; exactly one accepted mock prediction.
4. Same event polled multiple times; no duplicate prediction.
5. Invalid bars cause `ABSTAINED / INVALID_DATA`, raw snapshot preserved, no fabricated row.
6. Drift is detected on a controlled fixture; retraining starts; passing candidate is promoted.
7. Separate controlled fixture causes candidate rejection; incumbent stays active.
8. Restart while a prediction is pending; exact same payload is retried.
9. Alertmanager delivers Slack alert.
10. Complete Compose fresh build and test suite pass.

---

## 14. Four-hour execution strategy

The assignment's 240-minute limit is aggressive. The highest risk is trying to build an elaborate model or UI before the unattended event path and evidence contracts work. Do not spend lab time on a customer UI. Pre-install and verify tools beforehand if the instructor permits setup preparation, but respect the instructor's rules on what work can be completed before the timed lab.

### Recommended 240-minute allocation

| Time | Priority | Expected result |
|---|---|---|
| 0–15 min | Plan + repo + environment | Initial plan/commit, env works, issue/branch checklist |
| 15–35 min | Data + DVC | NVDA-only file, validation, two DVC snapshots, hashes |
| 35–60 min | Model + evaluation | Baseline and selected supervised model, chronological metrics, artifact |
| 60–75 min | MLflow | Two real runs, artifact, manifest, champion pointer |
| 75–100 min | API | Five local endpoints + metrics response |
| 100–135 min | Agent/replay | Mock polling, event identity, durable outbox, exact payload and receipt logic |
| 135–155 min | Drift/retraining | Trigger, insufficient-data block, candidate pass/reject and fallback tests |
| 155–175 min | Monitoring/Slack | Prometheus scrape, basic Grafana dashboard, actual Slack test alert |
| 175–205 min | Docker/CI | Compose fresh build, volumes, GitHub Actions tests/build and GHCR publication |
| 205–225 min | End-to-end + challenge | Acceptance tests, individualized exercise, `challenge.md` |
| 225–240 min | Final audit/submission | Clean status, final push, final SHA, `submission.json`, evidence check |

### Bonus handling

Do not consume required-component time for Kubernetes. Prepare manifests and tool installation beforehand if permitted. Attempt Gate 11 only when Gates 0–10 are green. If the required solution is unstable at minute 205, skip the bonus and protect core marks. A broken Kubernetes demo is worse than a stable required Compose deployment.

### Priority order if time is running out

1. Correct prediction contract and no leakage.
2. Reliable event processing, idempotent submission and receipt evidence.
3. Data validation and DVC.
4. MLflow and real model artifact.
5. Docker Compose and persistent state.
6. Required metrics + actual Slack alert.
7. CI image build/publication.
8. Kubernetes bonus only after the above.

This priority does not make any required technology optional; it is a risk-based order for allocating the four-hour window.

---

## 15. Windows software and setup checklist

The assignment assumes Docker, Git and network access are already available. The current ChatGPT execution environment is isolated from the user's Windows desktop, so this plan cannot inspect installed applications on that desktop or install software into it. Verify each item on the actual laptop before the timed lab.

### 15.1 Install on Windows

| Software | Needed? | Use | Official download |
|---|---|---|---|
| Git for Windows | Mandatory | Branches, commits, PR workflow | https://git-scm.com/download/win |
| Python 3.12 (64-bit) | Mandatory | ML, API, agent and tests | https://www.python.org/downloads/windows/ |
| Docker Desktop | Mandatory | Docker Engine + Compose | https://www.docker.com/products/docker-desktop/ |
| WSL 2 | Recommended for Docker Desktop | Linux container backend | https://learn.microsoft.com/windows/wsl/install |
| VS Code | Recommended | Editing/debugging | https://code.visualstudio.com/ |
| GitHub CLI (`gh`) | Optional but useful | Local PR/release commands | https://cli.github.com/ |
| `uv` | Recommended | Fast locked Python dependency management | https://docs.astral.sh/uv/ |
| `kubectl` | Bonus only | Kubernetes control | https://kubernetes.io/docs/tasks/tools/ |
| Minikube | Bonus only | Local Kubernetes cluster | https://minikube.sigs.k8s.io/docs/start/ |

Prometheus, Grafana, Alertmanager, Postgres and MLflow should run as Compose containers; do not install each one manually on Windows unless needed for debugging.

### 15.2 Verify installation

Open PowerShell:

```powershell
git --version
python --version
py -0p
docker --version
docker compose version
wsl --status
```

Bonus verification:

```powershell
kubectl version --client
minikube version
```

### 15.3 Optional Windows package-manager commands

Only run these on the user's laptop after reviewing the installation prompts and confirming the package IDs in the Windows Package Manager source:

```powershell
winget install --id Git.Git -e
winget install --id Python.Python.3.12 -e
winget install --id Docker.DockerDesktop -e
winget install --id Microsoft.VisualStudioCode -e
winget install --id GitHub.cli -e
```

Bonus-only:

```powershell
winget install --id Kubernetes.kubectl -e
winget install --id Kubernetes.minikube -e
```

Reboot/sign out if requested, enable the WSL 2 backend in Docker Desktop, and verify `docker compose version` before the lab. Do not install Kubernetes during the core four-hour window.

### 15.4 Python dependency set

Use a pinned lockfile. Expected direct dependencies include:

- `pandas`, `numpy`, `scikit-learn`, `joblib`;
- `fastapi`, `uvicorn`, `pydantic`, `httpx`;
- `mlflow`, `psycopg[binary]` or compatible Postgres driver;
- `dvc` and the selected remote backend plugin if one is used;
- `prometheus-client`;
- `pytest`, `pytest-cov`, `ruff`;
- `requests` only if used consistently; prefer one HTTP client abstraction.

Optional controls: `pip-audit`, `mypy` or `pyright`, `gitleaks`, `trivy`. Pin tested versions and ensure the same lock resolves on `linux/amd64` and `linux/arm64` before choosing OCI A1.

---

## 16. One-week hosting runbook

### 16.1 OCI Always Free VM path

1. Create/verify an OCI account and choose a home region with suitable A1 capacity. Resource creation must be in the account's home region for Always Free eligibility.
2. Provision an Ubuntu ARM64 Ampere A1 VM within the current Always Free allocation (currently documented as equivalent to 2 OCPUs and 12 GB RAM). Do not exceed free limits.
3. If the console reports out-of-host-capacity, try another availability domain in the same home region or try later; do not assume a VM exists until provisioning succeeds.
4. Configure SSH keys. Do not expose password SSH.
5. Allow inbound SSH only from a trusted source IP where possible. Do not expose database, Prometheus, Grafana or MLflow ports publicly.
6. Install Docker Engine and the Compose plugin on the VM using the official Ubuntu instructions.
7. Clone the student's repository and check out the exact approved commit/tag.
8. Create the `.env` on the VM using a secure editor; do not copy secrets into shell history or Git.
9. Create persistent directories/volumes for Postgres, MLflow artifacts, models, DVC cache and evidence.
10. Run offline mode first and verify health, model, metrics, dashboard and Slack test.
11. Only switch to replay mode when the instructor provides URL/token/session ID and the human has approved the final configuration.
12. During the one-week period, monitor disk usage, memory, uptime, logs and cost/usage dashboard.
13. At end of replay, export evidence, stop the stack and delete any non-Always-Free resources. Keep only what is needed for grading.

**ARM64 acceptance is a blocker before committing to this host.** Build and run the exact image on ARM64 before the week starts. A successful `amd64` laptop run does not prove that the OCI A1 deployment will work.

### 16.2 Keep ports private

Recommended default:

- SSH (22): restricted source IP.
- Student API (8000): bind to localhost or block at firewall; use SSH port forwarding for inspection.
- Grafana (3000), Prometheus (9090), MLflow (5000), Postgres (5432): internal Compose network only.
- Outbound HTTPS (443): required for instructor API, Slack, GHCR and package access.

No inbound port is needed for the agent to poll the instructor API. If the instructor explicitly needs access to the student API, request the exact requirement and expose only the necessary endpoint with authentication and TLS.

The instructor API URL window (section 8.5) does need the instructor to reach `GET /` from a browser. Expose only the student API through a TLS reverse proxy (e.g. Caddy with automatic HTTPS) and require `CONFIG_ADMIN_TOKEN` for `PUT /config/market-api`. Grafana, Prometheus, MLflow and Postgres stay internal.

### 16.3 Local laptop fallback

If free VM provisioning fails:

- Run the exact same Compose file on Docker Desktop.
- Disable sleep and hibernation for the replay period; keep the laptop on power.
- Keep a stable internet connection.
- Bind API and dashboards to localhost.
- Back up persistent volumes/evidence to a second location before and after replay.
- Confirm the agent recovers after container restart and a brief network interruption.

The laptop configuration previously shared for this project has 12 GB RAM. The full Compose stack plus a local Kubernetes cluster can compete for memory. For local operation, cap container memory, keep Prometheus retention modest, avoid parallel model-training jobs, and do not run Minikube at the same time as the complete monitoring stack. Prefer the OCI VM for the one-week continuous run if it passes the ARM64 preflight; use the laptop for development and the Minikube bonus separately.

This is genuinely no additional hosting cost, but availability depends on the laptop staying powered and online.

### 16.4 Paid fallback only with approval

If continuous operation is critical and the free VM is unavailable, choose a small VM for one week, estimate the full cost including disk, egress, IP and backups, set a spending alert, and schedule deletion. A short paid VM can be cheaper than the time lost trying to adapt an incompatible free tier. Do not create it without explicit approval.

---

## 17. Risk register

| Risk | Likelihood/impact | Prevention | Detection | Fallback |
|---|---|---|---|---|
| Wrong/mixed dataset | High/high | Filter NVDA before transforms; hash source | Row/ticker/schema assertions | Stop and ask for correct instructor CSV |
| Label/feature leakage | Medium/critical | Causal features; chronological split; fold-local preprocessing | Mutation test and date audit | Discard run and rebuild evaluation |
| Market API malformed snapshot | Expected/high | Strict validation; preserve raw snapshot | Validation counters and evidence event | Abstain `INVALID_DATA`; wait for next event |
| Snapshot correction | Expected/high | Authoritative date upsert; immutable snapshots | Compare snapshot hashes and changed dates | Recompute features/labels from current canonical view |
| Duplicate event/submission | Medium/critical | DB uniqueness + transactional outbox | Duplicate-event test | Reuse same payload/receipt; never forecast twice |
| Network timeout after accept | Medium/high | Exact payload persisted before POST | Pending/receipt reconciliation | Retry identical payload only |
| Retrain blocks poller | Medium/high | Separate worker | Poll latency and deadline monitor | Queue retrain; continue event listener |
| False drift alert | Medium/medium | Transformed features, min samples, thresholds | Compare alert stats against fixture | Episode dedupe; retain incumbent if candidate fails |
| Candidate overfits | High/high | Same chronological holdout, Brier gate | Candidate/incumbent paired evaluation | Reject and keep incumbent |
| Promotion breaks serving | Low/critical | Immutable artifacts, atomic pointer, smoke test | `/ready`, inference smoke test | Roll back to prior artifact |
| Local state lost | Medium/critical | Named volumes and backup | Restart persistence test | Restore volume/backup; do not claim receipt without receipt |
| Slack notification failure | Medium/high | Test webhook before freeze | Delivery error + alert backlog | Approved alternate workspace/route; instructor approval needed |
| OCI ARM64 mismatch | Medium/high | Multiarch build and preflight test | Deploy smoke test on A1 | Local x86 deployment or approved paid x86 VM |
| Free cloud capacity unavailable | Medium/high | Provision early | VM create attempt | Laptop Compose or approved paid VM |
| Cloud cost unexpectedly incurred | Low/high | Always Free limits, billing alerts, no extra resources | Usage/billing console | Stop/delete nonfree resources immediately |
| Secrets leaked to Git/logs | Medium/critical | `.env` ignore, redaction, least privilege | Gitleaks/secret scan | Rotate secret and clean repository history |
| Four-hour deadline exceeded | High/high | Preinstall/preplan; strict priorities | Minute checkpoints | Skip bonus/UI; protect core mandatory gates |

---

## 18. Required documentation and submission artefacts

### 18.1 `README.md`

Must explain:

- What the service does and what it does not do.
- Architecture diagram and service boundaries.
- Setup prerequisites.
- Offline quickstart.
- `make train`, `make test`, Compose start/stop/log commands.
- Replay configuration without showing real credentials.
- API endpoints.
- Model features/evaluation and limitations.
- DVC and MLflow reproduction paths.
- Monitoring/Slack setup.
- Failure handling and operational runbook.

### 18.2 `PLAN.md`

- Initial implementation plan and evolution.
- Gate order and time management.
- Task branches/PRs and evidence.
- Deviations from the original approach and why.

### 18.3 `DECISIONS.md`

Record alternatives and rationale for:

- Model family/features/evaluation split.
- DVC remote and data snapshot policy.
- MLflow backend/artifact storage.
- Agent process boundaries and database/outbox.
- Drift statistics, thresholds and minimum samples.
- Retraining/promotion/rejection/fallback gates.
- Retry/deadline handling.
- Deployment/host decision.
- Security and port exposure.
- Kubernetes bonus scope.

### 18.4 `challenge.md`

Record the individualized engineering exercise issued during the lab:

- Exact challenge statement.
- Diagnosis/hypothesis.
- Files/commits changed.
- Commands/tests run.
- Actual output/evidence.
- What failed and how it was fixed.
- Final result and limitations.

Do not invent the challenge before the instructor issues it.

### 18.5 `prompts.jsonl`

Record each substantive AI-assisted interaction with the prompt, response or transcript path, parent ID, decision accepted/rejected/modified, verification command and evidence reference. Record unsuccessful attempts and corrections. Redact API credentials and unrelated personal data. Do not include hidden chain-of-thought. If no AI was used for a task, document the equivalent engineering hypotheses and verification steps rather than fabricating a prompt.

### 18.6 `submission.json`

Must include:

- `roll_no`
- `repo_url`
- `challenge_path`
- `plan_path`
- `compose_path`
- `test_command`
- `train_command`
- `evidence_path`
- `prompt_log_path`
- `model_manifest_path`
- `ci_workflow_path`

The final commit SHA is submitted outside `submission.json` because a commit cannot contain its own hash. Ensure every path resolves and evidence outside Git is accessible to the evaluator.

---

## 19. Open questions to resolve

These questions are intentionally recorded in the plan rather than guessed. They should be answered by the owner or instructor at the relevant gate.

### Questions for you (project owner)

1. What exact `ROLL_NO` must be used? It must remain a string and preserve leading zeroes.
2. What is the target student repository URL/owner? Should the assignment template be used to create `nvda-<ROLL_NO>` under your GitHub account?
3. Can the GitHub integration be connected with write access to that target repository so branches and PRs can actually be created and managed? If not, should the work remain as local files/commands until you push it yourself?
4. Is the one-week hosting budget strictly **USD 0**, or can a small paid VM be used only if OCI Always Free provisioning is unavailable?
5. Can you create an OCI account and use its Always Free A1 capacity? Which home region is available in your account?
6. Do you have a Slack workspace/channel and permission to create an incoming webhook, or should the instructor-approved Slack destination be used?
7. What exact dates cover the replay/one-week availability period? The VM should be provisioned and tested before the session.
8. Is Git, Python, Docker Desktop and WSL2 already installed on the actual Windows laptop? This environment cannot directly inventory the Windows device.
9. Do you want Kubernetes bonus work run on local Minikube or on the cloud VM? Local Minikube may consume significant laptop resources.

### Questions for the instructor / assignment owner

1. **`trained_through` ambiguity:** should the field mean the latest feature-row date or the latest underlying observation date used to compute training labels? The worked example and prose appear inconsistent.
2. **Adjusted price basis:** confirm whether the supplied `all_stocks_5yr.csv` is the intended file and whether OHLC/volume are already on the required split/dividend-adjustment basis. Student must not adjust a second time.
3. **Data file identity:** confirm the uploaded seven-column multi-ticker file is the correct development CSV, with `Name` being the ticker field, and that students are expected to filter NVDA.
4. **DVC evaluator access:** is a packaged DVC cache in the repository/evidence acceptable, or must the student provide an externally accessible DVC remote?
5. **Slack test access:** confirm the approved Slack workspace/destination and how actual delivery should be evidenced.
6. **Kubernetes scaling bonus:** does manually scaling a Deployment from one to two replicas count for the scaling portion, or is an HPA-based autoscaling demonstration required?
7. **Student API exposure:** confirm that local student endpoints do not need to be publicly reachable during replay, as the document says no public inbound connection to the student laptop is required.
8. **Model baseline details:** confirm whether any additional reporting is required beyond the documented Brier baseline and the listed accuracy/balanced accuracy/coverage measures.
9. **Replay evidence cutoff:** confirm how the `evidence_deadline_utc` is exposed and whether any session-level evidence can be sent after FINISHED as described.

### Safe defaults while awaiting answers

- Use the student's exact roll number once provided; never hardcode a guessed one.
- Keep `trained_through` semantics explicit in the internal manifest and block final replay readiness until instructor clarification.
- Use the supplied CSV without external enrichment or a second adjustment.
- Package the DVC cache as a fallback while seeking an accessible remote.
- Use a test Slack workspace only if the assignment owner permits it.
- Keep the student API private unless the instructor explicitly requests public reachability.
- Treat Kubernetes HPA as the stronger bonus demonstration; if it cannot be completed reliably, report manual scale only and do not claim autoscaling.

---

## 20. Current execution blockers and honest status

As of the preparation of this plan:

- The supplied README/student pack and CSV have been inspected and the dataset profile above has been recalculated.
- The public template repository has been reviewed through its available web content. It contains the assignment README and an environment example file (`env.example.txt`); it does not provide an application skeleton, tests, Docker Compose stack, workflows, trained model or local mock. Create the project structure and implementation yourself.
- The final project should use the exact required filename `.env.example`; do not copy a real `.env` into the repository.
- The README/Markdown review found no obvious HTML-comment instructions, hidden CSS text, zero-width Unicode strings or prompt-injection-style directions. The CSV is typed numeric/date/ticker data and the text-cell scan did not find prompt-like strings or suspicious embedded URLs/scripts. This is a practical content inspection, not a claim that arbitrary steganographic content can be ruled out mathematically.
- The dataset review confirms 619,040 rows, 505 tickers and 1,259 NVDA rows; the NVDA subset has no missing values, duplicate dates or OHLC relationship violations in the checks performed. Its 1,258 known labels comprise 680 UP and 578 DOWN; the final row is unlabeled.
- A direct `git clone` from this execution environment failed because GitHub DNS/network access was unavailable.
- The current execution environment has Git and Python, but does not have Docker CLI/Engine or GitHub CLI installed.
- This execution environment is not the user's Windows desktop. It cannot inspect the user's installed software, install applications on the laptop, configure their cloud account, create their Slack webhook, or access their local credentials.
- The GitHub connector has been suggested but is not yet confirmed as connected with repository write permissions.
- No commits have been pushed, no remote branches or PRs have been created/merged/closed, no cloud VM has been provisioned, and no software has been installed on the user's device.

These are execution/access blockers, not completed actions. Once GitHub write access and the target repository are available, execute the branch/PR plan task-by-task with the human gate approvals described above. Do not claim a task is committed, merged, deployed or verified until the corresponding GitHub/cloud/test evidence exists.

---

## 21. Reference links

### Assignment source

- Public template: https://github.com/hammadmajeed/mlops_fall_26_open_lab

### Hosting platform documentation checked for this plan

- Render free service limitations (15-minute idle spin-down, ephemeral filesystem, no free persistent disks/background workers): https://render.com/docs/free
- Render Docker hosting and paid service starting points: https://render.com/hosting/docker
- Vercel Functions limits and execution duration: https://vercel.com/docs/functions/limitations
- Vercel maximum duration configuration: https://vercel.com/docs/functions/configuring-functions/duration
- Oracle Cloud Always Free resources and A1 limits: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Oracle Cloud Free Tier overview: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm
- Google Cloud Free Tier compute limits: https://docs.cloud.google.com/free/docs/free-cloud-features
- Koyeb instance/free-service limitations: https://www.koyeb.com/docs/reference/instances
- GitHub Actions billing/usage: https://docs.github.com/en/actions/concepts/billing-and-usage

### Software documentation

- Docker Desktop: https://docs.docker.com/desktop/setup/install/windows-install/
- Docker Compose: https://docs.docker.com/compose/
- Python: https://www.python.org/downloads/
- DVC: https://dvc.org/doc
- MLflow: https://mlflow.org/docs/latest/
- FastAPI: https://fastapi.tiangolo.com/
- Prometheus: https://prometheus.io/docs/introduction/overview/
- Grafana: https://grafana.com/docs/grafana/latest/
- Alertmanager: https://prometheus.io/docs/alerting/latest/alertmanager/
- Minikube: https://minikube.sigs.k8s.io/docs/

---

## 22. Final definition of done

The project is ready for replay only when all of the following are true:

- [ ] Student repository is named `nvda-<ROLL_NO>` and instructor can read it.
- [ ] Initial plan, meaningful commits, branches and PR history are preserved; no AI co-author trailers were added.
- [ ] NVDA-only data is validated, hashed and versioned with two reproducible DVC snapshots.
- [ ] Feature and label generation is causal; final visible row remains unlabeled until next bar.
- [ ] Supervised model has chronological out-of-sample evaluation and probability metrics.
- [ ] MLflow contains genuine initial and subsequent runs and reloadable artifacts.
- [ ] Model manifest identifies exact artifact hash, data version, training cutoff and run ID.
- [ ] FastAPI provides all five required endpoints.
- [ ] Offline mode works without market credentials and provably makes no instructor API calls.
- [ ] Replay agent starts automatically and survives restarts.
- [ ] Prediction outbox stores exact payloads before sending; retry is idempotent; receipt required for accepted status.
- [ ] Agent sends required central operational evidence and stores receipts.
- [ ] Drift checks are measured and recorded; actionable alert automatically triggers retraining.
- [ ] Insufficient-label retraining is persisted and retried automatically later.
- [ ] Both candidate promotion and candidate rejection are demonstrated; incumbent fallback works.
- [ ] Prometheus scrapes actual metrics; Grafana dashboard is provisioned; Alertmanager sends a real Slack alert.
- [ ] Compose starts with the documented command, uses persistent volumes and environment-based configuration.
- [ ] GitHub Actions runs PR tests/builds and publishes a versioned GHCR/Docker Hub image after approved main/release build.
- [ ] Fresh-build test suite passes.
- [ ] `challenge.md`, `prompts.jsonl`, `submission.json`, evidence and model manifest are complete and honest.
- [ ] Kubernetes bonus is demonstrated with health probes and scaling, if and only if all required gates pass.
- [ ] Final commit SHA is recorded outside `submission.json`; secrets are not exposed; frozen source/policy is unchanged during replay.

**The grade depends on executed behaviour and retrievable evidence, not on the presence of filenames or statements that a component exists.**
