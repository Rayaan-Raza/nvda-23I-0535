# DECISIONS: Architecture Decision Record

Every major decision is recorded with eight fields: problem, why it is needed,
implementation, alternatives, why this choice, what could go wrong, tests, and
effect on grading and reproducibility.

**Category labels**

- **[M]** Mandatory assignment requirement
- **[R]** Recommended engineering implementation
- **[A]** Assumption requiring confirmation
- **[O]** Optional improvement or bonus

**Status values**

- `Accepted`: approved at a gate
- `Proposed`: awaiting approval
- `Superseded`: replaced by a later decision

After the replay freeze, decisions marked *frozen* must not change.

---

## D-001 Prediction target and label definition
**[M] · Accepted (Gate 0)**

| Field | |
|---|---|
| Problem | Define exactly what the model predicts and how ground truth is derived. |
| Why needed | The instructor scores `probability_up` against UP/DOWN outcomes. A mismatch would invalidate every metric. |
| Implementation | Rows are sorted by date **after** filtering to NVDA. `y_t = 1` iff `close[t+1] > close[t]`; ties and declines give `0`. The last row's label is null (pandas `Int64`, NA). `direction = "UP"` iff `p > 0.5`. |
| Alternatives | ≥ instead of > (would contradict the contract); returns regression (not what is asked). |
| Why this | It is exactly the contract. |
| What could go wrong | Shifting before filtering (cross-ticker leakage), dropping the null last row too early, or float-equality ties. |
| Tests (G2/G3) | Hand-worked 5-session fixture; tie cases (12 real ties) map to DOWN; last row stays null; two-ticker fixture shows no label crosses tickers; totals are 680/578. |
| Grading effect | Supports ML design (15). Wrong labels would corrupt the replay Brier skill. |

## D-002 Explicit offline and replay modes
**[M] · Accepted (Gate 1)**

| Field | |
|---|---|
| Problem | Development must never touch the instructor API. Replay must run unattended. |
| Why needed | The README forbids contacting the central API from offline mode. Replay must start on its own with Compose. |
| Implementation | `DATA_MODE` is selected only through the environment (`config.Settings`). Replay fails fast if URL, token or session is missing. From Gate 6, the HTTP client is chosen by dependency injection, and a socket-level guard blocks the instructor host in offline mode. |
| Alternatives | A runtime flag in the API (risky); a separate codebase for each mode (drift between them). |
| Why this | The boundary is enforced in code and tested. One image serves both modes. |
| What could go wrong | A default of `replay`, or credentials leaking into logs. |
| Tests | G1: offline starts without credentials, replay fails fast, secrets are masked. G6: zero central calls in offline mode. |
| Grading effect | Required by the contract. Prevents accidental contact with the central API. |

## D-003 Process split: API and agent are separate processes and containers
**[R] · Proposed (Gate 5/6)**

| Field | |
|---|---|
| Problem | Retraining or slow I/O must not block polling or the inspection endpoints. |
| Why needed | The event window defaults to 90 s. A blocked poller means a missed event and a Brier loss of 1. |
| Implementation | One image with two entrypoints: `api` (FastAPI) and `agent` (poller and orchestrator). Training runs in a subprocess launched by the agent. The database is the shared source of truth. |
| Alternatives | One process using threads (the GIL and a crash can take down both); Celery/Redis (an extra service with no clear benefit). |
| Why this | Simple isolation that needs no new infrastructure. |
| What could go wrong | Inconsistent state between the two processes. Mitigation: all state lives in Postgres, written in transactions. |
| Tests | G7: polling continues while training runs. G9: a restart of either container is recovered. |
| Grading effect | Agent and orchestration (15); Compose (6). |

## D-004 PostgreSQL ledger and transactional outbox
**[R] · Proposed (Gate 6)**

| Field | |
|---|---|
| Problem | A prediction must be submitted exactly once per event, even across timeouts and restarts. |
| Why needed | The contract returns 409 for a conflicting second payload, and an event may never be marked accepted without a receipt. |
| Implementation | Unique key `(session_id, roll_no, event_id)`. The exact payload bytes and their hash are committed **before** the POST. Retries resend the same bytes. Receipts are stored in their own transaction. |
| Alternatives | SQLite (fine for one process, awkward with two containers); in-memory flags (lost on restart). |
| Why this | Durable, concurrent, and doubles as the MLflow backend, so no extra service is needed. |
| What could go wrong | A crash after the POST but before the receipt is saved. Mitigation: an identical retry returns the original receipt (contract 200). |
| Tests | G6: retry matrix, restart with a pending row, unique constraint. |
| Grading effect | Idempotent submissions (5); evidence delivery (4). |

