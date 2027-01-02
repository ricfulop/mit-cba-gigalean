# Launching & Operating `gigalean.org` (Cloudflare Pages + GCP NVMe Primary API + Fly.io Fallback)

This is the production operations guide for **Cloudflare Pages** (`gigalean.org`, $0/mo unlimited CDN bandwidth) + **GCP NVMe Primary Host (`gigalean-api-host`)** for `api.gigalean.org` (multi-worker Uvicorn ASGI, 16 GB mmap SQLite declaration/FTS5/T0/T3 indexes, Streamable HTTP MCP `/mcp/v1`, and sandboxed `turbo-lean` + `bwrap` T0 verification) + optional **Fly.io** secondary fallback.

---

## Step 1 — Push Repository to GitHub & MIT CBA Forgejo

```bash
cd /Users/ricfulop/OpenResearch/mit-cba-gigalean
git add -A
git commit -m "feat(web,api): launch gigalean.org portal, high-perf ASGI API, Cloudflare Pages & Fly.io config"
git push github main   # triggers Cloudflare Pages & Fly.io auto-deploys
git push origin main   # MIT CBA Forgejo mirror
```

---

## Step 2 — Connect `gigalean.org` to Cloudflare Pages ($0/mo, Unlimited Bandwidth)

1. Log in to **Cloudflare Dashboard → Workers & Pages → Create → Pages → Connect to Git**.
2. Select **`ricfulop/mit-cba-gigalean`** (`main` branch).
3. Configure build settings:
   - **Framework preset:** `None`
   - **Build command:** `bash scripts/build_pages_site.sh`
   - **Build output directory:** `_site`
4. Click **Save and Deploy** (creates `<project>.pages.dev`, including `_headers` for edge caching & agent CORS).
5. In the Pages project → **Custom domains → Set up a custom domain**, add:
   - `gigalean.org`
   - `www.gigalean.org`

> **Tip:** Moving `gigalean.org` nameservers in Porkbun to Cloudflare's free DNS plan gives you instant CNAME flattening at the apex (`gigalean.org`), automatic TLS, DDoS protection, and edge caching for `api.gigalean.org` too.

---

## Step 3 — Primary Production API Host on GCP NVMe (`gigalean-api-host` · `api.gigalean.org`)

The primary production `api.gigalean.org` deployment runs on a dedicated 64+ GB RAM / NVMe Linux host (`gigalean-api-host`, repo checkout at `/opt/gigalean`, persistent NVMe data volume mounted at `/mnt/gigalean-data`):

1. **Initial host prep (kernel VM sysctl + data directories):**
   ```bash
   sudo bash /opt/gigalean/deploy/nvme-host/setup_nvme_host.sh /mnt/gigalean-data
   ```
2. **Deploy or update the `gigalean-api` container + Caddy TLS reverse proxy:**
   ```bash
   cd /opt/gigalean
   git fetch origin && git checkout main && git reset --hard origin/main
   cd /opt/gigalean/deploy/nvme-host
   docker compose up -d --build gigalean-api
   ```
   - `docker-compose.yml` mounts `/mnt/gigalean-data:/data` with `GIGALEAN_SQLITE_MMAP_BYTES=17179869184` (16 GB mmap) and serves `gigalean_decls.db`, `gigalean_t3_audit.db`, `gigalean_t0_receipts.db`, `vbm_store.db`, `gigalean_profiles.db`, and `analytics.db` behind Caddy (`Caddyfile`).
3. **Host-level systemd services & timers (`deploy/nvme-host/`):**
   - `gigalean-t0-verifier.service` — `bwrap`-sandboxed `turbo-lean` T0 verification daemon for queued proof submissions on `leanprover/lean4:v4.37.1`
   - `gigalean-t0-corpus-worker.{service,timer}` — periodic corpus T0 kernel verification worker
   - `gigalean-analytics-rollup.{service,timer}` — analytics rollup timer
   - `sync_catalog_gcp.sh` — periodic catalog & snapshot sync timer keeping `/mnt/gigalean-data` in lockstep with `main`
4. **Point Cloudflare DNS `A` record for `api.gigalean.org`** to `gigalean-api-host`'s public IP (proxied through Cloudflare for edge caching and TLS).

---

## Step 3B — Optional Secondary / Fallback API on Fly.io

If deploying a lightweight secondary or staging API instance on Fly.io:

1. Install & authenticate `flyctl`:
   ```bash
   brew install flyctl
   fly auth login
   ```
2. Launch & deploy from the repo root (uses `fly.toml` + `Dockerfile` — Boston `bos` region, 4 GB RAM, 4 Uvicorn workers, pre-built SQLite FTS5 DB):
   ```bash
   cd /Users/ricfulop/OpenResearch/mit-cba-gigalean
   fly apps create gigalean-api
   fly deploy --remote-only
   ```
3. Attach the custom API domain & TLS certificate:
   ```bash
   fly certs add api.gigalean.org
   fly ips list
   ```
4. Enable **automatic Fly.io redeploys** after every 6-hourly index sync:
   ```bash
   fly tokens create deploy -x 999999h
   ```
   Copy that token into **GitHub → `ricfulop/mit-cba-gigalean` → Settings → Secrets and variables → Actions** as `FLY_API_TOKEN`. Now `.github/workflows/deploy-fly.yml` automatically rebuilds and rolls out `api.gigalean.org` right after every `Sync GigaLean Index` run!

---

## Step 4 — DNS Setup (Porkbun or Cloudflare DNS)

### Recommended: Delegate `gigalean.org` DNS from Porkbun to Cloudflare Free DNS
1. Add `gigalean.org` to Cloudflare (Free plan).
2. In **Porkbun → `gigalean.org` → Authoritative Nameservers**, paste Cloudflare's two nameservers.
3. In **Cloudflare DNS**, verify:
   | Type | Name | Target | Proxy |
   |---|---|---|---|
   | `CNAME` | `@` (`gigalean.org`) | `<project>.pages.dev` | Proxied (orange cloud) |
   | `CNAME` | `www` | `<project>.pages.dev` | Proxied (orange cloud) |
   | `CNAME` | `api` | `gigalean-api.fly.dev` | Proxied (orange cloud, caches `Cache-Control` responses at edge!) |

*(If you prefer to keep DNS inside Porkbun directly: use Porkbun `ALIAS` `@` → `<project>.pages.dev`, `CNAME` `www` → `<project>.pages.dev`, and `CNAME` `api` → `gigalean-api.fly.dev`.)*

---

## Step 5 — Verify Live Endpoints

```bash
curl -s https://api.gigalean.org/api/v1/health
curl -s "https://api.gigalean.org/api/v1/search?q=Riemann&limit=5"
curl -s -X POST https://api.gigalean.org/mcp/v1 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

Once `https://api.gigalean.org/api/v1/health` responds `200 OK`, `https://gigalean.org` automatically detects it and switches from zero-backend static CDN mode to **`Live FTS5 + MCP API`** mode!
