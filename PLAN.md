# PLAN: NVDA Market Intelligence

The **plan of record** is the original execution plan:
[`docs/NVDA_MLOPS_ENGINEERING_EXECUTION_PLAN.md`](docs/NVDA_MLOPS_ENGINEERING_EXECUTION_PLAN.md).
It was committed unchanged in this repository's first task branch. This file records
how that plan is being executed: the gate-to-branch map, corrections found during
Gate 0, current status and every deviation. Rationale for the choices is in [DECISIONS.md](DECISIONS.md).

Source-of-truth order: (1) the instructor README and API contract, (2) the verified
dataset, (3) the execution plan, (4) engineering recommendations.

## 1. Target
`P(close[t+1] > close[t] | information through t)` for NVDA. UP = 1 only when the next
session closes strictly higher. Ties and declines count as DOWN = 0. The final visible
row has no label.

## 2. Gate ↔ branch map
Each gate has one focused branch and one PR, merged with a merge commit so the
task commits stay visible. A PR merges only when CI is green, the tests pass
locally, and its gate review (sections A–K) is in the PR. The next branch starts
only after the owner replies `APPROVE GATE N`.

| Gate | Branch | Scope | Status |
|---:|---|---|---|
| 0 | none | Scope, environment and hosting inventory | ✅ approved 2026-12-05 |
| 1 | `docs/plan-decisions` | Plan, decisions, secure skeleton, config, basic CI | ✅ approved, merged as PR #1 |
| 2 | `feat/data-validation-dvc` | NVDA ingestion and validation, two DVC versions, manifest | ✅ approved, merged as PR #2 |
| 3 | `feat/features-model-evaluation` | Causal features and labels, walk-forward evaluation, baseline vs LR vs challenger | ✅ approved ("Skip, go to Gate 4"), merged as PR #3 |
| 4 | `feat/mlflow-lifecycle` | MLflow (Postgres backend), runs, artifacts, manifest, champion pointer | ✅ approved, merged as PR #4 |
| 5 | `feat/fastapi-contract` | 5 student endpoints, Pydantic schemas, Prometheus metrics | ✅ approved, merged as PR #5 |
| 6 | `feat/replay-agent` | Mock API, state machine, outbox, retries, receipts, evidence, offline guard | ✅ approved, merged as PR #6 |
| 7 | `feat/drift-retraining` | PSI and performance drift, episodes, retrain, quality gate, promote, reject, rollback | ✅ approved, merged as PR #7 |
| 8 | `feat/observability-slack` | Prometheus, Grafana, Alertmanager→Slack, real alert delivery | ✅ approved, merged as PR #8 |
| 9 | `ci/docker-compose-ghcr` (part 1) | Compose hardening: health, limits, volumes, restart persistence; instructor API URL window (plan 8.5) | ✅ approved, merged as PR #9 |
| 10 | `ci/ghcr-publish` (planned as `ci/docker-compose-ghcr` part 2) | Multi-arch GHCR publish on `main`, deploy workflow | 🔄 in review (evidence comes from the post-merge run) |
| 11 | `feat/kubernetes-bonus` | Minikube, probes, scaling (only after Gates 0–10) | ⏳ |
| 12 | `test/chaos-acceptance` then `release/final-submission` | Failure injection and acceptance, then final evidence, submission and freeze | ⏳ |

The per-gate test list is in §6.

## 3. Gate 0 findings (verified 2026-12-05)
**Dataset** `all_stocks_5yr.csv`
- SHA-256 `6aea253cd19de60b568143991aaf1fa482456565c389205658d236e595e716cf`
- 619,040 rows, 505 tickers, 7 columns.
- NVDA: 1,259 rows covering 2013-02-08 → 2018-02-07. No nulls, no duplicate dates, no invalid OHLC.
- 1,258 labels: 680 UP and 578 DOWN. **12 of them are ties (next close equals close), all labelled DOWN.**

**Environment**
- Git 2.48.1; Python 3.14 is the system default, and the project uses Python 3.12.16 managed by uv 0.13.13.
- Docker 29.7.2 with Compose v5.5.1. WSL2. gh 2.104.0. kubectl 1.36.1. Minikube is not installed yet; that waits for Gate 11.
- 11.7 GB RAM, 16.5 GB free disk.

**GitHub**
- `Rayaan-Raza/nvda-23I-0535` is public, owner is admin, Actions are enabled.

