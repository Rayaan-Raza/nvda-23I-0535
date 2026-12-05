#!/usr/bin/env bash
# One-time bootstrap of a cloud VM (Azure or OCI; Ubuntu 22.04/24.04, x86_64 or ARM64).
# Run from the repository root of a fresh clone, as the VM's admin user:
#   git clone https://github.com/Rayaan-Raza/nvda-23I-0535.git && cd nvda-23I-0535
#   bash deploy/vm/setup.sh
# Optional: SITE_ADDRESS=<dns-name> bash deploy/vm/setup.sh to use a DNS name (for
# example an Azure DNS label) instead of <ip-with-dashes>.sslip.io.
# Idempotent: re-running keeps existing .env values, secrets and volumes.
# No secret value is ever printed.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_DIR"
RUN_USER="$(id -un)"
COMPOSE="docker compose -f compose.yaml -f deploy/vm/compose.vm.yaml"

step() { printf '\n==> %s\n' "$*"; }

step "Docker Engine and Compose plugin (official Docker apt repository)"
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq ca-certificates curl git python3
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -qq
  sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
sudo systemctl enable --now docker
sudo usermod -aG docker "$RUN_USER"

step "Swap (headroom for image builds and retraining on VMs under 8 GB)"
mem_kb="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
if (( mem_kb < 8000000 )) && ! swapon --show | grep -q .; then
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

step "uv (for dvc pull on the host)"
if ! command -v uv >/dev/null 2>&1 && [[ ! -x "$HOME/.local/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"

step "Host firewall: allow 80 and 443 (Oracle images reject them by default; harmless elsewhere)"
for port in 80 443; do
  sudo iptables -C INPUT -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null \
    || sudo iptables -I INPUT 1 -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT
done
sudo iptables -C INPUT -p udp --dport 443 -j ACCEPT 2>/dev/null \
  || sudo iptables -I INPUT 1 -p udp --dport 443 -j ACCEPT
if command -v netfilter-persistent >/dev/null 2>&1; then
  sudo netfilter-persistent save >/dev/null
else
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables-persistent
  sudo netfilter-persistent save >/dev/null
fi

step ".env and secrets (existing values are never overwritten)"
[[ -f .env ]] || cp .env.example .env
set_env_if_missing() {  # name value
  if ! grep -qE "^$1=.+" .env; then
    sed -i "/^$1=/d" .env
    printf '%s=%s\n' "$1" "$2" >> .env
  fi
}
if [[ -z "${SITE_ADDRESS:-}" ]]; then
  public_ip="$(curl -fsS https://api.ipify.org)"
  SITE_ADDRESS="${public_ip//./-}.sslip.io"
fi
set_env_if_missing SITE_ADDRESS "$SITE_ADDRESS"
set_env_if_missing CONFIG_ADMIN_TOKEN "$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')"
chmod 600 .env
mkdir -p secrets
[[ -f secrets/postgres_password.txt ]] || python3 -c "import secrets;open('secrets/postgres_password.txt','w').write(secrets.token_urlsafe(24))"
[[ -f secrets/grafana_admin_password.txt ]] || python3 -c "import secrets;open('secrets/grafana_admin_password.txt','w').write(secrets.token_urlsafe(18))"
[[ -f secrets/slack_webhook_url.txt ]] || printf 'https://hooks.slack.com/services/REPLACE/WITH/REAL_WEBHOOK' > secrets/slack_webhook_url.txt
chmod 600 secrets/*

step "Python environment and DVC data"
uv sync --frozen --quiet
uv run --frozen dvc pull --quiet

step "Build and start the stack"
sg docker -c "$COMPOSE up --build -d --remove-orphans"

step "Train and activate a model if none is active"
for _ in $(seq 60); do
  curl -fsS http://127.0.0.1:${MLFLOW_HOST_PORT:-5000}/health >/dev/null 2>&1 && break
  sleep 5
done
active="$(curl -sS http://127.0.0.1:8000/ready | python3 -c 'import json,sys;print(json.load(sys.stdin).get("model_version") or "")' 2>/dev/null || true)"
if [[ -z "$active" ]]; then
  sg docker -c "$COMPOSE run --rm --no-deps -e GIT_SHA=$(git rev-parse HEAD) agent \
    python -m nvda_market_intelligence.lifecycle.train \
    --data /data/nvda.csv --data-version data-v2 --dvc-rev $(git rev-list -n 1 data-v2)"
  sg docker -c "$COMPOSE restart api"
else
  echo "active model: $active"
fi

step "Auto-deploy from origin/main every 5 minutes (systemd timer)"
sudo tee /etc/systemd/system/nvda-update.service >/dev/null <<EOF
[Unit]
Description=Deploy new commits from origin/main (NVDA stack)
Wants=network-online.target
After=network-online.target docker.service

[Service]
Type=oneshot
User=${RUN_USER}
WorkingDirectory=${REPO_DIR}
ExecStart=${REPO_DIR}/deploy/vm/update.sh
EOF
sudo tee /etc/systemd/system/nvda-update.timer >/dev/null <<'EOF'
[Unit]
Description=Check origin/main for new commits every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF
chmod +x deploy/vm/update.sh
sudo systemctl daemon-reload
sudo systemctl enable --now nvda-update.timer

step "Done"
site="$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-)"
echo "Public link:  https://${site}/health   (the certificate can take a minute on first start)"
echo "Admin token for the URL window is CONFIG_ADMIN_TOKEN in .env (not printed)."
echo "Replace secrets/slack_webhook_url.txt with the real webhook for Slack alerts."
