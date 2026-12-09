# Deploying VoicePilot AI

Live demo setup: **backend on one Linux VM with Docker Compose, frontend on Vercel, HTTPS by Caddy.**

```
 Browser ──HTTPS──► Vercel (React app, static)
    │
    └──HTTPS──► VM :443 ── Caddy ──► /voicepilot-audio/*  → MinIO   (presigned audio, GET only)
                                 └─► everything else      → FastAPI
                                                              │
                      private Docker network: Postgres · Redis · MinIO · Celery worker · Celery beat
```

Only Caddy listens on the internet (ports 80/443). Everything else is reachable only inside Docker.

Commands below run on the **VM** unless marked *(your PC)*. Replace `yourname` with your DuckDNS name.

---

## 1. Accounts you need

| Service | What for | Cost |
|---|---|---|
| Oracle Cloud (or AWS) | The VM | Always Free tier (or EC2, paid) |
| DuckDNS | Free domain `yourname.duckdns.org` | Free |
| Vercel | Hosts the frontend | Free (Hobby) |
| GitHub | Code + CI/CD | Free |
| OpenRouter and/or Google AI Studio | LLM + embeddings | Pay-as-you-go / free tier |

---

## 2. Create the VM

### Oracle Cloud (recommended: Always Free ARM)
1. Compute → Instances → **Create instance**.
2. Image: **Ubuntu 24.04** (or 22.04). Shape: **Ampere A1 Flex**, **2 OCPU, 12 GB RAM**.
3. Upload your SSH public key *(your PC)*: `ssh-keygen -t ed25519` → paste `~/.ssh/id_ed25519.pub`.
4. Boot volume: 50 GB is plenty.
5. Create. If you get *"Out of host capacity"*, try another availability domain or retry later — free ARM capacity is popular.

Everything in this project builds natively on ARM (`arm64`); no changes are needed.

### AWS EC2 (fallback, x86)
Ubuntu 24.04, **t3.large (8 GB)** or bigger. The free-tier t2/t3.micro (1 GB) is too small for Whisper. If you use 4 GB, add swap (section 4).

---

## 3. Open the firewall (80 and 443)

**Oracle has two firewalls — both must allow the traffic:**

**a) Cloud firewall (Security List)** — Networking → Virtual Cloud Networks → your VCN → Security Lists → Default → *Add Ingress Rules*:

| Source CIDR | Protocol | Port |
|---|---|---|
| 0.0.0.0/0 | TCP | 80 |
| 0.0.0.0/0 | TCP | 443 |
| 0.0.0.0/0 | UDP | 443 (HTTP/3, optional) |

**b) The VM's own iptables** (Oracle's Ubuntu images block everything except SSH):

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

*(AWS: one Security Group with inbound 22 from your IP, 80 and 443 from anywhere.)*

Do **not** open 5432, 6379, 8000, 9000 or 9001 — those services are internal on purpose.

---

## 4. Install Docker

```bash
sudo apt-get update && sudo apt-get -y upgrade
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
exit   # log out and SSH back in so the group change applies
docker run --rm hello-world
```

