#!/usr/bin/env bash
# Deterministic static bundle builder for Cloudflare Pages (gigalean.org) and GitHub Pages.
# Cloudflare Pages settings:
#   Build command:          bash scripts/build_pages_site.sh
#   Build output directory: _site

set -euo pipefail

OUT_DIR="${1:-_site}"
rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/paper" "$OUT_DIR/assets/figs" "$OUT_DIR/skills"

cp -r docs/. "$OUT_DIR/"
cp llms.txt AGENTS.md "$OUT_DIR/"
cp -r api index "$OUT_DIR/"

# Automatically sync fallback KPIs from api/summary.json and append content-hash cache-busters (?v=<sha10>)
python3 - "$OUT_DIR" <<'PY'
import hashlib, json, pathlib, re, sys
out = pathlib.Path(sys.argv[1])
idx = out / "index.html"
summary_path = out / "api" / "summary.json"
if idx.is_file():
    html = idx.read_text(encoding="utf-8")
    if summary_path.is_file():
        try:
            s = json.loads(summary_path.read_text(encoding="utf-8"))
            lean4 = f"{int(s.get('lean4_total_files', 0)):,}"
            repos = f"{int(s.get('total_repositories', 0)):,}"
            papers = f"{int(s.get('total_formalized_papers', 0)):,}"
            if int(s.get("lean4_total_files", 0)) > 0:
                html = re.sub(r'id="kpi-lean4">[^<]+<', f'id="kpi-lean4">{lean4}<', html)
                html = re.sub(r'\+[0-9,]+ verified Lean 4 proofs', f'+{lean4} verified Lean 4 proofs', html)
            if int(s.get("total_repositories", 0)) > 0:
                html = re.sub(r'declarations across [0-9,]+ repositories', f'declarations across {repos} repositories', html)
            if int(s.get("total_formalized_papers", 0)) > 0:
                html = re.sub(r'id="kpi-papers">[^<]+<', f'id="kpi-papers">{papers}<', html)
        except Exception:
            pass
    for rel in ("assets/styles.css", "assets/app.js"):
        f = out / rel
        if f.is_file():
            h = hashlib.sha256(f.read_bytes()).hexdigest()[:10]
            html = html.replace(f'"{rel}"', f'"{rel}?v={h}"')
    idx.write_text(html, encoding="utf-8")
PY

if [ -d skills ]; then
  cp -r skills/. "$OUT_DIR/skills/"
fi

if [ -f paper/gigalean_paper.pdf ]; then
  cp paper/gigalean_paper.pdf "$OUT_DIR/paper/gigalean_paper.pdf"
fi

if ls paper/figs/*.svg >/dev/null 2>&1; then
  cp paper/figs/*.svg "$OUT_DIR/assets/figs/"
fi

touch "$OUT_DIR/.nojekyll"

# Cloudflare Pages _headers for global edge caching + CORS for AI agents
cat > "$OUT_DIR/_headers" <<'EOF'
/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin

/api/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=60, s-maxage=300, stale-while-revalidate=600

/index/*
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=300, s-maxage=3600, stale-while-revalidate=86400

/llms.txt
  Access-Control-Allow-Origin: *
  Content-Type: text/plain; charset=utf-8
  Cache-Control: public, max-age=60, s-maxage=300

/install.sh
  Access-Control-Allow-Origin: *
  Content-Type: text/plain; charset=utf-8
  Cache-Control: public, max-age=60, s-maxage=300

/skills/*
  Access-Control-Allow-Origin: *
  Content-Type: text/markdown; charset=utf-8
  Cache-Control: public, max-age=300, s-maxage=3600

/.well-known/*
  Access-Control-Allow-Origin: *
  Content-Type: application/json; charset=utf-8
  Cache-Control: public, max-age=300, s-maxage=3600

/assets/*
  Cache-Control: public, max-age=3600, s-maxage=86400

/paper/*
  Cache-Control: public, max-age=3600, s-maxage=86400
EOF

echo "Built GigaLean static portal into $OUT_DIR/"
