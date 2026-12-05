#!/usr/bin/env bash
# Pull-based continuous deployment for the OCI VM. Run by nvda-update.timer every
# 5 minutes: when origin/main has new commits it fast-forwards, refreshes DVC data
# and rebuilds/restarts the stack. Named volumes (state, evidence, models, certs)
# are kept. `update.sh --force` redeploys even without new commits.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_DIR"
COMPOSE=(docker compose -f compose.yaml -f deploy/oci/compose.oci.yaml)
export PATH="$HOME/.local/bin:$PATH"

exec 9>/tmp/nvda-update.lock
flock -n 9 || { echo "another update is running"; exit 0; }

git fetch --quiet --tags origin main
local_rev="$(git rev-parse HEAD)"
remote_rev="$(git rev-parse origin/main)"

if [[ "$local_rev" == "$remote_rev" && "${1:-}" != "--force" ]]; then
  exit 0
fi

echo "deploying ${remote_rev} (was ${local_rev})"
git merge --ff-only --quiet origin/main
uv run --frozen dvc pull --quiet
"${COMPOSE[@]}" up --build -d --remove-orphans
docker image prune -f >/dev/null
echo "deployed $(git rev-parse --short HEAD)"
