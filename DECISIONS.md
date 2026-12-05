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
**[M]/[R] · Accepted (Gate 5)**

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

## D-016 Runtime instructor API URL (owner plan section 8.5)
**[M]/[R] · Accepted (Gate 6) · agent side; the page follows at Gate 9 · SQLite deviation approved by the owner on 2026-12-05 ("APPROVE GATE 6")**

| Field | |
|---|---|
| Problem | The instructor's API URL is announced only close to the replay window, after the images are built. The owner's plan section 8.5 requires that it can be entered at runtime without a rebuild or restart, and that the agent keeps running (not crashing) until it is known. |
| Why needed | Replay completion and operability: a wrong or missing URL at deployment time must not cost a replay event. |
| Implementation | The agent reads `market_api_url` from the `runtime_config` table of its ledger (columns key, value, set_at_utc, set_by, previous_value) at the start of every poll. Precedence: saved value, then the `MARKET_API_URL` env variable, then unset; when unset the replay agent waits in state NOT_CONFIGURED and does not crash. Every outbox row records the base URL it was first sent to, and a PENDING envelope is always retried against that URL, so one event never has receipts from two servers. URL changes are logged as evidence. The `GET /` page, the admin-token `PUT /config/market-api` endpoint and the TLS proxy are Gate 9. DEVIATION: section 8.5 places `runtime_config` in Postgres; Gate 6 stores it in the SQLite ledger next to the outbox. The owner approved this deviation on 2026-12-05 ("APPROVE GATE 6"). |
| Alternatives | `runtime_config` in Postgres as written in section 8.5 (adds a network dependency to every poll; the agent would block when Postgres is down). Environment variable only (needs a restart and cannot change during the window). A config file on the state volume without transactions (no previous_value audit and no atomic update). |
| Why this | The same persistence and restart guarantees as Postgres on the persistent state volume, with no network dependency in the submission path. Reading the value on every poll makes a change effective within one poll interval. Pinning pending envelopes to their first base URL keeps receipts consistent. |
| What could go wrong | The deviation from section 8.5 if the owner prefers Postgres (the table is small and can be moved in Gate 9 when the page is added). A wrong URL saved by mistake sends requests to the wrong host; the previous value is kept and the bearer token is sent only to the configured base URL. Until Gate 9 there is no UI, so the value is set through the ledger or the env variable. |
| Tests | `tests/integration/test_agent_replay.py`: runtime URL precedence (saved value over env over unset), NOT_CONFIGURED without a crash, a PENDING envelope retried against its original base URL after a URL change. Results recorded in the PR. |
| Grading effect | Replay completion and reliable submissions under AI agent and orchestration (15); operational readiness for the instructor window. |

## D-017 Replay agent: ledger, outbox, retries and evidence
**[M]/[R] · Accepted (Gate 6)**

