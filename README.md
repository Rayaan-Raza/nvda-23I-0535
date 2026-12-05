# NVDA Market Intelligence

An autonomous MLOps service that estimates, at each NVIDIA (NVDA) session close,

`P(close[t+1] > close[t] | information through t)`

It ingests and validates bars and makes leakage-safe probability predictions.
During the instructor's replay it submits forecasts idempotently and records
evidence. It also detects drift, retrains automatically and promotes or rejects
candidate models through a fixed quality gate. Operation is monitored with
Prometheus, Grafana and Alertmanager→Slack.

> **Not** a trading system and not investment advice. It is a simulated research service for coursework.
> There is no customer UI: the REST API is the interface.

**Status:** under construction, delivered gate by gate. See [PLAN.md](PLAN.md) for the live gate table
and [DECISIONS.md](DECISIONS.md) for the rationale behind each design choice.

## Architecture (target)
```text
Instructor API  <── outbound HTTPS only ──  agent (poll · validate · drift · predict · submit · retrain)
                                               │
 api (FastAPI :8000, localhost) ──────────── PostgreSQL (ledger, outbox, receipts, MLflow backend)
                                               │
 MLflow (runs/artifacts) · DVC (data versions) · Prometheus → Grafana · Alertmanager → Slack
```
The api and agent are separate containers built from one image. All state lives in named volumes.

## Repository layout (grows gate by gate)
| Path | Purpose |
|---|---|
| `docs/NVDA_MLOPS_ENGINEERING_EXECUTION_PLAN.md` | Original plan of record |
| `PLAN.md`, `DECISIONS.md` | Execution status and ADRs |
| `src/nvda_market_intelligence/` | Application package: `config`, `data` (ingest/validate), `features` (labels, causal features), `models` (candidates, metrics, evaluation), `contracts` (Pydantic envelope and status), `persistence` (agent state store), `api` (FastAPI app and Prometheus metrics), `lifecycle` (training, model registry, run export), `market` (instructor API client, canonical hash), `agent` (ledger, evidence, decisions, replay loop), `mock_market` (local mock of the instructor API) |
| `compose.yaml`, `docker/` | Compose stack (PostgreSQL, MLflow, api) and the image build contexts |
| `reports/evaluation/` | Generated Gate 3 evaluation report, summary and DVC metrics |
| `tests/` | `unit`, `contract`, `integration`, `chaos` suites |
| `.github/workflows/ci.yml` | CI on push and pull request |
| `.github/workflows/publish.yml` | Multi-arch app image build and GHCR publish (Gate 10) |
| `prompts.jsonl`, `docs/prompts/` | AI-assistance log (assignment requirement) |
| `submission.json`, `challenge.md` | Submission metadata and the in-lab challenge |