Small VM (≤ 4 GB RAM) only — add 4 GB of swap:
```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

---

## 5. DNS with DuckDNS

1. Sign in at duckdns.org, create the subdomain **`yourname`**, and set its IP to the VM's **public IP**.
2. DuckDNS answers for every name under yours, so **`api.yourname.duckdns.org`** already points to the VM.
3. Check *(your PC)*: `nslookup api.yourname.duckdns.org` → must print the VM's IP.

*(Own domain instead: one DNS `A` record `api` → VM IP.)*

Caddy requests the HTTPS certificate on first start; DNS must already point to the VM and port 80 must be open, or it can't prove you own the name.

---

## 6. First deploy

```bash
git clone https://github.com/Ridhima028/voicepilot-ai.git ~/voicepilot
cd ~/voicepilot/voicepilot-ai
cp .env.prod.example .env.prod
nano .env.prod
```

Fill in at least:

| Variable | Value |
|---|---|
| `API_DOMAIN` | `api.yourname.duckdns.org` |
| `ACME_EMAIL` | your email (certificate notices) |
| `CORS_ORIGINS` | your Vercel URL (section 7) — `https://your-project.vercel.app` |
| `SECRET_KEY`, `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | each from `openssl rand -hex 32` |
| `QWEN_API_KEY` and/or `GEMINI_API_KEY` | your keys |
| `DEMO_PASSWORD` | anything — it's shown publicly on the login page; the demo account is read-only |

```bash
chmod 600 .env.prod                      # only you can read the secrets
bash deploy/deploy.sh                    # build, start, wait for health, migrate
docker compose --env-file .env.prod -f docker-compose.prod.yml exec backend python -m scripts.seed_demo
curl https://api.yourname.duckdns.org/health   # {"status":"ok","database":true}
```

The first build takes several minutes (on ARM, longer). The first transcription also downloads the Whisper model once; it's kept in a volume afterwards.

---

## 7. Frontend on Vercel

1. vercel.com → **Add New → Project** → import the GitHub repo.
2. **Root Directory:** `voicepilot-ai/frontend` (Vercel detects Vite).
3. **Environment Variables:** `VITE_API_URL` = `https://api.yourname.duckdns.org`
4. Deploy. Note the URL (e.g. `https://voicepilot.vercel.app`).
5. Put that exact URL in `CORS_ORIGINS` in `.env.prod` on the VM, then apply it:
   ```bash
   cd ~/voicepilot/voicepilot-ai
   docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --force-recreate backend worker beat
   ```

`VITE_API_URL` is read at **build** time — after changing it in Vercel, redeploy the frontend.
Vercel *preview* deployments have other URLs; add them to `CORS_ORIGINS` (comma-separated) if you want previews to work.

---

## 8. Automatic deploys (GitHub Actions)

The workflow `.github/workflows/ci.yml` tests every push, and on `main` deploys after the tests pass.

1. *(your PC)* Create a key used only for deploys:
   ```bash
   ssh-keygen -t ed25519 -f voicepilot_deploy -N "" -C "github-actions-deploy"
   ```
2. On the VM, allow it: append `voicepilot_deploy.pub` to `~/.ssh/authorized_keys`.
3. *(your PC)* Get the VM's host key: `ssh-keyscan -t ed25519 <VM-IP>` — compare its fingerprint with what you saw when you first SSHed in.
4. GitHub repo → Settings → Secrets and variables → Actions:

   | Kind | Name | Value |
   |---|---|---|
   | Secret | `VM_HOST` | the VM's public IP |
   | Secret | `VM_USER` | `ubuntu` (Oracle/AWS Ubuntu default) |
   | Secret | `VM_SSH_KEY` | full contents of `voicepilot_deploy` (the private key) |
   | Secret | `VM_KNOWN_HOSTS` | the line printed by `ssh-keyscan` |
   | Variable | `API_DOMAIN` | `api.yourname.duckdns.org` |
   | Variable | `DEPLOY_ENABLED` | `true` |

5. Push to `main` → Actions tab: *Backend tests* + *Frontend build* → *Deploy to VM* → *Smoke test*.

Until `DEPLOY_ENABLED` is `true`, pushes only run the checks — safe to push before the VM exists.
Then delete `voicepilot_deploy` from your PC (GitHub has it).

---

## 9. Everyday operations

All from `~/voicepilot/voicepilot-ai`; create a shortcut first:
```bash
alias dc='docker compose --env-file .env.prod -f docker-compose.prod.yml'
```

| Task | Command |
|---|---|
| Status / health | `dc ps` |
| Follow logs | `dc logs -f --tail 100 backend worker` |
| Caddy / certificate logs | `dc logs --tail 100 caddy` |
| Restart one service | `dc restart worker` |
| Apply `.env.prod` changes | `dc up -d --force-recreate backend worker beat` |
| Redeploy by hand | `bash deploy/deploy.sh` |
| Disk usage | `df -h && docker system df` |