| Field | |
|---|---|
| Problem | The README requires an autonomous agent that follows the replay phases, makes exactly one decision per event, submits it with a bearer token, survives restarts and network faults without duplicate or lost submissions, and delivers evidence to the central API and to local logs. |
| Why needed | AI agent and orchestration marks; replay Brier and completion depend on every event being decided once and delivered or honestly marked unsent. |
| Implementation | `market/canonical.py`: `data_sha256` is the SHA-256 of `json.dumps` of the bars sorted by date (stable for duplicate dates) with `sort_keys=True`, `separators=(',',':')`, `ensure_ascii=False`, `allow_nan=False`, encoded as UTF-8 (the README reference algorithm); it is None if serialization fails, which is allowed only for INVALID_DATA abstentions. `market/client.py`: `MarketClient` over httpx with a per-request timeout; the bearer token is sent on every request. Retry policy: transport errors, timeouts, 503 and 429 (honouring Retry-After) are retried with exponential backoff (0.5 s, doubling, maximum 5 s) re-sending the identical bytes until the event deadline (predictions) or the evidence cutoff (agent-events); 401, 403 and 422 are never blindly retried (configuration or contract errors, counted as submission failures); 409 means closed, stale or conflict; 201 is a new receipt and 200 an identical retry returning the original receipt; nothing is marked accepted without a receipt. `agent/ledger.py`: SQLite at `STATE_DIR/agent_ledger.sqlite3` (WAL, transactions) with `outbox` (UNIQUE(session_id, roll_no, event_id), exact payload bytes, payload sha256, first base_url, state PENDING, ACCEPTED, CLOSED_UNSENT or FAILED, attempts, receipt), `evidence_outbox` (UNIQUE(session_id, evidence_id)) and `runtime_config` (D-016). `agent/evidence.py`: append-only UTF-8 JSONL under `EVIDENCE_PATH`: `predictions.jsonl` (timestamp_utc, roll_no, session_id, event_id, attempt_no, payload, http_status, receipt, error; one line per attempted request including failures), `agent_events.jsonl` (timestamp_utc, roll_no, session_id, event_id, action, outcome, model_version, details), `agent_receipts.jsonl` (payload, http_status, receipt, timestamp_utc, error), and raw snapshots under `snapshots/`; the bearer token never appears. `agent/decide.py`: bars are checked with the Gate 2 validator and any violation gives an INVALID_DATA abstention with the raw snapshot preserved; INSUFFICIENT_DATA if there are fewer bars than the feature warm-up needs; MODEL_UNAVAILABLE if there is no verified model or its trained_through is later than as_of; otherwise PREDICTED with the active model probability. `drift_detected` is false until Gate 7 adds drift detection. `agent/loop.py` and `python -m nvda_market_intelligence.agent`: a state machine over the README phases. WAITING: no prediction and no bar fetch. OPEN: fetch bars, verify session_id, event_id and as_of against the session response (else discard and re-poll), one decision per event, persist the exact envelope in the outbox before sending, send with retries, persist the receipt. CLOSED: no new submission; an identical retry of a PENDING payload may recover a lost receipt and a 409 gives CLOSED_UNSENT. FINISHED: stop prediction polling and keep delivering evidence until evidence_deadline_utc. Restart recovery resends a PENDING row with the same bytes to the same base URL, and an accepted event is never decided again. Agent states: STARTING, NOT_CONFIGURED, WAITING, PROCESSING, CLOSED, FINISHED, ERROR. Evidence events are delivered after the prediction and never delay it. The loop updates the Gate 5 state store (latest prediction, `/agent/status`, metrics). Offline mode (`DATA_MODE=offline`) never constructs a market client, decides once on the local `DATASET_PATH` and logs locally. `mock_market/` is a local FastAPI mock of the four instructor endpoints (phases, deadlines, idempotent receipts 201/200/409, 401/403/413/422 validation, fault injection) used for development; the real central API is never called in development. |
| Alternatives | PostgreSQL for the ledger (the plan default; rejected for Gate 6 because SQLite on the persistent state volume gives the same transactional unique constraint with no network hop in the submission path and identical behaviour in tests). An in-memory outbox (loses decisions on restart and cannot prove idempotence). An LLM-driven agent (the README says an LLM is optional; a deterministic policy is auditable and has no network dependency). Retrying 401/403/422 (cannot succeed and could hammer the server). |
| Why this | Persisting the exact bytes before the first send makes every retry identical, so the server's idempotence returns the original receipt, and a restart cannot create a second decision. A unique constraint enforces one row per event even under races. Evidence logs are append-only and separate from the outbox so a log failure cannot block a submission. |
| What could go wrong | A lost response after acceptance is recovered only by the identical retry, which works only while the event is still open or the server keeps accepting identical retries after close; otherwise the row ends CLOSED_UNSENT or stays unconfirmed and is reported as such. SQLite file corruption or a full disk stops the agent (state ERROR, visible in `/agent/status`). Clock skew between host and server could misjudge deadlines, so deadlines are taken from the server's responses. |
| Tests | `tests/contract/test_mock_market.py`, `tests/contract/test_market_client.py` (retry and no-retry matrix, Retry-After, identical bytes, canonical hash) and `tests/integration/test_agent_replay.py` (against the mock: WAITING no submission, OPEN exactly one, repeated poll no new decision, CLOSED, FINISHED, mismatch discarded, malformed bars give INVALID_DATA with the snapshot kept, restart with a PENDING outbox resends identical bytes, lost receipt recovered by identical retry, unique constraint, evidence JSONL fields without the token, runtime URL precedence, and an offline socket guard proving zero connections to `MARKET_API_URL`). Results recorded in the PR. |
| Grading effect | AI agent and orchestration (15): autonomous decisions with traces (6), reliable authenticated submissions and idempotence (5), central evidence delivery and replay completion (4). |

