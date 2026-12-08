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