Logs are rotated automatically (3 × 10 MB per container).

---

## 10. Backups (Postgres)

The database holds users, transcripts and study material. Back it up daily:

```bash
mkdir -p ~/backups
cat > ~/backup-db.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
cd ~/voicepilot/voicepilot-ai
set -a; . ./.env.prod; set +a
docker compose --env-file .env.prod -f docker-compose.prod.yml exec -T db \
  pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > ~/backups/db-$(date +%F).sql.gz
find ~/backups -name 'db-*.sql.gz' -mtime +7 -delete   # keep 7 days
EOF
chmod +x ~/backup-db.sh
(crontab -l 2>/dev/null; echo "30 3 * * * $HOME/backup-db.sh") | crontab -
```

A backup on the same VM doesn't survive losing the VM — copy it off regularly *(your PC)*:
`scp ubuntu@<VM-IP>:backups/db-*.sql.gz .`

**Restore:**
```bash
gunzip -c ~/backups/db-YYYY-MM-DD.sql.gz | dc exec -T db psql -U voicepilot -d voicepilot
```

Audio files live in the `minio-data` volume. For a demo they're replaceable (the sample is re-created by the seed script); back them up too if real users rely on them.

---

## 11. Rollback

A deploy that breaks something:

```bash
cd ~/voicepilot && git log --oneline -10            # pick the last good commit
DEPLOY_REF=<good-sha> bash voicepilot-ai/deploy/deploy.sh
```

Then fix forward: `git revert <bad-sha>` on your PC and push — the next deploy returns the VM to `main`.

Schema changes are additive only (columns are added, never dropped), so older code keeps working with a newer database.

---

## 12. Cost & uptime checklist

- [ ] **Free-tier limits:** check your provider's current Always Free terms; Oracle has reclaimed *idle* free instances before — an uptime monitor plus real traffic helps.
- [ ] **Budget alert** set in the cloud console (alert at $1).
- [ ] **OpenRouter:** set a credit limit on the API key; uploads auto-generate a study pack (~$0.004 each with `qwen3.7-flash`). `RATE_LIMIT_*` caps per-user usage; `AUTO_STUDY_PACK=false` turns auto-generation off.
- [ ] **Uptime monitor:** a free monitor (e.g. UptimeRobot) on `https://api.yourname.duckdns.org/health` every 5 min.
- [ ] **HTTPS:** Caddy renews certificates automatically; keep the `caddy-data` volume (deleting it re-requests certificates and can hit Let's Encrypt rate limits).
- [ ] **Backups:** cron job running, and a copy off the VM at least weekly.
- [ ] **Disk:** `df -h` below 80%; `docker system prune` removes old build cache.
- [ ] **Updates:** `sudo apt-get update && sudo apt-get -y upgrade` monthly; reboot when the kernel updates (`restart: unless-stopped` brings everything back).
- [ ] **YouTube import** stays off (`YOUTUBE_IMPORT_ENABLED=false`): YouTube blocks most server IPs.

---

## 13. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Caddy logs `challenge failed` / no certificate | DNS doesn't point to the VM yet, or port 80 is closed (check **both** Oracle firewalls) |
| Browser console: *blocked by CORS policy* | `CORS_ORIGINS` doesn't exactly match the Vercel URL (scheme, no trailing slash) — fix and recreate backend |
| `502` from Caddy | backend not healthy: `dc ps`, `dc logs backend` |
| Audio player missing | `S3_BUCKET` / `API_DOMAIN` mismatch; presigned URL must start with `https://API_DOMAIN/<bucket>/` |
| Lecture stuck in "Queued" | worker down: `dc logs worker`; the sweeper re-queues stuck jobs automatically once a worker is back |
| `429 Too many ...` | rate limit working as designed; tune `RATE_LIMIT_*` in `.env.prod` |
| "The AI service is busy / out of credit" | provider rate-limited or no credit — check OpenRouter dashboard |