## 4. Corrections and conflicts (README vs plan) and how they were resolved
| # | Issue | Resolution | Status |
|---|---|---|---|
| C1 | The README says the CSV has exactly 6 columns, but the supplied file has 7 columns and 505 tickers | Filter to NVDA and emit the contractual 6-column `nvda.csv` (`DATASET_PATH`) | ✅ Resolved 2026-12-05: owner confirmed the 505-ticker file is the intended dataset |
| C2 | `trained_through` prose ("including labels") vs worked example (`as_of−1`) | Default to the prose definition and store both dates in the manifest. Switch before the freeze if the instructor says so | **Open (instructor)** |
| C3 | The README requires CI "on push"; the plan only had PR CI | CI runs on `push` and `pull_request` | Done (Gate 1) |
| C4 | The env template mentions "drift/gate config", but criteria must be frozen | Thresholds live in a versioned policy module, not in env | Gate 7 |
| C5 | GitHub does not let a solo owner approve their own PR | Protect `main` (PR plus green CI, no force-push). Approvals are recorded in chat and in PR comments | Needs owner's yes |
| C6 | `evidence/` must be in the repo, but replay evidence arrives after the freeze | Export sanitized evidence in a commit that touches only `evidence/` | **Open (instructor)** |
| C7 | Slack destination | The README allows the instructor's workspace or the student's own. A project workspace is used | Owner set it up |
| C8 | 11 branches for 13 gates | See the §2 map. `release/final-submission` was added for Gate 12 | Accepted with Gate 0 |
| C9 | The plan's §20 "blockers" section is stale (no Docker/gh) | Superseded by §3 above | Done |

## 5. Risks added at Gate 0
- **R1 Price scale.** The dev CSV ends in 2018, before the 2021 (4:1) and 2024 (10:1) splits. The replay example shows 2025 prices around $123. Mitigations:
  - Use only scale-free features.
  - Never concatenate data from different sources.
  - Train replay-time candidates on the replay-visible bars.
- **R2 Abstention cost.** An abstention on a clean event scores Brier 1. `DRIFT_UNSAFE` is reserved for genuinely unsafe cases. Drift triggers retraining, and the agent keeps predicting with the incumbent model.
- **R3 OCI idle reclamation.** Memory use stays above the 20% idle threshold. This is documented in the hosting runbook.
- **R4 Disk.** Only 16.5 GB free. MLflow runs on the shared app image. The owner was asked to free at least 30 GB.
- **R5 CRLF.** `.gitattributes` forces LF and marks `*.csv` as `-text`.

## 6. Tests required per gate
The test catalogue grows with each gate. Tests are never removed, skipped or weakened to get CI green.
- **G1**: config, plus repo hygiene (secrets ignored, env template keys, `submission.json` keys).
- **G2**:
  - Raw file stays immutable.
  - Six columns in order; filtering happens before any shift (two-ticker fixture).
  - Parametrized validator failures; zero volume is accepted.
  - Real-data counts; output is reproducible.
  - `dvc pull` restores both versions.
- **G3**:
  - Hand-worked labels, ties count as DOWN.
  - Causality mutation test; features unchanged after a 10× split.
  - Folds are chronological and the scaler is fitted inside each fold.
  - Metric math and the baseline are correct.
- **G4**:
  - MLflow lineage; the artifact reloads in a fresh process.
  - Hash mismatch is rejected; `trained_through` ≤ as_of.
  - Atomic pointer swap.
- **G5**: the five endpoints, the six metric names, no secret leakage, schema validation.
- **G6**:
  - Behaviour in each phase.
  - Identity mismatch; `data_sha256` reference algorithm.
  - Retry matrix (timeout/503/429/401/403/409/422); restart recovery with the same bytes.
  - Unique constraint; zero network calls offline.
- **G7**:
  - PSI math; insufficient window; invalid data is not treated as drift.
  - One retrain per episode; a blocked retrain retries later.
  - Promote, reject and rollback; same evaluation window for candidate and incumbent.
  - Polling continues while training runs.
- **G8**: promtool/amtool checks, rule unit tests, targets UP, dashboard provisioned, real Slack delivery.
- **G9/G10**:
  - Compose comes up healthy; state survives a restart; only 127.0.0.1:8000 is published.
  - Container runs as non-root; multi-arch digest.
- **G11**: kubectl dry-run, probes, scaling 1→2 replicas, HPA if feasible.
- **G12**: failure-injection catalogue, 10 acceptance scenarios, fresh-clone build, freeze hash check.

## 7. Hosting
1. **Primary:** OCI Always Free A1 (2 OCPU / 12 GB, home region, ARM64), run on multi-arch images.
2. **Fallback:** Compose on the owner's laptop for the replay week.

No paid resources without explicit approval. Details are in DECISIONS.md D-005.

