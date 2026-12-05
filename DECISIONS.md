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
**[R]/[A] · Proposed (Gate 2)**

| Field | |
|---|---|
| Problem | A `.dvc` pointer alone does not make the data retrievable. |
| Why needed | The rubric includes "reproducible DVC versions (3)". |
| Implementation (proposed) | A DVC *local* remote directory committed inside this public repo, so `git clone && dvc pull` works with no credentials. Total size is about 30 MB, well under GitHub limits. The alternative is a DagsHub remote. |
| Alternatives | An S3 or Google Drive remote (needs credentials, so the evaluator cannot read it); the CSV in plain Git (no versioning semantics). |
| Why this | Zero accounts and verifiable retrieval. |
| What could go wrong | Repository size; whether the instructor accepts an in-repo remote (open question). |
| Tests | G2: delete the cache, run `dvc pull`, and the hashes match for v1 and v2. |
| Grading effect | Data pipeline (10). |

## D-007 Scale-free features only
**[R] · Proposed (Gate 3)**

| Field | |
|---|---|
| Problem | The dev data (2013–2018) and the replay data (2025) differ in price level by more than 10× because of the 2021 and 2024 splits. |
| Why needed | Raw price or volume levels would push the model out of distribution and trigger false drift. |
| Implementation | Returns (1/2/5/10), intraday range, close position within the bar, overnight gap, trailing volatility (5/10/20), close/SMA−1, and volume / trailing median(20). All windows are trailing, and every transform is fitted inside each fold. No `log1p(volume)`, no calendar features, no raw prices. |
| Alternatives | Raw prices with scaling (scale-dependent); a large indicator library (over-fitting on about 1.2k rows). |
| Why this | Invariant to splits and easy to explain. |
| What could go wrong | Too little signal, a real limit of daily direction prediction. Results are reported honestly against the baseline. |
| Tests | G3: features unchanged when all prices are multiplied by 10; causality mutation test. |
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
**[A] · Proposed. Instructor confirmation pending**

| Field | |
|---|---|
| Problem | The README prose says "latest date of any observation used in fitting, including labels". The worked example (as_of 2025-03-06, trained_through 2025-03-05) suggests the latest feature-row date instead. |
| Why needed | It is a required envelope field, and the server checks that it is ≤ `as_of`. |
| Implementation | Default to the prose definition: the latest date of any close used, including the label close (t+1). The manifest records both `max_feature_date` and `max_label_date`. Choosing between them is one function, and the choice is finalized before the freeze. |
| Alternatives | Follow the example and use the feature-row date. |
| Why this | Prose is normative, and both readings satisfy ≤ `as_of`. |
| What could go wrong | The central validator expects the other reading. |
| Tests | G4: `trained_through ≤ as_of`; consistent with the manifest. |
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
