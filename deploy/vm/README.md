# Deploying on a cloud VM with a public HTTPS link

The whole Compose stack runs on one Ubuntu VM. Caddy serves it over HTTPS with a free
Let's Encrypt certificate, at an Azure DNS name or at `https://<ip-with-dashes>.sslip.io`.
A systemd timer deploys every new commit on `main` within 5 minutes. The same scripts
work on Azure (section A) and OCI (section B); only the console steps differ.

## A. Azure

### A1. Check what the VM will be billed to (owner)
Portal → **Subscriptions**. Note the subscription's offer:
- **Azure for Students** or another credit offer: the VM draws on the credit, and nothing
  is charged to a card. Remaining credit is shown under **Education** (students) or
  **Cost Management**.
- **Pay-As-You-Go**: the VM is billed to your card. Set a budget first
  (Cost Management → Budgets → for example $15 with an email alert).

### A2. Create the VM (owner, portal)
Virtual machines → **Create** → Azure virtual machine.

| Tab | Setting | Value |
|---|---|---|
| Basics | Resource group | new: `nvda-rg` (deleting it later removes everything) |
| Basics | Name / Region | `nvda` / one close to you |
| Basics | Availability options | No infrastructure redundancy required |
| Basics | Security type | Standard |
| Basics | Image | **Ubuntu Server 24.04 LTS – x64 Gen2** |
| Basics | Size | **Standard_B2s** (2 vCPU, 4 GB; about $0.04/h). `B2ms` (8 GB) if credit allows. The portal shows the price. |
| Basics | Authentication | SSH public key, username `azureuser`, *Generate new key pair*, then download the `.pem` when asked |
| Basics | Public inbound ports | Allow selected: **SSH (22), HTTP (80), HTTPS (443)** |
| Disks | OS disk size | **64 GiB**, Standard SSD (images and builds need room) |
| Networking | Public IP | the new one (Standard SKU, static) |
| Management | **Auto-shutdown** | **Off**. Student subscriptions often turn it on, which would stop the VM every night. |

Review + create → Create. Download the key, then open the VM page and copy the
**Public IP address**.

Optional, for a nicer link: VM page → click the public IP → **Configuration** →
DNS name label, for example `nvda-23i0535`. Save. The link becomes
`https://nvda-23i0535.<region>.cloudapp.azure.com`. Pass it to setup as `SITE_ADDRESS`
(A3).

### A3. Bootstrap (owner)
From PowerShell on your laptop:
```powershell
ssh -i $HOME\Downloads\nvda_key.pem azureuser@<public-ip>
```
If ssh rejects the key for being too open, right-click the `.pem` → Properties →
Security → Advanced, disable inheritance and leave only your own user.

On the VM:
```bash
git clone https://github.com/Rayaan-Raza/nvda-23I-0535.git
cd nvda-23I-0535
bash deploy/vm/setup.sh
# or, with the DNS label from A2:
# SITE_ADDRESS=nvda-23i0535.<region>.cloudapp.azure.com bash deploy/vm/setup.sh
```
Then continue with section C.

### A4. After the week
VM page → **Stop**, which deallocates it: compute billing stops, but the disk is still
billed a little. To stop all charges, delete the resource group `nvda-rg`.

## B. OCI Always Free (alternative)
1. Free Tier account at <https://signup.cloud.oracle.com>. Choose the home region carefully.
2. Compute → Instances → Create: Ubuntu 24.04, shape **Ampere VM.Standard.A1.Flex**
   (2 OCPU, 12 GB), public subnet with a public IPv4, and download the SSH key.
3. Subnet → Security List → Add Ingress Rules: `0.0.0.0/0` TCP 80 and `0.0.0.0/0` TCP 443.
4. `ssh -i <key> ubuntu@<public-ip>`, then clone and run `bash deploy/vm/setup.sh` as in A3.
   The script also opens 80/443 in the VM's own iptables, which Oracle images block.

## C. What setup.sh does, and the replay settings
`setup.sh` adds 4 GB of swap on VMs with less than 8 GB of RAM and installs Docker and uv.
It allows 80/443 in iptables and creates `.env` (`SITE_ADDRESS`, `CONFIG_ADMIN_TOKEN`)
and the secret files without printing them. It then runs `dvc pull` from the in-repo
remote, starts the stack with Caddy, trains and activates a model if none is active,
and enables `nvda-update.timer`. The first run takes about 10–15 minutes. It is safe to
re-run. At the end it prints the public link.

For the replay week, on the VM:
```bash
nano .env
#   DATA_MODE=replay
#   MARKET_API_TOKEN=<from the instructor>
#   SESSION_ID=<from the instructor>
#   MARKET_API_URL=<base URL without /v1, or leave empty and use the URL window>
nano secrets/slack_webhook_url.txt     # paste the real Slack webhook
docker compose -f compose.yaml -f deploy/vm/compose.vm.yaml up -d
```
The admin token for the URL window (Gate 9) is `CONFIG_ADMIN_TOKEN` in `.env`. Read it on
the VM with `grep CONFIG_ADMIN_TOKEN .env`; never paste it in chat or commits.

## D. Operating it
| Task | Command (on the VM, in the repo) |
|---|---|
| Status | `docker compose -f compose.yaml -f deploy/vm/compose.vm.yaml ps` |
| Logs | `docker compose -f compose.yaml -f deploy/vm/compose.vm.yaml logs --tail 100 -f api agent caddy` |
| Last auto-deploys | `journalctl -u nvda-update.service -n 50` |
| Deploy now | `deploy/vm/update.sh --force` |
| Pause auto-deploy (replay freeze) | `sudo systemctl disable --now nvda-update.timer` |
| Resume auto-deploy | `sudo systemctl enable --now nvda-update.timer` |
| Grafana / MLflow / Prometheus from your laptop | `ssh -i <key> -L 3000:127.0.0.1:3000 -L 5000:127.0.0.1:5000 -L 9090:127.0.0.1:9090 <user>@<public-ip>`, then open `http://localhost:3000` |

Public paths: `/health`, `/ready`, `/prediction/latest`, `/agent/status` and the URL
window at `/` once Gate 9 is merged. `/metrics` returns 404 publicly; Prometheus scrapes
it on the internal network. Ports 5000, 8000, 9090, 9093 and 3000 stay on 127.0.0.1:
never open them in the cloud firewall.

## E. What can go wrong
- **No certificate**: 80 and 443 must be open in the cloud firewall (Azure NSG or OCI
  security list), and `SITE_ADDRESS` must point at the VM. Check with
  `docker compose ... logs caddy`.
- **Azure auto-shutdown** left on stops the VM every night. Check VM → Auto-shutdown.
- **Credit runs out** (Azure): the subscription is disabled and the VM stops. Check the
  remaining credit before the replay week.
- **A bad commit on `main`** is deployed automatically. Pause the timer once the release
  is frozen (Gate 12).
- **Public IP changes** only if the VM or IP resource is deleted and recreated. Then fix
  `SITE_ADDRESS` in `.env` and run `deploy/vm/update.sh --force`.
