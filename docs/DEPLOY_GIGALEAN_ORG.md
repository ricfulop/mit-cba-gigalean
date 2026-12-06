# Deploying `gigalean.org` (Porkbun DNS + GitHub Pages / MIT CBA Forgejo)

The `gigalean.org` web portal is designed to run **zero-backend** directly from static files (`docs/`, `api/`, `index/`, `skills/`, `paper/`, `llms.txt`), with an optional live HTTP MCP + FTS5 + Proof Submission API server (`api.gigalean.org`).

## 1. Porkbun DNS Configuration for `gigalean.org` (GitHub Pages)

In your **Porkbun Dashboard → Domain Management → `gigalean.org` → DNS Records**, remove any default parking `ALIAS`/`CNAME` records and add:

| Type | Host | Answer | TTL |
|---|---|---|---|
| `A` | *(blank / apex)* | `185.199.108.153` | `600` |
| `A` | *(blank / apex)* | `185.199.109.153` | `600` |
| `A` | *(blank / apex)* | `185.199.110.153` | `600` |
| `A` | *(blank / apex)* | `185.199.111.153` | `600` |
| `CNAME` | `www` | `ricfulop.github.io` | `600` |

> **Optional IPv6 (`AAAA`) records:** `2606:50c0:8000::153`, `2606:50c0:8001::153`, `2606:50c0:8002::153`, `2606:50c0:8003::153`.

Then in GitHub (`ricfulop/mit-cba-gigalean` → **Settings → Pages**):
1. Set **Source** to **GitHub Actions** (uses `.github/workflows/pages.yml`, which automatically stages `docs/CNAME` = `gigalean.org`).
2. Confirm **Custom domain** is `gigalean.org` and check **Enforce HTTPS** once DNS propagates (~2–5 minutes).

## 2. Optional Live MCP + FTS5 + Proof Submission API (`api.gigalean.org`)

To host the live Streamable HTTP MCP endpoint (`https://api.gigalean.org/mcp/v1`), sub-10 ms FTS5 search (`GET /api/v1/search`), and direct proof intake (`POST /api/v1/submissions`) on an MIT CBA server or VM:

1. Start the server (behind Caddy or Nginx for automatic TLS):
   ```bash
   python3 scripts/gigalean_mcp.py --transport http --host 127.0.0.1 --port 8420
   ```
2. Add a DNS record in Porkbun:
   | Type | Host | Answer | TTL |
   |---|---|---|---|
   | `A` | `api` | `<your-cba-server-ip>` | `600` |
3. Example Caddyfile:
   ```caddyfile
   api.gigalean.org {
     reverse_proxy 127.0.0.1:8420
   }
   ```

## 3. Pushing to MIT CBA Forgejo & GitHub

```bash
git push origin main   # https://forge.cba.mit.edu/ric.fulop/mit-cba-gigalean
git push github main   # https://github.com/ricfulop/mit-cba-gigalean (triggers gigalean.org Pages deploy)
```
