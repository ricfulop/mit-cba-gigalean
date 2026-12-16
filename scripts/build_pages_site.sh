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

# Automatically sync all fallback KPIs/badges from api/*.json and append content-hash cache-busters (?v=<sha10>)
python3 - "$OUT_DIR" <<'PY'
import hashlib, json, pathlib, re, sys
out = pathlib.Path(sys.argv[1])
idx = out / "index.html"

def load_json(p):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception:
        return {}

def fmt_compact(n):
    v = float(n or 0)
    if v >= 1e9:
        return f"{v / 1e9:.2f}".rstrip("0").rstrip(".") + "B"
    if v >= 1e6:
        s = f"{v / 1e6:.1f}" if v >= 1e8 else f"{v / 1e6:.2f}"
        return s.rstrip("0").rstrip(".") + "M"
    if v >= 1e4:
        return f"{v / 1e3:.1f}".rstrip("0").rstrip(".") + "k"
    return f"{int(v):,}"

def set_id(html, elem_id, val):
    return re.sub(rf'id="{re.escape(elem_id)}">[^<]+<', f'id="{elem_id}">{val}<', html)

if idx.is_file():
    html = idx.read_text(encoding="utf-8")
    s = load_json(out / "api" / "summary.json")
    g = load_json(out / "api" / "growth_timeline.json")
    p = load_json(out / "api" / "profiles.json")
    lb = load_json(out / "api" / "leaderboard.json")
    ts = load_json(out / "api" / "typesearch_stats.json")

    lean4_n = int(s.get("lean4_total_files") or g.get("total_lean4_files") or 0)
    repos_n = int(s.get("total_repositories") or g.get("total_lean4_repos") or 0)
    papers_n = int(s.get("total_formalized_papers") or 0)
    decls_n = int(ts.get("decl_count") or 0)
    res_n = int(p.get("profile_count") or len(p.get("profiles") or []) or 0)
    targets_n = int((lb.get("summary") or {}).get("total_entries") or 0)
    sm = g.get("summary_metrics") or {}
    ytd_x = sm.get("growth_2026_ytd_x")
    dbl_d = sm.get("q4_2026_doubling_time_days")

    if lean4_n > 0:
        html = set_id(html, "kpi-lean4", f"{lean4_n:,}")
        html = set_id(html, "badge-files", fmt_compact(lean4_n))
        html = set_id(html, "stats-kpi-files", fmt_compact(lean4_n))
        html = re.sub(r'\+[0-9,]+ verified Lean 4 proofs', f'+{lean4_n:,} verified Lean 4 proofs', html)
    if decls_n > 0:
        html = set_id(html, "kpi-decls", f"{decls_n:,}")
        html = set_id(html, "badge-decls", fmt_compact(decls_n))
        html = set_id(html, "stats-kpi-decls", fmt_compact(decls_n))
        html = re.sub(r'\+[0-9,]+ Lean 4 declarations', f'+{decls_n:,} Lean 4 declarations', html)
    if repos_n > 0:
        html = set_id(html, "badge-repos", f"{repos_n:,}")
        html = set_id(html, "stats-kpi-repos", f"{repos_n:,}")
        html = re.sub(r'declarations across [0-9,]+ repositories', f'declarations across {repos_n:,} repositories', html)
    if papers_n > 0:
        html = set_id(html, "kpi-papers", f"{papers_n:,}")
        html = set_id(html, "badge-papers", fmt_compact(papers_n))
        html = set_id(html, "stats-kpi-papers", f"{papers_n:,}")
    if res_n > 0:
        html = set_id(html, "badge-researchers", f"{res_n:,}")
        html = set_id(html, "stats-kpi-researchers", f"{res_n:,}")
    if targets_n > 0:
        html = set_id(html, "badge-leaderboard", f"{targets_n:,}")
        html = set_id(html, "stats-kpi-targets", f"{targets_n:,}")
    if ytd_x:
        html = set_id(html, "badge-growth", f"{ytd_x}×")
        html = set_id(html, "stats-kpi-ytd", f"{ytd_x}×")
    if dbl_d:
        html = set_id(html, "stats-kpi-double", f"{dbl_d} d")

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