## 8. Deviation log
| Date | Gate | Deviation | Why | Approved |
|---|---|---|---|---|
| 2026-12-05 | 1 | Added branch `release/final-submission` (12th branch) | Gate 12 must follow Gate 11, and the k8s work must not mix with the freeze | Proposed in the Gate 0 report, approved with it |
| 2026-12-05 | 0 | The owner authorized the agent to merge PRs once checks pass and the gate review is posted. Progression still waits for `APPROVE GATE N` | Owner instruction | Owner |
| 2026-12-05 | 1→2 | Merged branches are no longer deleted | Owner instruction: "do not waste time on deleting branches" | Owner |
| 2026-12-05 | 2 | The root `.gitignore` no longer ignores `data/raw/` and `data/processed/`; DVC manages per-directory `.gitignore` files | DVC skipped `.dvc` files under git-ignored directories, so `dvc push` silently omitted the raw CSV (found during the build, fixed before any snapshot was committed) | Engineering fix (D-006) |
| 2026-12-05 | 2 | Dependency audit split into runtime (zero ignores) and tooling (one scoped ignore) | diskcache CVE-2025-69872 has no fix; DVC is mandatory | Owner (D-012) |
| 2026-12-05 | 3 | logreg C is tuned on development folds from a fixed grid instead of being fixed at 0.1 | With C=0.1, logreg lost to both baselines in CV; the holdout was not consulted | Owner (D-013) |
| 2026-12-05 | 3→4 | Two Gate 3 review items skipped: a real-data 5-session audit table and bootstrap confidence intervals | Owner: "Skip, go to Gate 4" (time) | Owner |
| 2026-12-05 | 4 | MLflow server uses its own small image instead of the app image | The app image does not exist until Gate 9; hash-locked requirements keep it auditable | Engineering choice |
| 2026-12-05 | 4 | MLflow UI host port is configurable (`MLFLOW_HOST_PORT`, default 5000, still 127.0.0.1 only) | Port 5000 was taken by another local container | Engineering fix |
| 2026-12-05 | 3 | Root `.gitignore` rule `models/` anchored to `/models/` | It silently hid `src/.../models/` and `tests/unit/models/` from Git and ruff; a hygiene test now guards this | Engineering fix |
| 2026-12-05 | 5 | Model store bind-mounted read-only into the api container for this gate | Training inside the deployment (`make train`) and the model-store named volume arrive at Gate 9 | Engineering choice |
| 2026-12-05 | 5 | Docs updated by a parallel background agent while code is written | Owner instruction to avoid end-of-gate delay | Owner |
| 2026-12-05 | 5→6 | Owner plan section 8.5 (instructor API URL window) added by the owner in commit 309f567 and confirmed in scope | Owner requirement | Owner |
| 2026-12-05 | 6 | Agent ledger, outbox and runtime_config in SQLite on the state volume instead of Postgres | Same transactional unique constraint and restart guarantees with no network hop in the submission path; identical behaviour in tests (D-016, D-017) | Owner ("APPROVE GATE 6", 2026-12-05) |
| 2026-12-05 | 6 | Mock market server and docs written by parallel subagents | Owner instruction to use subagents to speed up Gate 6 | Owner |
| 2026-12-05 | 6 | SQLite ledger deviation (D-016, D-017) approved | Owner replied `APPROVE GATE 6` after the Gate 6 review; PR #6 merged as d85befa | Owner |
| 2026-12-05 | 7 | Drift reference is the 250 visible feature rows just before the current 60-row window, not a reference window stored with the deployed model (plan 5.2) | Replay bars (2025 prices) and the 2013-2018 training data are different regimes (risk R1); a stored training reference would flag drift on every event (D-018) | Owner ("APPROVE GATE 7", 2026-12-05) |
| 2026-12-05 | 7 | Performance and bias monitor (matured Brier, signed calibration error, plan 5.2) deferred; only input drift triggers retraining | Scope kept to input drift at Gate 7; the quality gate still compares Brier on matured labels before any promotion (D-018) | Owner ("APPROVE GATE 7", 2026-12-05) |
| 2026-12-05 | 9 | `CONFIG_CHANGE` evidence is written to the local `agent_events.jsonl` only, not to the central `/v1/agent-events` (plan 8.5 item 8) | The README action enum has no `CONFIG_CHANGE`, so the central API may reject it with 422 (D-020) | Owner ("APPROVE GATE 9", 2026-12-05) |
| 2026-12-05 | 9 | No TLS proxy in front of the URL window at Gate 9 (plan 8.5, 16.2) | Every published port is bound to 127.0.0.1; TLS applies when the service is exposed beyond localhost and comes with deployment (D-020) | Owner ("APPROVE GATE 9", 2026-12-05) |
| 2026-12-05 | 10 | Gate 10 uses branch `ci/ghcr-publish` instead of `ci/docker-compose-ghcr` (part 2) | `ci/docker-compose-ghcr` was already merged for Gate 9 (PR #9) | Engineering choice |

## Post-Gate-12 backlog (owner, 2026-12-05: "first lets finish all the gates so that our work is finished then we can fix all of this")
Departures from the plan found during the Gate 8 review that were not approved. They are fixed after Gate 12, not before.

1. Gate 4: the MLflow server runs from its own image, not the app image (unapproved deviation).
2. Gate 6: bar snapshots are canonical re-encodings, not the exact received bytes.
3. Gate 6: replay required `MARKET_API_URL` at start-up (fixed in Gate 9, D-020).
4. Gate 7: the candidate smoke test reloads in-process, not in an isolated process (plan 5.5 step 3), and PSI bin edges are not recorded (plan 5.2).
5. Gate 7: the human review step "one API prediction after promotion and one after rollback" was not done live.
6. Gate 8: the agent has no metrics endpoint of its own; Prometheus scrapes its state through the API (the plan test list says `api` and `agent` targets UP).
