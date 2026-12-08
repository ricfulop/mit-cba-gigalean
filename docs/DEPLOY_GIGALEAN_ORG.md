# Launching `gigalean.org` (Cloudflare Pages + Fly.io + Porkbun)

This is the production launch guide for **Cloudflare Pages** (`gigalean.org`, $0/mo unlimited CDN bandwidth) + **Fly.io** (`api.gigalean.org`, multi-worker Uvicorn ASGI + memory-mapped SQLite FTS5 + Streamable HTTP MCP `/mcp/v1`).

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

## Step 3 — Deploy the High-Performance API to Fly.io (`api.gigalean.org`)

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