## D-005 Hosting for the one-week replay
**[R]/[A] · Accepted (Gate 0)**

| Field | |
|---|---|
| Problem | The full stack must run unattended for about a week at zero cost. |
| Why needed | The agent must keep polling with no human present. |
| Implementation | **Primary:** OCI Always Free A1 (checked 2026-12-05: 2 OCPU / 12 GB in the home region; 200 GB block storage; 10 TB/month egress) with multi-arch images and an ARM64 preflight. **Fallback:** Compose on the laptop with sleep disabled and volumes backed up. No inbound ports except SSH from the owner's IP. |
| Alternatives | Vercel (serverless, no long-running worker); Render/Koyeb Free (they sleep, have ephemeral disks and no workers); a paid VM (needs budget approval). |
| Why this | Free and persistent, and the stack fits in 12 GB. |
| What could go wrong | No A1 capacity; an ARM64 dependency gap; idle reclamation (requires CPU, network **and** memory below 20%; the stack's memory use keeps it above that); laptop sleep or power loss. |
| Tests | G10: multi-arch digest. Before the replay week: ARM64 preflight on the VM. G9: restart persistence. |
| Grading effect | Replay coverage (4) and evidence delivery depend on uptime. |

## D-006 DVC remote that the evaluator can actually reach
**[R] · Accepted (Gate 2, owner chose the in-repo remote 2026-12-05)**

| Field | |
|---|---|
| Problem | A `.dvc` pointer alone does not make the data retrievable. |
| Why needed | The rubric includes "reproducible DVC versions (3)". |
| Implementation | DVC remote `inrepo` → `dvc-remote/` (path relative to `.dvc/`), committed to this public repo, so `git clone && dvc pull` works with no credentials. Objects are marked `binary` in `.gitattributes` so Git never rewrites their bytes. DVC analytics are disabled. Size: raw 29.6 MB + v1 43.6 KB + v2 55.4 KB. |
| Alternatives | An S3 or Google Drive remote (needs credentials, so the evaluator cannot read it); the CSV in plain Git (no versioning semantics). |
| Why this | Zero accounts and verifiable retrieval. |
| What could go wrong | Repository size. Whether the instructor accepts an in-repo remote (open question). Found while building: DVC silently skips `.dvc` files under git-ignored directories, so the root `.gitignore` must not ignore `data/raw/`. DVC now writes the per-directory `.gitignore` files. |
| Tests | G2: delete the cache, run `dvc pull`, and the hashes match for v1 and v2. |
| Grading effect | Data pipeline (10). |

## D-007 Scale-free features only
**[R] · Accepted (Gate 3)**

| Field | |
|---|---|
| Problem | The dev data (2013–2018) and the replay data (2025) differ in price level by more than 10× because of the 2021 and 2024 splits. |
| Why needed | Raw price or volume levels would push the model out of distribution and trigger false drift. |
| Implementation | `features/build.py`, schema `nvda-features/1.0` (15 columns, SHA-256 fingerprint recorded with every report): returns over 1/2/5/10 sessions, intraday return, range/close, close location within the bar (0.5 for a flat bar), overnight gap, std of 1-session returns over 5/10/20, close/SMA(5/10/20)−1, and `log((volume+1)/(median20(volume)+1))`. All windows are trailing; the first 20 rows are warm-up and are dropped, never imputed. Scaling happens inside each fold's Pipeline. No `log1p(volume)`, no calendar features, no raw prices. |
| Alternatives | Raw prices with scaling (scale-dependent); a large indicator library (over-fitting on about 1.2k rows). |
| Why this | Invariant to splits and easy to explain. |
| What could go wrong | Too little signal, a real limit of daily direction prediction. Results are reported honestly against the baseline. |
| Tests | `tests/unit/features/test_features.py`: features identical under ×10, ×0.25 and ×1/40 price splits; volume feature stable under a 4× share-count change; truncating, rewriting or appending rows after t never changes features at or before t; hand-computed values; static guard against `bfill`, `center=True`, negative shifts and `fillna(`. A deliberate `shift(-1)` mutation was confirmed to fail 8 tests. |
| Grading effect | Leakage-safe design (5); replay skill (2). |

## D-008 Frozen decision policy (drift and quality-gate thresholds)
**[M] · Proposed (Gate 7) · frozen at replay**

| Field | |
|---|---|
| Problem | The README says criteria are frozen and must not be overridden at runtime, yet the env template mentions drift and gate config. |
| Why needed | Tuning after the freeze is prohibited. |
| Implementation | Thresholds are constants in a versioned policy module. Its SHA-256 is recorded in evidence and in this file at the freeze. Replay mode reads no environment overrides for them. |
| Alternatives | Environment variables (could be changed at runtime, which the README rules out). |
| Why this | The criteria are inspectable, testable and tamper-evident. |
| What could go wrong | Thresholds that fire too often or never. Controlled-shift fixtures are tested before the freeze. |
| Tests | G7: policy hash check; env override ignored in replay. |
| Grading effect | Monitoring and adaptation (15). |

## D-009 `trained_through` semantics
**[A] · Implemented (Gate 4) with the prose default. Instructor confirmation still pending**

| Field | |
|---|---|
| Problem | The README prose says "latest date of any observation used in fitting, including labels". The worked example (as_of 2025-03-06, trained_through 2025-03-05) suggests the latest feature-row date instead. |
| Why needed | It is a required envelope field, and the server checks that it is ≤ `as_of`. |
| Implementation | Default to the prose definition: the latest date of any close used, including the label close (t+1). The manifest records both `max_feature_date` and `max_label_date`. Choosing between them is one function, and the choice is finalized before the freeze. |
| Alternatives | Follow the example and use the feature-row date. |
| Why this | Prose is normative, and both readings satisfy ≤ `as_of`. |
| What could go wrong | The central validator expects the other reading. |
| Tests | `tests/unit/lifecycle/test_training.py`: trained_through equals the last label-observation date and never exceeds as_of (a forged later label date raises). Recorded runs: nvda-v1 trained_through 2017-02-07, nvda-v2 2018-02-07; `TRAINED_THROUGH_RULE` in `lifecycle/train.py` is the single switch. |
| Grading effect | Contract validity of every submission. |

## D-010 CI triggers, tooling and supply chain
**[M]/[R] · Accepted (Gate 1)**

| Field | |
|---|---|
| Problem | Tests and checks must run automatically, with no way to force a green result. |
| Why needed | The README requires GitHub Actions tests and an image build "on push". |
| Implementation | `ci.yml` runs on `push` and `pull_request` with `permissions: contents: read`. Steps: `uv sync --locked` (exact pins from `uv.lock`), Ruff lint and format (including the bandit `S` rules), pytest with warnings treated as errors, a pinned gitleaks scan of full history, and `pip-audit` on the locked set. No `continue-on-error`. Later gates add Compose validation, the image build and GHCR publish (`packages: write` only in the publish job). |
| Alternatives | pip + requirements.txt (slower, weaker lock); pre-commit only (not enforced). |
| Why this | Fast, reproducible and least-privilege. |
| What could go wrong | Scanner false positives. These are triaged and documented, never silenced wholesale. |
| Tests | The CI run on every PR. |
| Grading effect | GitHub Actions tests and build (5); config and secret hygiene (2). |

## D-011 Data snapshot versioning policy (v1 → v2)
**[M]/[R] · Accepted (Gate 2, owner approved 2026-12-05)**

| Field | |
|---|---|
| Problem | The assignment requires an initial and a *changed* DVC snapshot that are meaningful, not an arbitrary edit. |
| Why needed | Rubric: "reproducible DVC versions (3)". The MLflow initial and subsequent runs (Gate 4) need distinct data versions. |
| Implementation | One DVC stage, `prepare`, writes the same path, `data/processed/nvda.csv`. The only difference between versions is `params.yaml: snapshot.through`. **v1** (`data-v1`, label v1) covers bars through 2017-02-07: 1,007 rows, sha256 `4f32dd79…1f11`. It is the initial data release. **v2** (`data-v2`) is the full history through 2018-02-07: 1,259 rows (+252 sessions), sha256 `7d6111d0…7d48`. v1 is a byte-exact prefix of v2, so the release appended sessions and changed no earlier bar. Each version is committed with its `dvc.lock` and manifest and has an annotated tag. The raw CSV is a separate immutable DVC-tracked file. |
| Alternatives | Raw → normalized (two different datasets, not two versions of one). A schema-only change (gives the subsequent model no new data). An arbitrary edit (rejected by the brief). |
| Why this | It models real incremental data arrival, links the DVC versions to the initial and subsequent MLflow runs, and is reproducible with `dvc repro` from the immutable source. |
| What could go wrong | Line-ending translation breaking hashes. This was found and fixed: the manifest is now written with LF, `*.csv` is `-text` and remote objects are `binary`. Tags could be missing in a shallow clone; CI fetches full history and tags. |
| Tests | `tests/integration/test_dvc_snapshots.py`: `dvc get --rev data-v1/v2` from a fresh clone matches each manifest's sha256; v2 appends exactly 252 rows; `dvc status` clean; rebuild reproduces the committed hash; values equal the source rows exactly. |
| Grading effect | Data pipeline and versioning (10). Provides the data lineage for the MLflow runs (Gate 4). |

## D-012 Dependency vulnerability triage: diskcache (CVE-2025-69872)
**[R] · Accepted (Gate 2, owner approved 2026-12-05)**

| Field | |
|---|---|
| Problem | `pip-audit` reports PYSEC-2026-2447 / CVE-2025-69872 / GHSA-w8v5-vhqr-4h9v in `diskcache 5.6.3`. diskcache unpickles cache entries, so an attacker who can write to the cache directory can execute code. |
| Why needed | The audit must stay a blocking check. DVC is mandatory, and every DVC 3.x release depends on `diskcache` via `dvc-data`. 5.6.3 is the latest release and no fix exists. |
| Implementation | DVC lives in its own dependency group and never ships in the runtime image (enforced by `tests/unit/test_dependency_policy.py` using the `uv.lock` closure). CI audits the **runtime** set with zero ignores, and the **dev+dvc tooling** set with exactly one scoped `--ignore-vuln GHSA-w8v5-vhqr-4h9v`. Any other finding fails the job. |
| Alternatives | Leave CI red until upstream fixes it (blocks the project indefinitely). Run DVC outside the lockfile (hides the finding and weakens reproducibility). |
| Why this | Honest, narrowly scoped triage. The shipped artefact is audited strictly. |
| What could go wrong | The cache directory being writable by an attacker on the dev machine or CI runner. That is a single-user laptop and an ephemeral GitHub runner, so an attacker would already need local write access. |
| Tests | The `dependency-audit` CI job (two steps); the dependency-policy unit tests. |
| Review trigger | Remove the ignore as soon as `diskcache` or `dvc-data` ships a fix. Re-check at every gate. |
| Grading effect | Config/secret hygiene and CI checks (DevOps 15). |

## D-013 Model portfolio and leakage-safe evaluation protocol
**[R] · Proposed (Gate 3; C-tuning policy chosen by the owner 2026-12-05)**

| Field | |
|---|---|
| Problem | Choose an initial model for P(close[t+1] > close[t]) and prove it is not worse than the instructor's scoring baseline, without leaking future information. |
| Why needed | Replay skill points (2) are Brier-based against the clipped last-60 UP-rate baseline, and the rubric rewards leakage-safe evaluation (5). |
| Implementation | Three candidates in `models/candidates.py`: the instructor-style clipped last-60 UP-rate baseline, StandardScaler + L2 logistic regression, and a conservatively regularized HistGradientBoosting (fixed seed). Protocol in `models/evaluate.py`: chronological 80/20 split; 5-fold expanding walk-forward CV on the development 80% (min 250 training rows), with a guard that every training label matured on or before the first test session; logreg's C is picked from the fixed grid {1e-4, 1e-3, 1e-2, 1e-1, 1} by mean fold Brier; the supervised model with the lowest mean fold Brier is selected (ties → logreg); only then is every candidate refitted on all development rows and scored once on the holdout. Brier is primary; accuracy, balanced accuracy, log loss, coverage, penalized Brier and calibration bins are reported. DVC stage `evaluate` writes `reports/evaluation/`. |
| Result (data-v2) | 1,238 usable rows (670 UP / 568 DOWN); development 990, holdout 248 (2017-02-13 → 2018-02-06). C=1e-4 chosen. CV mean Brier: logreg 0.2487, constant baseline 0.2509, instructor rolling baseline 0.2517, HGB 0.2621. **Holdout Brier: logreg 0.2463 vs instructor rolling baseline 0.2499 (skill +0.014, ≈0.03 of 2 rubric points)**; the long-run constant prior scores 0.2455. HGB is worse than every baseline. |
| Honest reading | Daily NVDA direction has almost no learnable signal in these features. The best Brier comes from heavy shrinkage toward the long-run UP rate plus tiny feature tilts (all standardized coefficients < 0.004). The selected logreg predicts UP for every holdout row (balanced accuracy 0.50). The advantage over the instructor baseline comes from using the long-run base rate instead of a noisy 60-session window, not from timing. Nothing is overstated. |
| Alternatives | Fixed C=0.1 (CV 0.2592, worse than baselines). Ship the constant prior (not a supervised model; scored 0.2455 on holdout but was not selectable by protocol). Larger feature sets or deep models (over-fitting risk on ~1.2k rows, more drift surface). |
| Why this | The owner chose "tune C on dev folds": honest best-Brier choice, still a real supervised model, holdout touched once. |
| What could go wrong | The tuned logreg's CV score is slightly optimistic (C chosen on the same folds), so the holdout is the unbiased number. Replay-period base rates may differ from 2013–2018, which drift detection (Gate 7) and retraining on replay-visible bars must handle. |
| Tests | `tests/unit/models/`: hand-computed Brier, accuracy, balanced accuracy (None for one class), coverage, penalized Brier, calibration bins and skill points; baseline equals the clipped last-60 definition; probabilities finite in [0,1] and UP only when p > 0.5; scaler fitted on training rows only; deterministic fits and reports; a spy on every fit proves training rows precede scored rows and the holdout is never trained on during selection; rewriting all bars after the first holdout session leaves folds, C and selection unchanged. `tests/integration/test_evaluation_real.py`: real label counts (680/578, 12 ties), 1,238 usable rows, holdout window, and a fresh run reproduces the committed metrics. |
| Grading effect | Leakage-safe evaluation and honest baseline comparison (ML 5); replay Brier skill (2); reproducibility through DVC. |

## D-014 MLflow tracking and the model store with an atomic active pointer
**[M]/[R] · Accepted (Gate 4)**

| Field | |
|---|---|
| Problem | The rubric needs genuine initial and subsequent MLflow runs with lineage, a reloadable versioned model, and an identifiable deployed model and promotion record. Serving must never read a half-written or tampered model. |
| Why needed | Experiment/model lifecycle (10 marks); the envelope's `model_version` and `model_sha256` must identify the served artifact. |
| Implementation | MLflow 3.18 server (Compose) with a PostgreSQL backend and proxied artifacts on a named volume; image built from hash-locked requirements; password from a Compose secret. `lifecycle/train.py` logs one run per training (params, per-fold and aggregate metrics, data SHA-256, DVC revision, Git SHA, trained_through, model + manifest + evaluation report + environment artifacts). `lifecycle/registry.py` stores immutable versions `nvda-vN`, verifies the SHA-256 before unpickling, swaps `active.json` with a temp file + `os.replace`, appends `history.jsonl`, supports rollback, and tags the replaced run `superseded by …`. `lifecycle/export_runs.py` exports run lineage as evidence. |
| Alternatives | MLflow Model Registry aliases as the serving pointer (adds a network dependency to every model load). MLflow file store (not the required persistent server). Storing the pointer in Postgres now (comes with the agent ledger in Gate 6; the file pointer stays the serving source). |
| Why this | The serving path depends only on a local volume and a hash check; MLflow holds lineage and copies of the exact bytes. |
| What could go wrong | joblib/pickle executes code on load, so the hash check is mandatory and tested. MLflow down at training time makes training fail loudly; serving is unaffected. |
| Tests | `tests/unit/lifecycle/`: sequential immutable versions, tamper refusal before unpickling, failed pointer write keeps the old pointer, corrupt candidate cannot be activated, rollback, two runs on a SQLite MLflow store, fresh-process reload with identical predictions, deterministic artifact bytes, credential redaction, and consistency of the committed evidence. |
| Result | Run `6463a120…` nvda-v1 on data-v1 (logreg C=1e-3, holdout Brier 0.2462 vs instructor baseline 0.2461, slightly worse). Run `c7c1e324…` nvda-v2 on data-v2 (logreg C=1e-4, 0.2463 vs 0.2499), active. Model SHA-256 `16dfb004…21cd`. |
| Grading effect | MLflow real runs and lineage (4); reloadable versioned model (3); groundwork for the promotion/rollback gate (3, Gate 7). |

## D-015 Student API and the shared agent state store
**[M]/[R] · Proposed (Gate 5)**

| Field | |
|---|---|
| Problem | The instructor README requires five student endpoints on host port 8000 (`/health`, `/ready`, `/prediction/latest`, `/metrics`, `/agent/status`) and a fixed prediction envelope. The api and the agent (Gate 6) are separate containers, so the api needs a safe way to see what the agent did, and its metrics must survive restarts. |
| Why needed | Serving/API contract and observability marks; Gate 8 dashboards and alerts scrape these metrics. The README asks for useful monitoring even before the first event, so every required series must exist with value 0 from the start. |
| Implementation | `contracts.py`: Pydantic v2 `PredictionEnvelope` (extra fields forbidden, schema_version "1.0", symbol "NVDA"; PREDICTED needs direction UP iff probability_up > 0.5 else DOWN, finite probability in [0,1], reason_code OK and model fields; ABSTAINED needs null direction and probability and a reason_code in INVALID_DATA, INSUFFICIENT_DATA, MODEL_UNAVAILABLE, DRIFT_UNSAFE; lowercase 64-hex hashes, `data_sha256` null only for INVALID_DATA; `trained_through` <= `as_of`; strict bool `drift_detected`) and `AgentStatus` (the 7 keys, nullable before the first event). Agent `state` strings (ours, used from Gate 6): STARTING, WAITING, PROCESSING, CLOSED, FINISHED, ERROR; `last_action` uses the README action enum. `persistence/state.py`: a `StateReader` protocol and a `FileStateStore` under `STATE_DIR` (default `/state`) holding `latest_prediction.json`, `agent_status.json` and `metrics.json`, each written atomically (temp file + `os.replace`); envelopes are validated before they are stored. The agent is the single writer; the api only reads, and its Compose mount is read-only. `api/app.py`: `create_app()` factory run with `uvicorn --factory`. `/ready` loads the active model through the Gate 4 `ModelRegistry` (SHA-256 verified before unpickling) and reloads when `active.json` changes, so a promotion shows without a restart; a missing or tampered model gives 503 `{ready:false, model_version:null}`. `api/metrics.py`: a custom Prometheus collector that renders the required metrics from `metrics.json` on every scrape, plus our extras `nvda_model_info{model_version}` and `nvda_api_ready`. Compose gets an `api` service (python:3.12-slim pinned by digest, hash-locked requirements exported from `uv.lock`, non-root uid 10001, published on 127.0.0.1:8000 only, healthcheck on `/health`). For this gate the model store is bind-mounted read-only from the host (`${MODEL_DIR_HOST:-./models}:/models:ro`); Gate 9 moves training into the deployment and the model store to a named volume. |
| Alternatives | `prometheus_client` multiprocess mode (the api and agent are separate containers that are both PID 1, so its per-PID file names would collide, and counters must persist across restarts). The agent exposing its own `/metrics` only (the README requires the metrics on the student API port 8000, and the agent has no HTTP server). PostgreSQL as the state store now (the ledger and outbox arrive with the agent in Gate 6; the api is written against the `StateReader` protocol so a Postgres-backed implementation can be added then without touching the endpoints). |
| Why this | Files with atomic replace need no extra service, give one writer and many readers without locks, and keep metric values tied to the agent that produced them. The api depends only on local volumes and a hash check, like the Gate 4 serving path. |
| What could go wrong | A stale `metrics.json` if the agent stops (visible through `nvda_api_ready` and, from Gate 8, alerts). A reader could see the previous file version but never a partial one. Bind-mounting the model store from the host is a temporary shortcut until Gate 9. The `/prediction/latest` body must never leak secrets, which a sentinel test guards. |
| Tests | `tests/contract/`: each endpoint before and after state exists; metric names, labels and zero values before the first event; `/ready` 503 then 200, reload on a pointer change, 503 on a tampered artifact; a secret sentinel test (market token and Slack webhook values never appear in any response body or log); valid README PREDICTED and ABSTAINED envelopes accepted and parametrized invalid envelopes rejected; a guard that `docker/app/requirements.txt` matches `uv export` of the runtime dependencies. Results recorded in the PR. |
| Grading effect | Serving/API contract marks (envelope, five endpoints, readiness tied to the verified model) and observability groundwork for Gate 8. |
