# NVDA Market Intelligence: operator shortcuts (Gate 9). Run from the repo root.
.PHONY: init up down test train smoke logs

# Create any missing git-ignored secret file so `docker compose up --build -d` works on a
# fresh clone. Existing files are never overwritten. Replace the Slack placeholder with a
# real Incoming Webhook to receive alerts.
init:
	@mkdir -p secrets
	@test -f secrets/postgres_password.txt || python -c "import secrets;open('secrets/postgres_password.txt','w').write(secrets.token_urlsafe(24))"
	@test -f secrets/grafana_admin_password.txt || python -c "import secrets;open('secrets/grafana_admin_password.txt','w').write(secrets.token_urlsafe(18))"
	@test -f secrets/slack_webhook_url.txt || printf 'https://hooks.slack.com/services/REPLACE/WITH/REAL_WEBHOOK' > secrets/slack_webhook_url.txt
	@test -f .env || cp .env.example .env
	@echo "secrets and .env present (values not shown)"

up: init
	docker compose up --build -d

down:
	docker compose down

# Lint and the full test suite (unit, contract, integration) with the locked toolchain.
test:
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest -q

# Train inside the deployment's app image and register/activate the next model version.
train:
	docker compose run --rm --no-deps -e GIT_SHA=$$(git rev-parse HEAD) agent \
	  python -m nvda_market_intelligence.lifecycle.train \
	  --data /data/nvda.csv --data-version data-v2 --dvc-rev $$(git rev-list -n 1 data-v2)

smoke:
	curl -fsS http://127.0.0.1:8000/health && echo
	curl -sS -o /dev/null -w "ready %{http_code}\n" http://127.0.0.1:8000/ready
	curl -fsS http://127.0.0.1:8000/agent/status && echo
	curl -fsS http://127.0.0.1:9090/-/healthy && echo
	curl -fsS http://127.0.0.1:3000/api/health && echo

logs:
	docker compose logs --tail 100