## Prerequisites
- Git, Docker Desktop with the Compose v2 plugin, and WSL2 on Windows.
- [uv](https://docs.astral.sh/uv/) for local development. It provides Python 3.12 and the locked environment.

## Local development (offline mode)
```bash
cp .env.example .env            # then edit; never commit .env
uv sync --locked                # creates .venv with Python 3.12 and exact pins
uv run ruff check . && uv run ruff format --check .
uv run pytest
```
Later gates will add `docker compose up --build -d`, `make test` and `make train`.

## Data and versioning (DVC)
- **Source:** `data/raw/all_stocks_5yr.csv`, the instructor's 505-ticker file (sha256 `6aea253c…16cf`), tracked immutably by DVC.
- **Pipeline:** `dvc repro` runs the `prepare` stage in `dvc.yaml`:
  1. Filter `Name == "NVDA"` *before* any shift.
  2. Sort by date (stable).
  3. Validate against the README rules. Any violation aborts the stage; nothing is repaired.
  4. Write the six-column `data/processed/nvda.csv` and `data/manifests/nvda_dataset_manifest.json` (hashes, profile, validation report, code hash).
- **Versions:** both are tagged in Git.

  | Tag | Cutoff | Rows | nvda.csv sha256 |
  |---|---|---:|---|
  | `data-v1` | through 2017-02-07 | 1,007 | `4f32dd79…1f11` |
  | `data-v2` | full, through 2018-02-07 | 1,259 | `7d6111d0…7d48` |
- **Retrieval:** no credentials needed. The DVC remote (`dvc-remote/`) is committed in this repo.
  ```bash
  uv run dvc pull                                                   # current version
  uv run dvc get . data/processed/nvda.csv --rev data-v1 -o nvda_v1.csv  # any version
  ```

## Features and model evaluation
- **Target:** `y[t] = 1` iff `close[t+1] > close[t]`; ties are DOWN; the newest bar has no label.
- **Features:** 15 causal, scale-free columns (returns, range, gap, volatility, close/SMA, relative volume), so the 2021 and 2024 splits do not move them (DECISIONS.md D-007).
- **Protocol:** chronological 80/20 split, expanding walk-forward CV on the first 80%, logreg C tuned there, holdout scored once (D-013).
- **Run it:** `uv run dvc repro evaluate` (or `uv run python -m nvda_market_intelligence.models.evaluate --data data/processed/nvda.csv --report ... --metrics ... --summary ...`).
- **Result on data-v2:** see [reports/evaluation/summary.md](reports/evaluation/summary.md). The selected logreg (C=1e-4) scores holdout Brier 0.2463 vs 0.2499 for the instructor's rolling baseline. The signal is weak and the report says so.

## MLflow and model lifecycle
```bash
python -c "import secrets,pathlib; pathlib.Path('secrets').mkdir(exist_ok=True); pathlib.Path('secrets/postgres_password.txt').write_text(secrets.token_hex(24))"
docker compose up -d --build postgres mlflow        # UI: http://127.0.0.1:${MLFLOW_HOST_PORT:-5000}
export MLFLOW_TRACKING_URI=http://127.0.0.1:${MLFLOW_HOST_PORT:-5000} MODEL_DIR=models
uv run dvc get . data/processed/nvda.csv --rev data-v1 -o nvda_v1.csv
uv run python -m nvda_market_intelligence.lifecycle.train --data nvda_v1.csv --data-version data-v1 --dvc-rev "$(git rev-parse 'data-v1^{commit}')"
uv run python -m nvda_market_intelligence.lifecycle.train --data data/processed/nvda.csv --data-version data-v2 --dvc-rev "$(git rev-parse 'data-v2^{commit}')" --manifest-out evidence/manifests/model_manifest.json
```
- Each training is one MLflow run (experiment `nvda-next-session-direction`) with params, per-fold metrics, data/DVC/Git provenance and the exact model bytes.
- The model store (`MODEL_DIR`) keeps immutable versions `nvda-v1`, `nvda-v2`, …, an atomically replaced `active.json` and an append-only `history.jsonl`. Every load re-checks the SHA-256 first.
- Evidence: [model manifest](evidence/manifests/model_manifest.json), [run export](evidence/mlflow/runs_export.json), [promotion history](evidence/manifests/promotion_history.jsonl).

## Student API (port 8000)
| Endpoint | Description |
|---|---|
| `GET /health` | 200 `{status:"ok", roll_no}` (`roll_no` is a string, leading zeros kept) |
| `GET /ready` | 200 when the active model is verified and loaded, else 503; body `{ready, model_version}`. Reloads when `active.json` changes |
| `GET /prediction/latest` | Last attempted prediction envelope; 404 before the first attempt; never contains secrets |
| `GET /metrics` | Prometheus text exposition |
| `GET /agent/status` | `{roll_no, last_event_id, state, last_action, model_version, drift_detected, last_receipt_id}`; fields are null before the first event |

- Agent `state`: `STARTING`, `WAITING`, `PROCESSING`, `CLOSED`, `FINISHED`, `ERROR`.
- Agent `last_action`: `FETCH`, `VALIDATE`, `DRIFT_CHECK`, `RETRAIN_REQUESTED`, `TRAIN`, `QUALITY_CHECK`, `PROMOTE`, `REJECT`, `PREDICT`, `SUBMIT`, `ABSTAIN`, `ERROR`.
- Metrics: `nvda_predictions_total{status="PREDICTED"|"ABSTAINED"}`, `nvda_data_validation_failures_total`, `nvda_drift_detected` (0/1), `nvda_model_retrains_total{outcome="promoted"|"rejected"|"failed"}`, `nvda_prediction_latency_seconds` (histogram), `nvda_submission_failures_total`, plus `nvda_model_info{model_version}` and `nvda_api_ready`. All required series exist with value 0 before the first event.

```
docker compose up -d --build api
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
curl http://127.0.0.1:8000/metrics
```
The API reads agent state from `STATE_DIR` and never writes it (see DECISIONS.md D-015). The one exception, from Gate 9, is the instructor API URL saved through the URL window, which the api writes to the ledger's `runtime_config` (see [Instructor API URL window](#instructor-api-url-window)).

## Replay agent
`python -m nvda_market_intelligence.agent` polls the instructor API (`GET /v1/session`, `GET /v1/bars?limit=`) and submits with `POST /v1/predictions` and `POST /v1/agent-events`. Every request carries the bearer token. `MARKET_API_URL` is a base URL without `/v1`.

| Phase | Agent behaviour |
|---|---|
| `WAITING` | No prediction and no bar fetch; keeps polling the session. |
| `OPEN` | Fetches bars and checks that `session_id`, `event_id` and `as_of` match the session response (otherwise discards and polls again). Makes one decision per event, stores the exact envelope in the outbox before sending, sends it with retries and stores the receipt. |
| `CLOSED` | No new submission. An identical retry of a `PENDING` payload may recover a lost receipt; a 409 marks it `CLOSED_UNSENT`. |
| `FINISHED` | Stops prediction polling and keeps delivering evidence until `evidence_deadline_utc`. |

- Decisions: `INVALID_DATA` (Gate 2 validator failed; raw snapshot kept), `INSUFFICIENT_DATA` (fewer bars than the feature warm-up), `MODEL_UNAVAILABLE` (no verified model, or trained after `as_of`), otherwise `PREDICTED`. `drift_detected` reflects the drift check (see [Drift and retraining](#drift-and-retraining)).
- Agent `state`: `STARTING`, `NOT_CONFIGURED`, `WAITING`, `PROCESSING`, `CLOSED`, `FINISHED`, `ERROR`. The state store from Gate 5 is updated after each step.
- Idempotency: the outbox (SQLite `STATE_DIR/agent_ledger.sqlite3`, unique per session, roll number and event id) keeps the exact payload bytes. After a restart a `PENDING` row is resent with the same bytes to the same base URL, and an accepted event is never decided again. Evidence events are delivered after the prediction and never delay it.

| Response | Behaviour |
|---|---|
| Transport error, timeout, 503 | Retry with exponential backoff (0.5 s doubling, max 5 s), identical bytes, until the event deadline (predictions) or evidence cutoff (agent-events) |
| 429 | Same, honouring `Retry-After` |
| 401, 403, 422 | Not retried; configuration or contract error, counted as a submission failure |
| 409 | Closed, stale or conflicting event; not retried |
| 201 | New receipt stored |
| 200 | Identical retry; original receipt stored |

Nothing is marked accepted without a receipt. Per-request timeout: `HTTP_TIMEOUT_SECONDS`.

- Evidence under `EVIDENCE_PATH` (append-only UTF-8 JSONL, never containing the token):
  - `predictions.jsonl`: `timestamp_utc`, `roll_no`, `session_id`, `event_id`, `attempt_no`, `payload`, `http_status`, `receipt`, `error` (one line per attempted request, failures included)
  - `agent_events.jsonl`: `timestamp_utc`, `roll_no`, `session_id`, `event_id`, `action`, `outcome`, `model_version`, `details`
  - `agent_receipts.jsonl`: `payload`, `http_status`, `receipt`, `timestamp_utc`, `error`
  - `snapshots/`: the bars response used for each decision (first fetch per event, stored as sorted compact JSON of the parsed response)
- Offline vs replay: `DATA_MODE=offline` never constructs a market client, decides once on the local `DATASET_PATH` and logs locally (a test proves zero connections to `MARKET_API_URL`). `DATA_MODE=replay` talks to the instructor API.
- Runtime instructor URL: the agent reads `market_api_url` from the ledger's `runtime_config` at the start of every poll. Precedence: saved value, then `MARKET_API_URL`, then unset (the agent waits in `NOT_CONFIGURED`). From Gate 9, replay starts without `MARKET_API_URL` (token and session are still required). A `PENDING` envelope is always retried against the URL it was first sent to. Set the URL through the [Instructor API URL window](#instructor-api-url-window) (DECISIONS.md D-016, D-020).

Run locally against the mock:
```bash
uv run python -m nvda_market_intelligence.mock_market --data data/processed/nvda.csv --token devtoken --roll-no 23I-0535 --warmup-rows 1007 --port 8100
DATA_MODE=replay MARKET_API_URL=http://127.0.0.1:8100 MARKET_API_TOKEN=devtoken SESSION_ID=mock-session uv run python -m nvda_market_intelligence.agent
```
Or with Compose (mock profile, internal network only; `MARKET_API_TOKEN` is a throwaway local value, `MARKET_API_URL=http://mock-market:8100`, `DATA_MODE=replay` and `SESSION_ID=mock-session` set for the `agent` service):
```bash
docker compose --profile mock up -d api mock-market agent
```
The mock auto-opens an event every 20 s from row 1007 of the dev CSV. With the dev data, `as_of` precedes nvda-v2's `trained_through`, so the agent correctly abstains `MODEL_UNAVAILABLE` unless nvda-v1 is active in the mounted model store.

The mock is for development only; the central API is never called during development. See DECISIONS.md D-017.

## Drift and retraining
The agent checks input drift on every processed event and retrains in the background when drift is confirmed. All thresholds are frozen in `src/nvda_market_intelligence/lifecycle/policy.py`; the module reads no environment variables and its SHA-256 (`policy_sha256()`) is written into every `DRIFT_CHECK` detail and candidate manifest (DECISIONS.md D-018).

| Setting | Value |
|---|---|
| Monitored features | `ret_1`, `vol_20`, `range_pct`, `rel_volume_20` |
| Statistic | PSI, 10 quantile bins from the reference window, epsilon 1e-4 for empty bins |
| Current window | 60 most recent valid feature rows |
| Reference window | 250 visible feature rows immediately before the current window |
| Drift | at least 2 features with PSI >= 0.25 |
| Confirmation | 2 consecutive valid events |
| Too few rows | `INSUFFICIENT_WINDOW` (no statistic) |
| Invalid bars | `INVALID_DATA`, counted as a validation failure, never as drift |

- **Episodes** (ledger `runtime_config`, key `drift_episode`): `RETRAIN_REQUESTED` (on confirmation) → `BLOCKED_INSUFFICIENT_LABELS`, `PROMOTED` or `REJECTED` (a training error is treated as blocked and retried); `RESOLVED` when drift clears. One `RETRAIN_REQUESTED` per episode; a blocked episode retries on each later event; a new episode starts only after the previous one resolved.
- **Retraining** runs in a background thread (one at a time) and never blocks polling or submission. The agent keeps predicting with the incumbent while drift is present.
- **Quality gate**: a logistic regression candidate is fitted on all matured labelled rows except the last 60 (at least 250 rows, else `BLOCKED_INSUFFICIENT_LABELS`); candidate and incumbent are scored on those same last 60 rows. The candidate passes only if its probabilities are finite and in [0, 1], its Brier is <= incumbent Brier - 0.001, and its balanced accuracy is at most 0.05 below the incumbent's (when both classes are present).
- **Promotion**: every candidate is registered as an immutable `nvda-vN` (hash verified, reloaded, smoke prediction); only a passing one is activated (atomic `active.json`, `history.jsonl` action `PROMOTE`). Roll back with `registry.rollback`. The `agent` service mounts the model store read-write; the api stays read-only.
- **Evidence**: `agent_events.jsonl` actions `DRIFT_CHECK`, `RETRAIN_REQUESTED`, `TRAIN`, `QUALITY_CHECK`, `PROMOTE` or `REJECT`; metrics `nvda_drift_detected` and `nvda_model_retrains_total{outcome}`. With `MLFLOW_TRACKING_URI` set, each candidate training is also one MLflow run; otherwise the candidate manifest is the lineage record.

## Monitoring and alerts
| Service | URL (localhost only) | Notes |
|---|---|---|
| Prometheus | http://127.0.0.1:9090 | scrapes `api:8000/metrics`; rules in `monitoring/prometheus/rules/nvda.yml` |
| Alertmanager | http://127.0.0.1:9093 | routes every alert to Slack `#nvda-alerts` |
| Grafana | http://127.0.0.1:3000 | user `admin`, password from `secrets/grafana_admin_password.txt`; dashboard "NVDA Market Intelligence" |

Alerts: NvdaApiDown, NvdaApiNotReady, NvdaDataQualityFailure, NvdaDriftDetected, NvdaModelRetrained (a drift-triggered retrain finished as promoted or rejected), NvdaRetrainFailed, NvdaSubmissionFailures.

Secrets (git-ignored, one line each, created by the owner):
- `secrets/slack_webhook_url.txt`: the Slack Incoming Webhook. Alertmanager reads it with `api_url_file`; it is never in config, env, logs or Git.
- `secrets/grafana_admin_password.txt`: any strong password.

Check the configs exactly as CI does:
```bash
docker run --rm --entrypoint promtool -v "$PWD/monitoring/prometheus:/etc/prometheus:ro" prom/prometheus:v3.5.0 check config /etc/prometheus/prometheus.yml
docker run --rm --entrypoint promtool -v "$PWD/monitoring/prometheus:/etc/prometheus:ro" -w /etc/prometheus/tests prom/prometheus:v3.5.0 test rules nvda_rules_test.yml
```

## Instructor API URL window
The instructor can point a running deployment at their market server without SSH, editing `.env` or restarting containers (owner plan section 8.5, DECISIONS.md D-020).

1. Open http://127.0.0.1:8000/ in a browser. With no URL configured, a modal asks for the **Instructor API URL** (base URL without `/v1`, for example `https://<instructor-host>`). With one configured, the page shows the active URL and a **Change** button.
2. Enter the URL and the admin token (a password field; `CONFIG_ADMIN_TOKEN`), then **Save**. On success the agent uses the new URL from its next poll.

The same with curl (`CONFIG_ADMIN_TOKEN` is shared with the instructor out of band; never paste it into a tracked file):
```bash
curl http://127.0.0.1:8000/config/market-api
curl -X PUT http://127.0.0.1:8000/config/market-api   -H "Authorization: Bearer $CONFIG_ADMIN_TOKEN"   -H "Content-Type: application/json"   -d '{"market_api_url": "https://<instructor-host>"}'
```

| Endpoint | Behaviour |
|---|---|
| `GET /` | The static page with the modal |
| `GET /config/market-api` | `{market_api_url, source, set_at_utc, set_by, allow_runtime}`; `source` is `runtime`, `env` or `unset`. Never returns the token |
| `PUT /config/market-api` | Needs `Authorization: Bearer <CONFIG_ADMIN_TOKEN>` (401 otherwise). 403 when `ALLOW_RUNTIME_API_URL=false` or `CONFIG_ADMIN_TOKEN` is empty. At most 5 PUTs per minute (429) |

Validation before a URL is saved:
- `https` only; `http` is accepted only for `localhost`, `127.0.0.1`, `::1` and the Compose service `mock-market` (local testing).
- A trailing `/` is stripped; a URL ending in `/v1` is rejected.
- No credentials, query string or fragment.
- Reachability probe: `GET <url>/v1/session` with the `MARKET_API_TOKEN` bearer must return 200 and a JSON object within 5 s. Otherwise the response is 422 with the HTTP status or "unreachable", and the old URL stays active.

A saved URL is stored in the ledger's `runtime_config` (it survives restarts), appended to the ledger table `config_changes`, logged as a `CONFIG_CHANGE` line (old URL, new URL, probe result) in `agent_events.jsonl` and counted by `nvda_market_api_config_changes_total`. `CONFIG_CHANGE` is not sent to the central `/v1/agent-events`, because it is not in the README action enum. A URL that fails the reachability probe is also logged as `CONFIG_CHANGE` with outcome `REJECTED`, and the previous URL stays active.

Precedence: URL saved through the window > `MARKET_API_URL` > unset. When unset in replay mode, the agent state is `NOT_CONFIGURED` and `/ready` returns 503 with reason "market API URL not configured". A `PENDING` envelope is still retried against the URL it was first sent to.

## Live deployment (Render)
**URL: <https://nvda-23i-0535.onrender.com/>**

One free Render web service runs the API and the agent in a single container (`render.yaml`, `docker/render/Dockerfile`, `docker/render/start.sh`). Render redeploys it on every commit to `main`. Owner setup steps are in [docs/deploy-render.md](docs/deploy-render.md).

### What the instructor can open (no login)
| URL | Shows |
|---|---|
| [`/`](https://nvda-23i-0535.onrender.com/) | URL window: set the instructor API base URL (needs the admin token) |
| [`/health`](https://nvda-23i-0535.onrender.com/health) | Liveness and `roll_no` `23I-0535` |
| [`/ready`](https://nvda-23i-0535.onrender.com/ready) | 200 when the model is loaded. In replay mode, 503 with reason "market API URL not configured" until a URL is set |
| [`/prediction/latest`](https://nvda-23i-0535.onrender.com/prediction/latest) | Last PREDICTED or ABSTAINED envelope (404 before the first decision) |
| [`/agent/status`](https://nvda-23i-0535.onrender.com/agent/status) | Agent state, session, last event and model version |
| [`/config/market-api`](https://nvda-23i-0535.onrender.com/config/market-api) | Active instructor API URL and where it came from (never the token) |
| [`/metrics`](https://nvda-23i-0535.onrender.com/metrics) | Prometheus metrics (text) |

There is no Swagger UI (`/docs` is disabled).

### Modes
- **Offline (default):** the agent makes one decision on the baked NVDA dataset and exits; the API keeps serving that result. It never contacts the instructor API.
- **Replay:** the agent polls the instructor API, validates bars, checks drift, predicts or abstains, submits each event once and delivers evidence. If it exits, `start.sh` restarts it after 15 s.

### Testing against the instructor's API
1. **Owner, once:** in the Render dashboard → service → **Environment**, set `DATA_MODE=replay`, `MARKET_API_TOKEN` and `SESSION_ID` (issued by the instructor), then save. Render redeploys. `MARKET_API_URL` can stay empty.
2. **Owner:** send the instructor the `CONFIG_ADMIN_TOKEN` privately (Render generated it; it is on the same Environment page). Never put it in the repo, an issue or a public channel.
3. **Instructor:** open <https://nvda-23i-0535.onrender.com/> and enter the API base URL **without** `/v1` (for example `https://<instructor-host>`) and the admin token, then **Save**. The service probes `GET <url>/v1/session` with the student token first; a 422 means the URL was unreachable or rejected, and the old URL stays active. The same with curl:
   ```bash
   curl -X PUT https://nvda-23i-0535.onrender.com/config/market-api \
     -H "Authorization: Bearer $CONFIG_ADMIN_TOKEN" -H "Content-Type: application/json" \
     -d '{"market_api_url": "https://<instructor-host>"}'
   ```
4. **Instructor:** check `/ready` (now 200), then watch `/agent/status` and `/prediction/latest` as sessions open. Submissions, receipts and agent events arrive on the instructor's side at `/v1/predictions` and `/v1/agent-events`.

### Free-plan limits
- **Sleep:** the service sleeps after 15 minutes without traffic; the first request then takes about a minute. The `render-keepalive` workflow pings it every 10 minutes when the repository variable `RENDER_URL` is set, but GitHub may delay scheduled runs.
- **No persistent disk:** the ledger, outbox, receipts, evidence, the saved URL and promoted models reset on every restart and deploy (the baked model is restored). After a restart, set the URL again in the window (or set `MARKET_API_URL` in the dashboard). Do not merge to `main` during the replay week, because every merge redeploys.
- **512 MB RAM, shared CPU:** drift-triggered retraining may be slow or run out of memory.
- **No monitoring here:** Prometheus, Grafana, Alertmanager→Slack and MLflow run only in the local Compose stack ([Running with Compose](#running-with-compose)). Slack alert evidence is in `evidence/monitoring/`.

## Running with Compose
```bash
make init                     # creates missing git-ignored secret files (random Postgres and Grafana passwords, a Slack placeholder)
docker compose up --build -d  # or: make up
make smoke                    # curls the running stack
make test                     # ruff and pytest through uv on the host
make train                    # runs the trainer inside the app image (docker compose run)
make logs
make down
```
Replace the Slack placeholder in `secrets/slack_webhook_url.txt` with the real Incoming Webhook before relying on alerts.

| Service | Host port (127.0.0.1 only) |
|---|---|
| api | 8000 |
| mlflow | 5000 (`MLFLOW_HOST_PORT`) |
| prometheus | 9090 |
| alertmanager | 9093 |
| grafana | 3000 |

Every long-running service has a healthcheck, a restart policy and memory and CPU limits, and starts only after the services it depends on are healthy (see `compose.yaml`). State lives in named volumes, which survive `docker compose restart` and `docker compose down` followed by `up`; only `docker compose down -v` deletes them.

## Container image (GHCR)
The app image (api, agent, trainer and mock market) is built by the `image` workflow (`.github/workflows/publish.yml`, DECISIONS.md D-021) for `linux/amd64` and `linux/arm64`.

- **Where:** `ghcr.io/rayaan-raza/nvda-23i-0535`.
- **Tags:** `sha-<full commit sha>` for every push to `main`, the branch name, `latest` on `main`, and the semver version for `v*` tags. The image records its commit (`GIT_SHA` env variable and the `org.opencontainers.image.revision` label).
- **Pull requests** build both platforms without pushing; only pushes to `main` and `v*` tags publish. Each publish run checks that the pushed digest contains both platforms and writes `image@digest` and the commit to the run summary.

Pull and run the published image by digest (the digest is in the run summary) instead of building locally. `APP_IMAGE` replaces the local `nvda-app:dev` image for the `api`, `agent` and `mock-market` services:
```bash
docker pull ghcr.io/rayaan-raza/nvda-23i-0535@sha256:<digest>
APP_IMAGE=ghcr.io/rayaan-raza/nvda-23i-0535@sha256:<digest> docker compose up -d --no-build
```
If the pull is denied, the GHCR package is still private; the owner makes it public in the package settings on GitHub.

## Configuration
Every variable is documented in [.env.example](.env.example). The contract variables are
`ROLL_NO`, `DATA_MODE`, `DATASET_PATH`, `MARKET_API_URL`, `MARKET_API_TOKEN`, `SESSION_ID`,
`POLL_SECONDS`, `BARS_LIMIT`, `EVIDENCE_PATH` and `SLACK_WEBHOOK_URL`.
- `DATA_MODE=offline` needs no credentials and never contacts the instructor API.
- `DATA_MODE=replay` refuses to start unless `MARKET_API_TOKEN` and `SESSION_ID` are set. `MARKET_API_URL` may be empty: the agent then waits in `NOT_CONFIGURED` until the URL is set through the URL window.
- `CONFIG_ADMIN_TOKEN` protects `PUT /config/market-api` (empty disables it); `ALLOW_RUNTIME_API_URL=false` turns the window off so only `MARKET_API_URL` is used.
- Drift and quality-gate thresholds are frozen in source (DECISIONS.md D-008) and are not configured through env.

## Security
- Secrets (`MARKET_API_TOKEN`, `SLACK_WEBHOOK_URL`, DB passwords) live only in an untracked `.env` or in secret files.
- The code wraps them in a `Secret` type that is masked in repr, str and logs.
- CI runs a gitleaks secret scan and a `pip-audit` dependency scan.