## D-018 Drift monitoring, alert episodes, retraining and the promotion gate
**[R] · Accepted (Gate 7, owner "APPROVE GATE 7" 2026-12-05, both deviations approved) · frozen at replay**

| Field | |
|---|---|
| Problem | The README requires the agent to detect drift in the replay data, request retraining when it is warranted, and promote a new model only when it passes a quality gate, with every step traceable. The criteria must be frozen before the replay (D-008). |
| Why needed | Monitoring and adaptation marks. A drift signal that fires on noise, or a retrain that silently promotes a worse model, would hurt the replay Brier score. |
| Implementation | Frozen policy in `src/nvda_market_intelligence/lifecycle/policy.py`. Monitored features (`MONITORED_FEATURES`): `ret_1`, `vol_20`, `range_pct`, `rel_volume_20`. Statistic: PSI with 10 quantile bins whose edges are taken from the reference window (duplicate edges removed, outer edges open) and epsilon 1e-4 for empty bins. `CURRENT_WINDOW` = the 60 most recent valid feature rows; `REFERENCE_WINDOW` = the 250 feature rows immediately before the current window in the visible bars. `PSI_THRESHOLD` = 0.25; drift means at least 2 monitored features have PSI >= 0.25, and it is actionable only when confirmed on 2 consecutive valid events (`CONFIRM_EVENTS` = 2). With fewer rows than the windows need the status is `INSUFFICIENT_WINDOW` and no statistic is invented. Invalid bars give status `INVALID_DATA` and count as validation failures, never as drift. Episodes are persisted in the ledger `runtime_config` under key `drift_episode` (JSON) with states `OPEN` → `RETRAIN_REQUESTED` → `BLOCKED_INSUFFICIENT_LABELS`, `PROMOTED` or `REJECTED`, and `RESOLVED` when the drift condition clears. Each new episode issues exactly one `RETRAIN_REQUESTED`; a blocked episode retries automatically on each later event; a new episode starts only after the previous one resolved. Retraining runs in a background thread, so polling and submission are never blocked, and at most one retrain runs at a time. Quality gate (plan 5.4): the candidate is a logistic regression (the incumbent manifest's C if present, else the default) fitted on all matured labelled rows except the last 60; candidate and incumbent are scored on the same last 60 matured rows (`EVAL_WINDOW` = 60). At least 250 training rows are needed (`MIN_TRAIN_ROWS`), otherwise `BLOCKED_INSUFFICIENT_LABELS`. To pass, the candidate's probabilities must be finite and in [0, 1], its Brier must be <= incumbent Brier - 0.001, and its balanced accuracy must not be more than 0.05 below the incumbent's when both classes are present. The candidate is registered as an immutable `nvda-vN` (hash verified, reloaded, smoke prediction) whether it passes or not; only a passing candidate is activated (atomic pointer, `history.jsonl` action `PROMOTE`). Rollback is `registry.rollback`. Evidence actions: `DRIFT_CHECK` for every processed event, then `RETRAIN_REQUESTED`, `TRAIN`, `QUALITY_CHECK`, and `PROMOTE` or `REJECT`; metrics `nvda_drift_detected` and `nvda_model_retrains_total{outcome}`. The policy module reads no environment variables; its SHA-256 (`policy_sha256()`) is written into every candidate manifest and every `DRIFT_CHECK` detail, so the replay cannot change thresholds. The agent keeps predicting with the incumbent while drift is present (no `DRIFT_UNSAFE` abstention), because an abstention on a clean event scores Brier 1 (PLAN risk R2). The `agent` Compose service now mounts the model store read-write so promotion can move the pointer; the api stays read-only. If `MLFLOW_TRACKING_URI` is set, each candidate training logs one MLflow run (params, gate metrics, tags for outcome and policy SHA); otherwise the candidate manifest is the lineage record. DEVIATION 1 from plan 5.2: the reference distribution is the 250 visible feature rows just before the current window, not a window stored with the deployed model, because the replay bars (2025 prices) and the 2013-2018 training data come from different regimes (PLAN risk R1), and a stored training reference would flag drift on every event. DEVIATION 2 from plan 5.2: the performance and bias monitor (matured Brier, signed calibration error) is deferred; at Gate 7 only input drift triggers retraining. Both deviations were approved by the owner ("APPROVE GATE 7", 2026-12-05). |
| Alternatives | A reference window stored with the model (plan 5.2; fires on every replay event because of the regime gap). Kolmogorov-Smirnov tests per feature (p-values on 60 rows are unstable and need a multiple-testing correction). ADWIN or Page-Hinkley streaming detectors (adaptive, but their state must be persisted and replayed exactly, and their sensitivity is harder to freeze and audit). A HistGradientBoosting candidate (it lost to logistic regression on walk-forward Brier in the Gate 3 evaluation, D-013). Abstaining while drift is present (each abstention on a clean event scores Brier 1). Thresholds in env variables (ruled out by the README and D-008). |
| Why this | PSI with reference-quantile bins is standard, cheap and explainable per feature. Requiring 2 features and 2 consecutive events cuts false alarms from single noisy windows. A rolling visible reference measures change within the replay data rather than the known gap between training and replay regimes. Fitting and scoring both models on the same held-back matured rows makes the comparison fair, and the Brier margin keeps a candidate from being promoted on noise. Registering every candidate keeps rejected models auditable. |
| What could go wrong | PSI on 60 samples with 10 bins is noisy and can fire on random variation; the 2-feature and 2-event confirmation reduces this but does not remove it. A rolling reference can miss slow drift that moves both windows together. With few matured labels the gate blocks (`BLOCKED_INSUFFICIENT_LABELS`) and no retrain happens during the replay. A 60-row evaluation window gives a noisy Brier difference, so a good candidate may be rejected (the safe failure). A background retrain that crashes leaves the incumbent active and is counted as `outcome="failed"`. The deviations need owner approval; if the owner prefers the plan's stored reference, the reference source is the only part that changes. |
| Tests | Tests for the policy (hash, no env reads, PSI and window rules), the episode state machine, the quality gate and promotion or rejection are added with the Gate 7 code. Results recorded in the PR. |
| Grading effect | Monitoring and adaptation (15): drift detection, retraining trigger, quality-gated promotion with rollback, and traceable evidence. |

## D-019 Observability: Prometheus, Grafana and Alertmanager to Slack
**[M]/[R] · Accepted (Gate 8, owner "APPROVE GATE 8" 2026-12-05)**

| Field | |
|---|---|
| Context | The assignment requires Prometheus metrics, a Grafana dashboard and Alertmanager delivering a real alert to Slack for data-quality, drift and critical service failures, without ever exposing the webhook. |
| Decision | Prometheus v3.5.0, Alertmanager v0.28.1 and Grafana 12.1.0, all digest-pinned, as Compose services on the internal network with UIs published on 127.0.0.1 only (9090, 9093, 3000; host ports overridable). Prometheus scrapes `api:8000/metrics`, which exports the agent's state (the agent itself has no HTTP port). |
| Implementation | `monitoring/prometheus/prometheus.yml`; `monitoring/prometheus/rules/nvda.yml` with NvdaApiDown, NvdaApiNotReady, NvdaDataQualityFailure, NvdaDriftDetected, NvdaRetrainFailed, NvdaSubmissionFailures; `monitoring/prometheus/tests/nvda_rules_test.yml` (promtool rule unit tests); `monitoring/alertmanager/alertmanager.yml` with `slack_configs.api_url_file: /run/secrets/slack_webhook_url` (Compose secret from git-ignored `secrets/slack_webhook_url.txt`); Grafana datasource and dashboard provisioning (`monitoring/grafana/`, dashboard uid `nvda-overview`, 9 panels); Grafana admin password from the `grafana_admin_password` secret file (`GF_SECURITY_ADMIN_PASSWORD__FILE`). CI job `monitoring-config` runs `promtool check config`, `promtool test rules` and `amtool check-config` from the pinned images. |
| Alternatives | Webhook in an env variable (visible in `docker inspect`); a separate metrics port on the agent (duplicates state the API already exports); Grafana alerting instead of Alertmanager (the assignment names Alertmanager). |
| Tests | `tests/unit/monitoring/test_monitoring_config.py`: every metric in rules and dashboard is exported, required alerts exist, the webhook is read only from the secret file and no Slack webhook pattern is in any tracked file, monitoring ports bind to 127.0.0.1 and images are digest-pinned; promtool and amtool in CI. |
| What could go wrong | Without `secrets/slack_webhook_url.txt` the alertmanager service cannot start (Compose secret missing): the owner must create it. A Slack outage loses notifications but not alerts (visible in Alertmanager). |
| Evidence | Live: Prometheus targets nvda-api and prometheus UP, 6 rules loaded, Grafana dashboard provisioned with 9 panels. Real Slack delivery: test alert NvdaGate8DeliveryTest (fingerprint 7c3310a55669c6cf) posted 2026-12-05T08:22:07Z; Alertmanager `alertmanager_notifications_total{integration="slack"}` 1 and failed 0; webhook appears 0 times in the logs (`evidence/monitoring/slack_delivery.json`). |
| Status | Accepted (Gate 8, owner "APPROVE GATE 8" 2026-12-05); real Slack delivery demonstrated with a manual test alert. An end-to-end drift-to-Slack demonstration (a simulated volatility shift on the mock raising NvdaDriftDetected in Slack) was offered and not done: the owner replied "Merge without it". PR #8 merged as 293071c after 12/12 checks. |

## D-020 Runtime instructor API URL window and Compose hardening
**[M]/[R] · Accepted (Gate 9, owner "APPROVE GATE 9" 2026-12-05, both deviations approved) · completes D-016**

| Field | |
|---|---|
| Problem | Owner plan section 8.5 (lines 705-736 of `docs/NVDA_MLOPS_ENGINEERING_EXECUTION_PLAN.md`) requires a browser window in which the instructor enters their API base URL at runtime, without SSH, editing `.env` or restarting containers, and requires that replay waits in `NOT_CONFIGURED` instead of crashing while the URL is unknown. Gate 6 built the agent side (D-016) but replay start-up still required `MARKET_API_URL`. Separately, plan Gate 9 requires that `docker compose up --build -d` brings a fresh clone up healthy, with limits, restart policies and state that survives restarts. |
| Why needed | Replay completion and operability: the URL is announced close to the replay window, after the images are built, and a wrong or missing URL must not cost an event. The submission must start with one Compose command (README) and keep its state across restarts. |
| Implementation | **Window.** `GET /` serves one static HTML page; on load it calls `GET /config/market-api`. With no URL configured a modal opens with the field "Instructor API URL" (placeholder `https://<instructor-host>`, base URL without `/v1`), a password-type "Admin token" field that is never displayed or stored by the page, and Save/Cancel; with a URL configured the page shows the active URL and a Change button that reopens the modal. `GET /config/market-api` is open and returns `market_api_url`, `source` (`runtime`, `env` or `unset`), `set_at_utc`, `set_by` and `allow_runtime`; it never returns the token. `PUT /config/market-api` with JSON `{"market_api_url": "..."}` requires `Authorization: Bearer <CONFIG_ADMIN_TOKEN>` (401 without or with a wrong token); it is disabled (403) when `ALLOW_RUNTIME_API_URL=false` or `CONFIG_ADMIN_TOKEN` is empty, and is rate limited to 5 PUTs per minute (429). **Validation:** scheme `https` only (`http` only for `localhost`, `127.0.0.1`, `::1` and the Compose service name `mock-market` for local testing); a trailing `/` is stripped; a `/v1` suffix is rejected; credentials, a query string or a fragment are rejected; reachability probe `GET <url>/v1/session` with the `MARKET_API_TOKEN` bearer must return 200 and a JSON object within 5 s, otherwise 422 with the HTTP status or "unreachable", and the old URL stays active. **On success** the URL is stored in the SQLite ledger `runtime_config` (the approved D-016 deviation from Postgres), a row is appended to a new ledger table `config_changes`, a `CONFIG_CHANGE` line (old URL, new URL, probe result) is written to `agent_events.jsonl`, and `nvda_market_api_config_changes_total` is incremented. The agent picks the URL up at its next poll; pending outbox rows are still retried against their original URL (D-016). Precedence stays runtime value > `MARKET_API_URL` > unset. **Replay start-up** no longer requires `MARKET_API_URL` (it still requires `MARKET_API_TOKEN` and `SESSION_ID`); without a URL the agent state is `NOT_CONFIGURED` and `/ready` returns 503 with reason "market API URL not configured". The `api` service now mounts the state volume read-write (it writes `runtime_config`) and the evidence volume. **Compose hardening** (see `compose.yaml`): healthchecks on every long-running service, `depends_on` with `condition: service_healthy` ordering, memory and CPU limits per service, restart policies, and named volumes for persistent state. `make init` creates any missing git-ignored secret files (random Postgres and Grafana passwords; a Slack placeholder the owner must replace) so `docker compose up --build -d` works on a fresh clone. Makefile targets: `init`, `up`, `down`, `test` (ruff and pytest through uv on the host), `train` (runs the trainer inside the app image with `docker compose run`), `smoke` (curls the running stack) and `logs`. DEVIATION 1: `CONFIG_CHANGE` is written to the local `agent_events.jsonl` only, not to the central `/v1/agent-events` (plan 8.5 item 8), because the README action enum has no `CONFIG_CHANGE` and the central API may reject it with 422. DEVIATION 2: no TLS proxy in Gate 9, because every published port is bound to 127.0.0.1; plan 16.2 TLS applies when the service is exposed beyond localhost and comes with deployment. Both deviations were approved with Gate 9 ("APPROVE GATE 9", 2026-12-05). |
| Alternatives | `runtime_config` in Postgres as written in 8.5 (rejected at Gate 6, D-016). HTTP basic auth in front of the API (8.5 allows it, but it needs a proxy and a second credential store). A separate config service or container (more surface for one form). Sending `CONFIG_CHANGE` to the central API anyway (an action outside the README enum risks a 422 and a failed evidence row). A TLS proxy now (no benefit while every port is localhost-only, and certificates depend on the deployment host). Secret files created by hand (a fresh clone would fail `docker compose up` until the owner made them). |
| Why this | It implements 8.5 as written except where the contract or the localhost binding makes a step unsafe or pointless. Validating and probing before saving means a typo cannot redirect the agent; keeping the old URL on any failure means the agent never loses a working configuration. The admin token, the rate limit and the disable switch bound what an attacker who reaches the page can do. Healthcheck ordering and named volumes make one command bring the stack up and keep its state. |
| What could go wrong | A leaked `CONFIG_ADMIN_TOKEN` lets someone point the agent at another server (the probe still requires a working session endpoint and the bearer token is sent there; the change is logged with old and new URL). The probe needs the instructor server to be up when the URL is entered; if it is not, the URL cannot be saved yet (it can still be set through `MARKET_API_URL`). The in-process rate limit resets on an api restart. Without TLS the admin token travels in clear text if the port is ever exposed beyond localhost, so exposure must wait for the deployment TLS proxy. Memory limits set too low could OOM-kill a service during retraining. The `make init` Slack placeholder lets Alertmanager start but delivers nothing until the owner replaces it. |
| Tests | Added with the Gate 9 code: page loads; `GET /config/market-api` never contains the token; `PUT` without or with a wrong admin token gives 401; disabled window gives 403; rate limit gives 429; non-https, `/v1`-suffixed, credential, query and fragment URLs and an unreachable or non-200 probe are rejected with the old URL kept; a valid URL is saved with a `config_changes` row, a `CONFIG_CHANGE` evidence line and a metric increment; replay starts without `MARKET_API_URL` in `NOT_CONFIGURED` with `/ready` 503; Compose comes up healthy and state survives a restart. Results recorded in the PR. |
| Grading effect | Replay completion and operational readiness for the instructor window (AI agent and orchestration, 15); deployment and reproducibility through one Compose command with persistent state. |
| Evidence | Added after PR #9 was opened and merged with it (merge commit db7499e, 12/12 checks). (1) Prometheus alert NvdaModelRetrained, `increase(nvda_model_retrains_total{outcome=~"promoted|rejected"}[1h]) > 0`, so Slack shows the outcome of a drift-triggered retrain. (2) A live drift → retrain → promotion demonstration on the mock market with a deliberately SIMULATED shift (dev CSV sessions 1020-1099 amplified; not evidence of market predictability), recorded in `evidence/monitoring/drift_retrain_demo.json`: `RETRAIN_REQUESTED` at 2026-12-05T08:36:13Z; `QUALITY_CHECK` and `PROMOTE` at 08:38:19Z; candidate nvda-v3 Brier 0.2536 vs incumbent nvda-v1 0.2564 on the same last 60 matured rows; alerts NvdaDriftDetected and NvdaModelRetrained{outcome="promoted"} firing; Alertmanager sent 2 Slack notifications. (3) The cpu and memory limit on the `mlflow` service was removed, because under it MLflow restart-looped during training; for that reason nvda-v3 has no MLflow run id and its lineage is in the candidate manifest. |
| Status | Accepted (Gate 9, owner "APPROVE GATE 9" 2026-12-05); both deviations approved. PR #9 merged as db7499e after 12/12 checks. |

## D-021 Versioned multi-architecture image on GHCR
**[M]/[R] · Proposed (Gate 10)**

| Field | |
|---|---|
| Problem | Plan Gate 10 requires the app image (api, agent, trainer and mock market) to be built in CI and published as a versioned, multi-architecture image, so that a deployment runs exactly the image CI built and its commit can be traced. The primary host (OCI Always Free A1, D-005) is arm64, while CI and the owner's laptop are amd64. |
| Why needed | Deployment and reproducibility: running an image pinned by digest removes "works on my machine" builds on the host, and the commit recorded in the image ties a running model back to its source and training lineage. |
| Implementation | Workflow `.github/workflows/publish.yml` (name `image`). On `pull_request` it builds `linux/amd64` and `linux/arm64` from `docker/app/Dockerfile` without pushing. On push to `main` and on `v*` tags it pushes `ghcr.io/rayaan-raza/nvda-23i-0535` with tags `sha-<full commit sha>`, the branch name, the semver version from `v*` tags, and `latest` on `main`; provenance and SBOM attestations are on. `GITHUB_TOKEN` gets `packages: write` only in that job (workflow default `contents: read`); GHCR login is skipped on pull requests. Every action is pinned by commit SHA: checkout v7.0.1, setup-qemu v4.4.0, setup-buildx v4.4.1, login v4.8.0, metadata v6.2.0, build-push v7.4.0. After the push the job runs `docker buildx imagetools inspect` on the pushed digest and fails unless both `linux/amd64` and `linux/arm64` are present, then writes `image@digest` and the commit to the run summary. The Dockerfile takes build arg `GIT_SHA` (set to `github.sha`), exported as an env variable and the `org.opencontainers.image.revision` label, so training lineage inside the image records the commit. `compose.yaml` uses `image: ${APP_IMAGE:-nvda-app:dev}` for `api`, `agent` and `mock-market`, so a deployment can run the published image by digest: `APP_IMAGE=ghcr.io/rayaan-raza/nvda-23i-0535@sha256:<digest> docker compose up -d --no-build`. Gate 10 is approved from the first post-merge publish run on `main` (plan C8). Note for the owner: a GHCR package created by Actions may start private; making it public is a package setting the owner changes on GitHub. |
| Alternatives | Docker Hub (a second account and a long-lived token stored as a secret, where GHCR uses the per-run `GITHUB_TOKEN`). A single-architecture amd64 image (rejected: the OCI A1 target is arm64). |
| Why this | GHCR sits next to the repository and needs no extra credential. Digest pinning plus the SHA tag makes the deployed bytes traceable to one commit, and the platform check means a published tag cannot silently miss arm64. Building on pull requests catches Dockerfile and dependency breakage before merge without publishing unreviewed images. |
| What could go wrong | The arm64 build runs under QEMU emulation and is slow (job timeout 60 minutes). A dependency without an aarch64 wheel would fail the hash-locked install for arm64. A private package cannot be pulled anonymously until the owner makes it public. |
| Tests | `tests/unit/test_publish_workflow.py` checks the workflow configuration; CI builds both platforms on the pull request. The post-merge run on `main` provides the published digest and the platform check. Results recorded in the PR. |
| Grading effect | Deployment and reproducibility: a versioned multi-architecture image on GHCR that the Compose deployment can run by digest on the arm64 host. |
