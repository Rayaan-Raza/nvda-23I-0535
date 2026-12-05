# Deploying on OCI Always Free with a public HTTPS link

The whole Compose stack runs on one Oracle Cloud Always Free VM. Caddy serves it at
`https://<ip-with-dashes>.sslip.io` with a free Let's Encrypt certificate. A systemd
timer deploys every new commit on `main` within 5 minutes. Cost: $0, as long as only
Always Free shapes are used.

## 1. Accounts (owner)
1. **Oracle Cloud Free Tier** at <https://signup.cloud.oracle.com>. A card is needed
   for identity verification only; Always Free resources are not charged. Choose the
   **home region** carefully: Always Free A1 capacity exists only there and it cannot be
   changed later. Pick one near you with A1 availability.
2. Nothing else. The repository is public, so the VM clones it without credentials, and
   sslip.io needs no sign-up.

Do not upgrade the account to Pay As You Go unless you mean to; Always Free resources
stay free either way, but other shapes would then be billed.

## 2. Create the VM (owner, OCI console)
1. Menu → Compute → Instances → **Create instance**.
2. Name `nvda`. Image: **Canonical Ubuntu 24.04**. Shape: **Ampere VM.Standard.A1.Flex**,
   2 OCPU and 12 GB memory. Both carry the "Always Free-eligible" label.
   If the console says *Out of capacity*, retry later or in another availability
   domain. The fallback, VM.Standard.E2.1.Micro (1 GB RAM), is too small for the full
   stack.
3. Networking: create a new VCN with a **public subnet**, and keep "Assign a public IPv4
   address" on.
4. SSH keys: let the console generate a key pair and **download the private key**, or
   paste your own public key.
5. Boot volume: the default (about 47 GB) is fine; Always Free covers up to 200 GB.
6. Create, then copy the **Public IP address** from the instance page.

## 3. Open ports 80 and 443 (owner, OCI console)
Instance page → subnet link → **Security** (or *Security Lists*) → Default Security
List → **Add Ingress Rules**, twice:

| Source CIDR | IP protocol | Destination port |
|---|---|---|
| `0.0.0.0/0` | TCP | 80 |
| `0.0.0.0/0` | TCP | 443 |

Port 22 is already open. Do not open 5000, 8000, 9090, 9093 or 3000: those services
stay on 127.0.0.1 and are reached through an SSH tunnel (section 6).

## 4. Bootstrap (owner, on the VM)
```bash
ssh -i <private-key> ubuntu@<public-ip>
git clone https://github.com/Rayaan-Raza/nvda-23I-0535.git
cd nvda-23I-0535
bash deploy/oci/setup.sh
```
`setup.sh` installs Docker, uv and iptables rules for 80/443. It creates `.env`
(`SITE_ADDRESS`, `CONFIG_ADMIN_TOKEN`) and the secret files, runs `dvc pull` from the
in-repo remote, and starts the stack with Caddy. If no model is active it trains and
activates one, and it enables the `nvda-update.timer`. The first run takes about
10–15 minutes, mostly image builds. It is safe to re-run.

When it finishes it prints the link, for example `https://129-146-12-34.sslip.io/health`.

## 5. Configure the replay week (owner, on the VM)
```bash
nano .env
#   DATA_MODE=replay
#   MARKET_API_TOKEN=<from the instructor>
#   SESSION_ID=<from the instructor>
#   MARKET_API_URL=<base URL without /v1, or leave empty and use the URL window>
nano secrets/slack_webhook_url.txt     # paste the real Slack webhook
docker compose -f compose.yaml -f deploy/oci/compose.oci.yaml up -d
```
The admin token for the URL window (Gate 9) is `CONFIG_ADMIN_TOKEN` in `.env`. Read it
with `grep CONFIG_ADMIN_TOKEN .env` on the VM and never paste it in chat or commits.

## 6. Operating it
| Task | Command (on the VM, in the repo) |
|---|---|
| Status | `docker compose -f compose.yaml -f deploy/oci/compose.oci.yaml ps` |
| Logs | `docker compose -f compose.yaml -f deploy/oci/compose.oci.yaml logs --tail 100 -f api agent caddy` |
| Last auto-deploys | `journalctl -u nvda-update.service -n 50` |
| Deploy now | `deploy/oci/update.sh --force` |
| Pause auto-deploy (for example during a replay freeze) | `sudo systemctl disable --now nvda-update.timer` |
| Resume auto-deploy | `sudo systemctl enable --now nvda-update.timer` |
| Grafana / MLflow / Prometheus from your laptop | `ssh -i <key> -L 3000:127.0.0.1:3000 -L 5000:127.0.0.1:5000 -L 9090:127.0.0.1:9090 ubuntu@<public-ip>`, then open `http://localhost:3000` |

Public paths: `/health`, `/ready`, `/prediction/latest`, `/agent/status` and the URL
window at `/` once Gate 9 is merged. `/metrics` returns 404 publicly; Prometheus scrapes
it on the internal network.

## 7. What can go wrong
- **Out of capacity** for A1 in the home region: retry at another time or in another
  availability domain.
- **Idle reclamation**: Oracle may reclaim an Always Free instance that stays below 20%
  CPU, network and memory for 7 days. The stack's memory use keeps it above that (PLAN.md R3).
- **Certificate not issued**: ports 80/443 must be open in both the security list and
  the VM firewall, and `SITE_ADDRESS` must match the current public IP. Check with
  `docker compose ... logs caddy`.
- **A bad commit on `main`** is deployed automatically. Pause the timer for the replay
  week once the release is frozen (Gate 12).
- **Public IP changes** if the instance is terminated and recreated, but not on reboot.
  Fix `SITE_ADDRESS` in `.env`, then run `deploy/oci/update.sh --force`.
