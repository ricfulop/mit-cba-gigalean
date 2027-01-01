#!/usr/bin/env sh
# MIT CBA GigaLean One-Command Installer (https://gigalean.org/install.sh)
# Usage:
#   curl -fsSL https://gigalean.org/install.sh | sh
#   curl -fsSL https://gigalean.org/install.sh | sh -s -- --local
#
# Sets up:
#   1. Standalone zero-dependency `gigalean` CLI (~/.local/bin/gigalean)
#   2. Portable GigaLean Agent Skill (SKILL.md) for OpenResearch, Claude, Codex, Cursor
#   3. Hosted Streamable HTTP MCP server (https://api.gigalean.org/mcp/v1) for detected agents (Claude, Cursor, Codex, Gemini, OpenResearch, Zed)
#   4. Optional local clone (--local) for offline SQLite FTS5 & private Layer-3 VBM persistence

set -eu

SITE_URL="${GIGALEAN_SITE_URL:-https://gigalean.org}"
API_URL="${GIGALEAN_API_URL:-https://api.gigalean.org}"
MCP_URL="${GIGALEAN_MCP_URL:-${API_URL}/mcp/v1}"
REPO_GIT_URL="${GIGALEAN_REPO_URL:-https://github.com/ricfulop/mit-cba-gigalean.git}"
BIN_DIR="${GIGALEAN_BIN_DIR:-$HOME/.local/bin}"
GIGALEAN_HOME="${GIGALEAN_HOME:-$HOME/.gigalean}"

INSTALL_LOCAL=0
INSTALL_MCP=1
INSTALL_SKILL=1
INSTALL_PROJECT_SKILL=0
RUN_DOCTOR=1

usage() {
  cat <<EOF
MIT CBA GigaLean Installer (https://gigalean.org)

Usage:
  curl -fsSL https://gigalean.org/install.sh | sh
  curl -fsSL https://gigalean.org/install.sh | sh -s -- [options]

Options:
  --local          Also clone mit-cba-gigalean into \$GIGALEAN_HOME/repo for local FTS5 & Layer-3 VBM
  --project        Also install SKILL.md into ./.agents/skills/gigalean/SKILL.md
  --bin-dir DIR    Install CLI binary into DIR (default: ~/.local/bin)
  --api-url URL    Override hosted API base URL (default: https://api.gigalean.org)
  --no-mcp         Skip auto-configuring MCP clients
  --no-skill       Skip downloading SKILL.md
  --no-doctor      Skip live connectivity check after install
  -h, --help       Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --local) INSTALL_LOCAL=1 ;;
    --project) INSTALL_PROJECT_SKILL=1 ;;
    --no-mcp) INSTALL_MCP=0 ;;
    --no-skill) INSTALL_SKILL=0 ;;
    --no-doctor) RUN_DOCTOR=0 ;;
    --bin-dir)
      shift
      [ "$#" -gt 0 ] || { echo "Error: --bin-dir requires a path" >&2; exit 1; }
      BIN_DIR="$1"
      ;;
    --api-url)
      shift
      [ "$#" -gt 0 ] || { echo "Error: --api-url requires a URL" >&2; exit 1; }
      API_URL="${1%/}"
      MCP_URL="${API_URL}/mcp/v1"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (use --help)" >&2
      exit 1
      ;;
  esac
  shift
done

info() { printf "[gigalean] %s\n" "$*"; }
warn() { printf "[gigalean] warning: %s\n" "$*" >&2; }

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required to run the gigalean CLI." >&2
  exit 1
fi

if ! command -v curl >/dev/null 2>&1; then
  echo "Error: curl is required for installation." >&2
  exit 1
fi

mkdir -p "$BIN_DIR" "$GIGALEAN_HOME"

# 1. Install standalone zero-dependency `gigalean` CLI
CLI_PATH="$BIN_DIR/gigalean"
info "Installing gigalean CLI to $CLI_PATH"

cat > "$CLI_PATH" <<'PYEOF'
#!/usr/bin/env python3
"""Standalone MIT CBA GigaLean CLI (https://gigalean.org).

Zero third-party dependencies. Talks to https://api.gigalean.org (or GIGALEAN_API_URL)
with automatic fallback to static CDN snapshots at https://gigalean.org.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import shutil
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_API_URL = os.environ.get("GIGALEAN_API_URL", "https://api.gigalean.org").rstrip("/")
DEFAULT_SITE_URL = os.environ.get("GIGALEAN_SITE_URL", "https://gigalean.org").rstrip("/")
USER_AGENT = "gigalean-cli/1.3 (+https://gigalean.org)"


def _read_lake_manifest_inline(path: Path | None) -> str | None:
    if path is None:
        return None
    if not path.is_file():
        raise SystemExit(f"lake-manifest file not found: {path}")
    raw = path.read_text(encoding="utf-8")
    if len(raw.encode("utf-8")) > 256 * 1024:
        raise SystemExit("lake-manifest.json exceeds 256 KiB inline limit.")
    return raw


def _parse_tri_bool(raw: str | None) -> bool | None:
    if raw is None or raw == "auto":
        return None
    return str(raw).lower() in ("1", "true", "yes")


def _auth_headers(key: str | None = None, token: str | None = None) -> dict[str, str]:
    eff_key = key or os.environ.get("GIGALEAN_KEY") or os.environ.get("GIGALEAN_API_KEY") or ""
    eff_tok = token or os.environ.get("GIGALEAN_TOKEN") or ""
    out: dict[str, str] = {}
    if eff_key:
        out["X-GigaLean-Key"] = eff_key
    if eff_tok:
        out["Authorization"] = f"Bearer {eff_tok}"
    return out


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float = 25.0,
) -> Any:
    data = None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if extra_headers:
        headers.update({k: v for k, v in extra_headers.items() if v})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _detect_lean_version() -> str | None:
    """Auto-detect Lean version from nearest lean-toolchain file when present."""
    cwd = Path.cwd()
    for parent in (cwd, *cwd.parents[:4]):
        tc = parent / "lean-toolchain"
        if tc.is_file():
            try:
                raw = tc.read_text(encoding="utf-8").strip()
                if ":v" in raw:
                    return raw.split(":v", 1)[1].strip()
                if ":" in raw:
                    return raw.split(":", 1)[1].lstrip("v").strip()
                if raw:
                    return raw.lstrip("v")
            except OSError:
                pass
            break
    return None


def _api_get(api_base: str, path: str, params: dict[str, Any] | None = None, fallback_static: str | None = None) -> Any:
    qs = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None and v != ""})
    url = f"{api_base}{path}" + (f"?{qs}" if qs else "")
    try:
        return _http_json(url)
    except Exception as exc:
        if fallback_static:
            return _http_json(f"{DEFAULT_SITE_URL}{fallback_static}")
        raise SystemExit(f"Request failed ({url}): {exc}") from exc


def _emit(obj: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                print(f"{k}: {json.dumps(v, ensure_ascii=False)[:180]}")
            else:
                print(f"{k}: {v}")
    elif isinstance(obj, list):
        for i, item in enumerate(obj, 1):
            print(f"[{i}] {json.dumps(item, ensure_ascii=False)}")
    else:
        print(obj)


def _print_leaderboard(res: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    s = res.get("summary") or {}
    entries = res.get("entries") or []
    print(
        f"GigaLean Missing Lemma / Megatheorem Leaderboard "
        f"({len(entries)} shown of {res.get('total_matched', len(entries))} matched | "
        f"@[megatheorem]={s.get('megatheorem_count', 0)}, sorry={s.get('sorry_count', 0)}, axiom={s.get('axiom_count', 0)})"
    )
    print("-" * 100)
    for e in entries:
        fanout = []
        if e.get("downstream_corollaries"):
            fanout.append(f"{e['downstream_corollaries']} corollaries")
        if e.get("downstream_files"):
            fanout.append(f"{e['downstream_files']} files")
        if not fanout and e.get("downstream_refs"):
            fanout.append(f"{e['downstream_refs']} refs")
        fan_str = f" | unlocks {', '.join(fanout)}" if fanout else ""
        print(f"#{e.get('rank', '?'):<3} [{e.get('kind', ''):11s}] score={e.get('impact_score', 0):<4} {e.get('name')}")
        print(f"     {e.get('repo')} @ {str(e.get('head_sha', ''))[:8]} ({e.get('path')}:L{e.get('line', 1)}){fan_str}")
        sig = (e.get("type_sig") or "").strip()
        if sig:
            print(f"     {sig[:140]}")


def _cmd_doctor(api_base: str, as_json: bool) -> None:
    report: dict[str, Any] = {
        "api_base": api_base,
        "mcp_url": f"{api_base}/mcp/v1",
        "api_health": None,
        "mcp_tools_count": None,
        "skill_installed": (Path.home() / ".agents" / "skills" / "gigalean" / "SKILL.md").is_file(),
        "local_repo": (Path.home() / ".gigalean" / "repo").is_dir(),
        "lean_tools": {
            "elan": bool(shutil.which("elan")),
            "lake": bool(shutil.which("lake")),
            "lean": bool(shutil.which("lean")),
        },
        "mcp_configs_found": [],
    }
    health_url = f"{api_base}/api/v1/health"
    if os.environ.get("GIGALEAN_INSTALL_SOURCE") == "install.sh":
        health_url += "?source=install&v=1.1"
    try:
        report["api_health"] = _http_json(health_url, timeout=10.0)
    except Exception as exc:
        report["api_health"] = {"status": "unreachable", "error": str(exc)}

    try:
        mcp_resp = _http_json(
            f"{api_base}/mcp/v1",
            method="POST",
            body={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            timeout=10.0,
        )
        tools = ((mcp_resp.get("result") or {}).get("tools")) or []
        report["mcp_tools_count"] = len(tools)
    except Exception as exc:
        report["mcp_error"] = str(exc)

    for label, p in [
        ("cursor", Path.home() / ".cursor" / "mcp.json"),
        ("codex", Path.home() / ".codex" / "config.toml"),
        ("gemini", Path.home() / ".gemini" / "settings.json"),
        ("openresearch", Path.home() / ".config" / "openresearch" / "mcp.json"),
        ("zed", Path.home() / ".config" / "zed" / "settings.json"),
        ("gigalean-ref", Path.home() / ".gigalean" / "mcp.json"),
    ]:
        if p.is_file():
            try:
                if "gigalean" in p.read_text(encoding="utf-8", errors="ignore"):
                    report["mcp_configs_found"].append(f"{label}:{p}")
            except OSError:
                pass

    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    ok_api = isinstance(report["api_health"], dict) and report["api_health"].get("status") == "ok"
    print(f"API Health     : {'OK' if ok_api else 'UNREACHABLE'} ({api_base}/api/v1/health)")
    print(f"MCP Endpoint   : {report['mcp_url']} ({report['mcp_tools_count'] or 0} tools)")
    print(f"Agent SKILL.md : {'installed' if report['skill_installed'] else 'missing'} (~/.agents/skills/gigalean/SKILL.md)")
    print(f"MCP Configs    : {', '.join(report['mcp_configs_found']) or 'none detected'}")
    print(f"Local Repo     : {'present (~/.gigalean/repo)' if report['local_repo'] else 'hosted-only (run install.sh --local to clone)'}")
    lean_state = ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in report["lean_tools"].items())
    print(f"Lean 4 Tools   : {lean_state}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="gigalean", description="MIT CBA GigaLean CLI (https://gigalean.org)")
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help=f"API base URL (default: {DEFAULT_API_URL})")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_json(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="Emit raw JSON output.")

    add_json(sub.add_parser("stats", help="Show live GigaLean corpus totals (always growing)."))

    p_search = sub.add_parser("search", help="Search indexed formal proof modules via SQLite FTS5 (sorry-free by default).")
    p_search.add_argument("query")
    p_search.add_argument("--domain", default=None)
    p_search.add_argument("--repo", default=None)
    p_search.add_argument("--tier", default=None)
    p_search.add_argument("--trust-level", choices=["verified_core", "curated", "community"], default=None)
    p_search.add_argument("--verified-only", action="store_true")
    p_search.add_argument("--exclude-flagged", action="store_true")
    p_search.add_argument("--sorry-free", action="store_true", help="Exclude modules containing sorry/admit/sorryAx (default ON).")
    p_search.add_argument("--include-sorry", action="store_true", help="Include incomplete proofs containing sorry/admit/sorryAx.")
    p_search.add_argument("--t0-only", action="store_true", help="Return only T0 kernel-verified modules with cryptographic cone receipts.")
    p_search.add_argument("--lean-version", default=None, help="Filter to repos matching Lean version (e.g. 4.37.1; 'auto' reads lean-toolchain).")
    p_search.add_argument("--commit-sha", default=None, help="Filter to commit SHA prefix.")
    p_search.add_argument("--limit", type=int, default=20)
    add_json(p_search)

    p_ts = sub.add_parser("typesearch", aliases=["loogle"], help="Search Lean 4 type signatures & conclusions (Mathlib-first, public, and sorry-free by default).")
    p_ts.add_argument("query")
    p_ts.add_argument("--repo", default=None)
    p_ts.add_argument("--domain", default=None)
    p_ts.add_argument("--kind", default=None)
    p_ts.add_argument("--no-upstream", action="store_true")
    p_ts.add_argument("--no-compiled", action="store_true", help="Disable compiled .olean elaborated-type index.")
    p_ts.add_argument("--no-deduplicate", action="store_true", help="Return duplicate cross-repo/mirror declaration copies uncollapsed.")
    p_ts.add_argument("--include-private", action="store_true", help="Include private/internal declarations (hidden by default).")
    p_ts.add_argument("--prefer-mathlib", action="store_true", default=None, help="Rank directly importable Mathlib/Lean core lemmas first (default when --repo is omitted).")
    p_ts.add_argument("--no-prefer-mathlib", action="store_true", help="Disable Mathlib/Lean core prioritization.")
    p_ts.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto", help="Boost leanprover/cslib into directly_callable foundation core (default: auto).")
    p_ts.add_argument("--lake-manifest", type=Path, default=None, help="Local lake-manifest.json sent inline via POST /api/v1/typesearch to auto-detect cslib.")
    p_ts.add_argument("--sorry-free", action="store_true", help="Exclude declarations containing sorry/admit/sorryAx (default ON).")
    p_ts.add_argument("--include-sorry", action="store_true", help="Include declarations containing sorry/admit/sorryAx.")
    p_ts.add_argument("--t0-only", action="store_true", help="Return only T0 kernel-verified declarations.")
    p_ts.add_argument("--lean-version", default=None, help="Filter to repos matching Lean version (e.g. 4.37.1; use 'auto' to read lean-toolchain).")
    p_ts.add_argument("--commit-sha", default=None)
    p_ts.add_argument("--snapshot-id", default=None)
    p_ts.add_argument("--limit", type=int, default=20)
    add_json(p_ts)

    p_tsb = sub.add_parser("typesearch-batch", aliases=["batch-search"], help="Batch up to 16 Lean 4 type/conclusion queries in one RTT (sorry-free by default).")
    p_tsb.add_argument("queries", nargs="+", help="1 to 16 Loogle/type-search query strings.")
    p_tsb.add_argument("--repo", default=None)
    p_tsb.add_argument("--domain", default=None)
    p_tsb.add_argument("--kind", default=None)
    p_tsb.add_argument("--include-upstream", action="store_true")
    p_tsb.add_argument("--no-compiled", action="store_true")
    p_tsb.add_argument("--no-deduplicate", action="store_true")
    p_tsb.add_argument("--include-private", action="store_true")
    p_tsb.add_argument("--no-prefer-mathlib", action="store_true")
    p_tsb.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto")
    p_tsb.add_argument("--lake-manifest", type=Path, default=None)
    p_tsb.add_argument("--sorry-free", action="store_true", help="Exclude declarations containing sorry/admit/sorryAx (default ON).")
    p_tsb.add_argument("--include-sorry", action="store_true", help="Include declarations containing sorry/admit/sorryAx.")
    p_tsb.add_argument("--t0-only", action="store_true")
    p_tsb.add_argument("--lean-version", default=None)
    p_tsb.add_argument("--commit-sha", default=None)
    p_tsb.add_argument("--snapshot-id", default=None)
    p_tsb.add_argument("--limit-per-query", type=int, default=6)
    p_tsb.add_argument("--merged-limit", type=int, default=12)
    add_json(p_tsb)

    p_hyb = sub.add_parser("hybrid", help="Chat 1.2 Stage 1 hybrid retrieval across declarations, repos/modules, and papers (sorry-free by default).")
    p_hyb.add_argument("query")
    p_hyb.add_argument("--domain", default=None)
    p_hyb.add_argument("--repo", default=None)
    p_hyb.add_argument("--verified-only", action="store_true")
    p_hyb.add_argument("--include-private", action="store_true")
    p_hyb.add_argument("--no-prefer-mathlib", action="store_true")
    p_hyb.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto")
    p_hyb.add_argument("--lake-manifest", type=Path, default=None)
    p_hyb.add_argument("--no-compiled", action="store_true")
    p_hyb.add_argument("--no-deduplicate", action="store_true")
    p_hyb.add_argument("--sorry-free", action="store_true", help="Exclude declarations/modules containing sorry/admit/sorryAx (default ON).")
    p_hyb.add_argument("--include-sorry", action="store_true", help="Include declarations/modules containing sorry/admit/sorryAx.")
    p_hyb.add_argument("--t0-only", action="store_true")
    p_hyb.add_argument("--lean-version", default=None)
    p_hyb.add_argument("--commit-sha", default=None)
    p_hyb.add_argument("--snapshot-id", default=None)
    p_hyb.add_argument("--limit", type=int, default=12)
    p_hyb.add_argument("--paper-limit", type=int, default=6)
    add_json(p_hyb)

    p_subg = sub.add_parser("subgoal-retrieve", aliases=["p1-retrieve"], help="v10 P1 mid-proof retrieval from failed proof + Lean diagnostics (up to 4 queries).")
    p_subg.add_argument("--goal", default="", help="Theorem or subgoal statement being proved.")
    p_subg.add_argument("--diagnostic", default="", help="Lean 4 compiler diagnostic or extracted stuck goal.")
    p_subg.add_argument("--failed-code", default="", help="Failed Lean proof text.")
    p_subg.add_argument("--file", type=Path, default=None, help="Optional .lean file whose contents serve as failed_code.")
    p_subg.add_argument("--query", dest="queries", action="append", default=[], help="Optional extra query (repeatable).")
    p_subg.add_argument("--max-queries", type=int, default=4)
    p_subg.add_argument("--repo", default=None)
    p_subg.add_argument("--domain", default=None)
    p_subg.add_argument("--lean-version", default=None)
    p_subg.add_argument("--commit-sha", default=None)
    p_subg.add_argument("--snapshot-id", default=None)
    p_subg.add_argument("--no-prefer-mathlib", action="store_true")
    p_subg.add_argument("--prefer-cslib", nargs="?", const="true", choices=["auto", "true", "false"], default="auto")
    p_subg.add_argument("--lake-manifest", type=Path, default=None)
    p_subg.add_argument("--no-compiled", action="store_true")
    p_subg.add_argument("--no-deduplicate", action="store_true")
    p_subg.add_argument("--t0-only", action="store_true")
    p_subg.add_argument("--allow-sorry", action="store_true")
    p_subg.add_argument("--merged-limit", type=int, default=8)
    add_json(p_subg)

    p_lb = sub.add_parser("leaderboard", help="List top Missing Lemma & @[megatheorem] proving targets.")
    p_lb.add_argument("--kind", choices=["megatheorem", "sorry", "axiom"], default=None)
    p_lb.add_argument("--domain", default=None)
    p_lb.add_argument("--repo", default=None)
    p_lb.add_argument("-q", "--query", default=None)
    p_lb.add_argument("--sort", choices=["impact", "fanout", "refs", "shortest"], default="impact")
    p_lb.add_argument("--limit", type=int, default=20)
    p_lb.add_argument("--offset", type=int, default=0)
    add_json(p_lb)

    p_papers = sub.add_parser("papers", help="Search formalized research papers & Isabelle AFP entries.")
    p_papers.add_argument("query", nargs="?", default="")
    p_papers.add_argument("--domain", default=None)
    p_papers.add_argument("--limit", type=int, default=20)
    add_json(p_papers)

    p_decls = sub.add_parser("decls", help="Extract declarations (no proof bodies) from a file.")
    p_decls.add_argument("repo")
    p_decls.add_argument("path")
    p_decls.add_argument("--cursor")
    p_decls.add_argument("--max-decls", type=int, default=200)
    add_json(p_decls)

    p_decl = sub.add_parser("decl", help="Read one pinned source header by type search ID.")
    p_decl.add_argument("decl_id")
    add_json(p_decl)

    p_imp = sub.add_parser("imports", help="Resolve Lean 4 imports in a pinned file to upstream repos.")
    p_imp.add_argument("repo")
    p_imp.add_argument("path")
    add_json(p_imp)

    p_mega = sub.add_parser("megatheorems", help="Audit @[megatheorem] & axiom declarations in a pinned file.")
    p_mega.add_argument("repo")
    p_mega.add_argument("path")
    add_json(p_mega)

    p_trans = sub.add_parser("translate", help="Deterministic zero-LLM Lean 4 -> English reader (EST/STE).")
    p_trans.add_argument("source", nargs="?", default=None, help="Lean 4 source snippet (or use --file / --repo + --path).")
    p_trans.add_argument("--file", type=Path, default=None, help="Read Lean 4 source from a local file.")
    p_trans.add_argument("--repo", default=None, help="Indexed owner/repo to translate.")
    p_trans.add_argument("--path", default=None, help="File path inside --repo to translate.")
    p_trans.add_argument("--register", choices=["est", "ste"], default="est")
    p_trans.add_argument("--include-spec-audit", action="store_true", help="Attach deterministic statement-specification alignment checks.")
    p_trans.add_argument("--informal", default=None, help="Optional informal claim to cross-check when --include-spec-audit is set.")
    add_json(p_trans)

    p_sa = sub.add_parser("spec-audit", help="Statement-specification alignment audit (Nat subtraction, div-by-zero, vacuous hypotheses, informal cross-check).")
    p_sa.add_argument("source", nargs="?", default=None, help="Lean 4 declaration or proposition (or use --file).")
    p_sa.add_argument("--file", type=Path, default=None, help="Read Lean 4 source from a local file.")
    p_sa.add_argument("--informal", default=None, help="Optional informal claim to cross-check against the formal statement.")
    p_sa.add_argument("--register", choices=["est", "ste"], default="est")
    p_sa.add_argument("--mode", choices=["declaration", "proposition"], default="declaration")
    p_sa.add_argument("--run-turbo-lean", action="store_true")
    p_sa.add_argument("--run-falsify", action="store_true")
    add_json(p_sa)

    p_t0cov = sub.add_parser("t0-coverage", help="Show live corpus-wide T0 cryptographic kernel verification coverage.")
    p_t0cov.add_argument("--top-pools", type=int, default=20)
    add_json(p_t0cov)

    p_t0rcpt = sub.add_parser("t0-receipt", help="Fetch a cryptographic T0 kernel receipt by --cone or --repo + --path.")
    p_t0rcpt.add_argument("--cone", default=None, help="64-hex Merkle dependency cone SHA-256.")
    p_t0rcpt.add_argument("--repo", default=None)
    p_t0rcpt.add_argument("--path", default=None)
    add_json(p_t0rcpt)

    p_t0rep = sub.add_parser("t0-replay", help="Upload a local .olean bundle (.tar.gz or directory) for T0 kernel replay.")
    p_t0rep.add_argument("--repo", required=True, help="Repository name (owner/repo).")
    p_t0rep.add_argument("--lean-toolchain", required=True, help="Lean toolchain (e.g. leanprover/lean4:v4.37.1).")
    p_t0rep.add_argument("--bundle", type=Path, default=None, help="Existing .tar.gz bundle of .olean files.")
    p_t0rep.add_argument("--olean-dir", type=Path, default=None, help="Directory of .olean files to package into .tar.gz automatically.")
    p_t0rep.add_argument("--module", dest="modules", action="append", default=[], help="Module name(s) to replay (repeatable).")
    p_t0rep.add_argument("--project-root", default="")
    p_t0rep.add_argument("--head-sha", default="")
    p_t0rep.add_argument("--key", default=None)
    p_t0rep.add_argument("--token", default=None)
    add_json(p_t0rep)

    p_t3 = sub.add_parser("t3", help="Inspect Transitive-T3 static dependency-cone audit reports (summary, repo, file).")
    p_t3_sub = p_t3.add_subparsers(dest="t3_cmd", required=True)
    p_t3_sum = p_t3_sub.add_parser("summary", help="Corpus-wide T3 summary.")
    p_t3_sum.add_argument("--top-pools", type=int, default=20)
    add_json(p_t3_sum)
    p_t3_repo = p_t3_sub.add_parser("repo", help="T3 audit for one repository.")
    p_t3_repo.add_argument("repo")
    p_t3_repo.add_argument("--include-files", action="store_true")
    p_t3_repo.add_argument("--t3-status", default=None)
    p_t3_repo.add_argument("--t0-eligible", choices=["true", "false"], default=None)
    p_t3_repo.add_argument("--limit", type=int, default=100)
    add_json(p_t3_repo)
    p_t3_file = p_t3_sub.add_parser("file", help="T3 audit for one file.")
    p_t3_file.add_argument("repo")
    p_t3_file.add_argument("path")
    add_json(p_t3_file)

    p_vbm = sub.add_parser("vbm", help="Layer 3 VBM registry tools (list, get, audit, audit-toolchain, export).")
    p_vbm_sub = p_vbm.add_subparsers(dest="vbm_cmd", required=True)
    p_vbm_list = p_vbm_sub.add_parser("list", help="List/search VBM blocks by keyword, domain, toolchain, or structural query.")
    p_vbm_list.add_argument("-q", "--query", default=None)
    p_vbm_list.add_argument("--domain", default=None)
    p_vbm_list.add_argument("--status", choices=["ACTIVE", "RETRACTED"], default=None)
    p_vbm_list.add_argument("--lean-toolchain", default=None)
    p_vbm_list.add_argument("--structural-query", default=None, help="Name-invariant Lean statement to match structurally.")
    p_vbm_list.add_argument("--limit", type=int, default=50)
    p_vbm_list.add_argument("--offset", type=int, default=0)
    add_json(p_vbm_list)
    p_vbm_get = p_vbm_sub.add_parser("get", help="Fetch one VBM block with T0 receipt and minimal dependency slice.")
    p_vbm_get.add_argument("block_id")
    add_json(p_vbm_get)
    add_json(p_vbm_sub.add_parser("audit", help="Audit VBM blocks against upstream SHA/toolchain changes."))
    p_vbm_tc = p_vbm_sub.add_parser("audit-toolchain", help="Audit (or retract) VBM blocks against a target Lean toolchain.")
    p_vbm_tc.add_argument("--target-toolchain", default="leanprover/lean4:v4.37.1")
    p_vbm_tc.add_argument("--retract", action="store_true")
    p_vbm_tc.add_argument("--key", default=None)
    p_vbm_tc.add_argument("--token", default=None)
    add_json(p_vbm_tc)
    p_vbm_exp = p_vbm_sub.add_parser("export", help="Export portable local-first Lean 4 VBM bundle for offline recheck.")
    p_vbm_exp.add_argument("--block-ids", default=None, help="Comma-separated subset of block IDs.")
    p_vbm_exp.add_argument("--include-retracted", action="store_true")
    p_vbm_exp.add_argument("--target-toolchain", default=None)
    p_vbm_exp.add_argument("--out-dir", type=Path, default=None, help="Optional directory to materialize exported bundle files.")
    add_json(p_vbm_exp)

    add_json(sub.add_parser("verifier-status", help="Show live T0 Lean 4.37.1 verifier daemon status."))

    p_subm = sub.add_parser("submission", help="Inspect submitted proof status or T0 receipt (get, receipt).")
    p_subm_sub = p_subm.add_subparsers(dest="subm_cmd", required=True)
    p_subm_get = p_subm_sub.add_parser("get", help="Get submission status and static/T0 audit.")
    p_subm_get.add_argument("submission_id")
    add_json(p_subm_get)
    p_subm_rcpt = p_subm_sub.add_parser("receipt", help="Get signed T0 verification receipt for a submission.")
    p_subm_rcpt.add_argument("submission_id")
    add_json(p_subm_rcpt)

    p_audit = sub.add_parser("audit", help="Run static sorry/axiom/@[megatheorem] audit on a local .lean file.")
    p_audit.add_argument("file", type=Path)
    add_json(p_audit)

    p_sub = sub.add_parser("submit", help="Submit a verified Lean 4 proof snippet or repository (uses X-GigaLean-Key or Bearer token).")
    p_sub.add_argument("--title", required=True)
    p_sub.add_argument("--author", required=True)
    p_sub.add_argument("--domain", required=True)
    p_sub.add_argument("--kind", choices=["proof_snippet", "repo"], default="proof_snippet")
    p_sub.add_argument("--affiliation", default="")
    p_sub.add_argument("--paper-id", default="")
    p_sub.add_argument("--lean-toolchain", default="leanprover/lean4:v4.37.1", help="Pinned Lean toolchain (default: leanprover/lean4:v4.37.1).")
    p_sub.add_argument("--file", type=Path, default=None, help="Local .lean file for proof_snippet submission.")
    p_sub.add_argument("--lean-code", default=None, help="Inline Lean 4 source for proof_snippet submission.")
    p_sub.add_argument("--repo-url", default=None, help="Git repository URL for repo submission.")
    p_sub.add_argument("--key", default=None, help="GigaLean researcher/write API key (glk_...); defaults to $GIGALEAN_KEY or $GIGALEAN_API_KEY.")
    p_sub.add_argument("--token", default=None, help="Signed-in researcher session token; defaults to $GIGALEAN_TOKEN.")
    add_json(p_sub)

    add_json(sub.add_parser("doctor", help="Verify API connectivity, MCP setup, SKILL.md, and Lean 4 tools."))

    args = parser.parse_args()
    api = args.api_url.rstrip("/")

    if args.cmd == "stats":
        _emit(_api_get(api, "/api/v1/stats", fallback_static="/api/summary.json"), args.json)
    elif args.cmd == "search":
        lv = _detect_lean_version() if args.lean_version == "auto" else args.lean_version
        res = _api_get(
            api,
            "/api/v1/search",
            {
                "q": args.query,
                "domain": args.domain,
                "repo": args.repo,
                "tier": args.tier,
                "trust_level": args.trust_level,
                "verified_only": "true" if args.verified_only else None,
                "exclude_flagged": "true" if args.exclude_flagged else None,
                "sorry_free": "false" if args.include_sorry else "true",
                "t0_only": "true" if args.t0_only else "false",
                "lean_version": lv,
                "commit_sha": args.commit_sha,
                "limit": args.limit,
            },
        )
        _emit(res if args.json else res.get("results", []), args.json)
    elif args.cmd in ("typesearch", "loogle"):
        prefer_ml = (not args.no_prefer_mathlib) if args.prefer_mathlib is None else bool(args.prefer_mathlib)
        if args.repo:
            prefer_ml = False
        lv = _detect_lean_version() if args.lean_version == "auto" else args.lean_version
        pref_cs = _parse_tri_bool(args.prefer_cslib)
        manifest_inline = _read_lake_manifest_inline(args.lake_manifest)
        if manifest_inline is not None:
            body: dict[str, Any] = {
                "query": args.query,
                "include_upstream": not bool(args.no_upstream),
                "include_compiled": not bool(args.no_compiled),
                "deduplicate": not bool(args.no_deduplicate),
                "exclude_private": not bool(args.include_private),
                "prefer_mathlib": prefer_ml,
                "sorry_free": not bool(args.include_sorry),
                "t0_only": bool(args.t0_only),
                "lake_manifest": manifest_inline,
                "limit": args.limit,
            }
            if pref_cs is not None:
                body["prefer_cslib"] = pref_cs
            for k, v in (("repo", args.repo), ("domain", args.domain), ("kind", args.kind), ("lean_version", lv), ("commit_sha", args.commit_sha), ("snapshot_id", args.snapshot_id)):
                if v:
                    body[k] = v
            res = _http_json(f"{api}/api/v1/typesearch", method="POST", body=body)
        else:
            res = _api_get(
                api,
                "/api/v1/typesearch",
                {
                    "q": args.query,
                    "repo": args.repo,
                    "domain": args.domain,
                    "kind": args.kind,
                    "include_upstream": "false" if args.no_upstream else "true",
                    "include_compiled": "false" if args.no_compiled else "true",
                    "deduplicate": "false" if args.no_deduplicate else "true",
                    "exclude_private": "false" if args.include_private else "true",
                    "prefer_mathlib": "true" if prefer_ml else "false",
                    "prefer_cslib": None if pref_cs is None else ("true" if pref_cs else "false"),
                    "sorry_free": "false" if args.include_sorry else "true",
                    "t0_only": "true" if args.t0_only else "false",
                    "lean_version": lv,
                    "commit_sha": args.commit_sha,
                    "snapshot_id": args.snapshot_id,
                    "limit": args.limit,
                },
            )
        _emit(res if args.json else res.get("hits", []), args.json)
    elif args.cmd in ("typesearch-batch", "batch-search"):
        lv = _detect_lean_version() if args.lean_version == "auto" else args.lean_version
        pref_cs = _parse_tri_bool(args.prefer_cslib)
        manifest_inline = _read_lake_manifest_inline(args.lake_manifest)
        body = {
            "queries": args.queries[:16],
            "include_upstream": bool(args.include_upstream),
            "include_compiled": not bool(args.no_compiled),
            "deduplicate": not bool(args.no_deduplicate),
            "exclude_private": not bool(args.include_private),
            "prefer_mathlib": (not bool(args.no_prefer_mathlib)) and (not bool(args.repo)),
            "sorry_free": not bool(args.include_sorry),
            "t0_only": bool(args.t0_only),
            "limit_per_query": args.limit_per_query,
            "merged_limit": args.merged_limit,
        }
        if pref_cs is not None:
            body["prefer_cslib"] = pref_cs
        if manifest_inline is not None:
            body["lake_manifest"] = manifest_inline
        for k, v in (("repo", args.repo), ("domain", args.domain), ("kind", args.kind), ("lean_version", lv), ("commit_sha", args.commit_sha), ("snapshot_id", args.snapshot_id)):
            if v:
                body[k] = v
        res = _http_json(f"{api}/api/v1/typesearch/batch", method="POST", body=body)
        _emit(res if args.json else res.get("merged_hits", []), args.json)
    elif args.cmd == "hybrid":
        lv = _detect_lean_version() if args.lean_version == "auto" else args.lean_version
        pref_cs = _parse_tri_bool(args.prefer_cslib)
        manifest_inline = _read_lake_manifest_inline(args.lake_manifest)
        body = {
            "query": args.query,
            "verified_only": bool(args.verified_only),
            "exclude_private": not bool(args.include_private),
            "prefer_mathlib": (not bool(args.no_prefer_mathlib)) and (not bool(args.repo)),
            "include_compiled": not bool(args.no_compiled),
            "deduplicate": not bool(args.no_deduplicate),
            "sorry_free": not bool(args.include_sorry),
            "t0_only": bool(args.t0_only),
            "limit": args.limit,
            "paper_limit": args.paper_limit,
        }
        if pref_cs is not None:
            body["prefer_cslib"] = pref_cs
        if manifest_inline is not None:
            body["lake_manifest"] = manifest_inline
        for k, v in (("repo", args.repo), ("domain", args.domain), ("lean_version", lv), ("commit_sha", args.commit_sha), ("snapshot_id", args.snapshot_id)):
            if v:
                body[k] = v
        res = _http_json(f"{api}/api/v1/search/hybrid", method="POST", body=body)
        _emit(res, args.json)
    elif args.cmd in ("subgoal-retrieve", "p1-retrieve"):
        lv = _detect_lean_version() if args.lean_version == "auto" else args.lean_version
        pref_cs = _parse_tri_bool(args.prefer_cslib)
        manifest_inline = _read_lake_manifest_inline(args.lake_manifest)
        failed_code = args.failed_code or (args.file.read_text(encoding="utf-8") if args.file else "")
        body = {
            "goal_statement": args.goal,
            "diagnostic": args.diagnostic,
            "failed_code": failed_code,
            "max_queries": args.max_queries,
            "prefer_mathlib": (not bool(args.no_prefer_mathlib)) and (not bool(args.repo)),
            "include_compiled": not bool(args.no_compiled),
            "deduplicate": not bool(args.no_deduplicate),
            "sorry_free": not bool(args.allow_sorry),
            "t0_only": bool(args.t0_only),
            "merged_limit": args.merged_limit,
        }
        if pref_cs is not None:
            body["prefer_cslib"] = pref_cs
        if manifest_inline is not None:
            body["lake_manifest"] = manifest_inline
        if args.queries:
            body["queries"] = args.queries[:16]
        for k, v in (("repo", args.repo), ("domain", args.domain), ("lean_version", lv), ("commit_sha", args.commit_sha), ("snapshot_id", args.snapshot_id)):
            if v:
                body[k] = v
        res = _http_json(f"{api}/api/v1/subgoal-retrieve", method="POST", body=body)
        _emit(res if args.json else res.get("merged_hits", []), args.json)
    elif args.cmd == "leaderboard":
        res = _api_get(
            api,
            "/api/v1/leaderboard",
            {
                "kind": args.kind,
                "domain": args.domain,
                "repo": args.repo,
                "q": args.query,
                "sort": args.sort,
                "limit": args.limit,
                "offset": args.offset,
            },
            fallback_static="/api/leaderboard.json",
        )
        _print_leaderboard(res, args.json)
    elif args.cmd == "papers":
        res = _api_get(api, "/api/v1/papers", {"q": args.query, "domain": args.domain, "limit": args.limit})
        _emit(res if args.json else res.get("papers", []), args.json)
    elif args.cmd == "decls":
        _emit(_api_get(api, "/api/v1/decls", {"repo": args.repo, "path": args.path,
                                             "cursor": args.cursor, "max_decls": args.max_decls}), args.json)
    elif args.cmd == "decl":
        _emit(_api_get(api, "/api/v1/decl", {"decl_id": args.decl_id}), args.json)
    elif args.cmd == "imports":
        _emit(_api_get(api, "/api/v1/imports", {"repo": args.repo, "path": args.path}), args.json)
    elif args.cmd == "megatheorems":
        _emit(_api_get(api, "/api/v1/megatheorems", {"repo": args.repo, "path": args.path}), args.json)
    elif args.cmd == "translate":
        if args.repo and args.path:
            res = _api_get(api, "/api/v1/translate", {"repo": args.repo, "path": args.path, "register": args.register})
        else:
            src = args.file.read_text(encoding="utf-8") if args.file else (args.source or "")
            if not src.strip():
                raise SystemExit("Provide Lean 4 source text, --file <path>, or --repo + --path.")
            t_body: dict[str, Any] = {
                "source": src,
                "register": args.register,
                "include_spec_audit": bool(args.include_spec_audit),
            }
            if args.informal:
                t_body["informal_statement"] = args.informal
            res = _http_json(f"{api}/api/v1/translate", method="POST", body=t_body)
        _emit(res, args.json)
    elif args.cmd == "spec-audit":
        src = args.file.read_text(encoding="utf-8") if args.file else (args.source or "")
        if not src.strip():
            raise SystemExit("Provide Lean 4 source text or --file <path>.")
        sa_body: dict[str, Any] = {
            "source": src,
            "register": args.register,
            "mode": args.mode,
            "run_turbo_lean": bool(args.run_turbo_lean),
            "run_falsify": bool(args.run_falsify),
        }
        if args.informal:
            sa_body["informal_statement"] = args.informal
        res = _http_json(f"{api}/api/v1/spec-audit", method="POST", body=sa_body)
        _emit(res, args.json)
    elif args.cmd == "t0-coverage":
        _emit(_api_get(api, "/api/v1/t0/coverage", {"top_pools": args.top_pools}), args.json)
    elif args.cmd == "t0-receipt":
        if not args.cone and not (args.repo and args.path):
            raise SystemExit("Provide --cone <sha256> or both --repo and --path.")
        _emit(_api_get(api, "/api/v1/t0/receipt", {"cone": args.cone, "repo": args.repo, "path": args.path}), args.json)
    elif args.cmd == "t0-replay":
        if args.bundle:
            raw_tgz = args.bundle.read_bytes()
        elif args.olean_dir:
            if not args.olean_dir.is_dir():
                raise SystemExit(f"Not a directory: {args.olean_dir}")
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                for fp in sorted(args.olean_dir.rglob("*.olean")):
                    tf.add(fp, arcname=str(fp.relative_to(args.olean_dir)))
            raw_tgz = buf.getvalue()
        else:
            raise SystemExit("Provide --bundle <path.tar.gz> or --olean-dir <dir>.")
        r_body: dict[str, Any] = {
            "repo": args.repo,
            "lean_toolchain": args.lean_toolchain,
            "olean_bundle_b64": base64.b64encode(raw_tgz).decode("ascii"),
            "project_root": args.project_root,
            "head_sha": args.head_sha,
        }
        if args.modules:
            r_body["modules"] = args.modules
        res = _http_json(f"{api}/api/v1/t0/replay", method="POST", body=r_body, extra_headers=_auth_headers(args.key, args.token), timeout=120.0)
        _emit(res, args.json)
    elif args.cmd == "t3":
        if args.t3_cmd == "summary":
            _emit(_api_get(api, "/api/v1/t3/summary", {"top_pools": args.top_pools}), args.json)
        elif args.t3_cmd == "repo":
            _emit(
                _api_get(
                    api,
                    "/api/v1/t3/repo",
                    {
                        "repo": args.repo,
                        "include_files": "true" if args.include_files else "false",
                        "t3_status": args.t3_status,
                        "t0_eligible": args.t0_eligible,
                        "limit": args.limit,
                    },
                ),
                args.json,
            )
        elif args.t3_cmd == "file":
            _emit(_api_get(api, "/api/v1/t3/file", {"repo": args.repo, "path": args.path}), args.json)
    elif args.cmd == "vbm":
        if args.vbm_cmd == "list":
            _emit(
                _api_get(
                    api,
                    "/api/v1/vbm/blocks",
                    {
                        "q": args.query,
                        "domain": args.domain,
                        "status": args.status,
                        "lean_toolchain": args.lean_toolchain,
                        "structural_query": args.structural_query,
                        "limit": args.limit,
                        "offset": args.offset,
                    },
                ),
                args.json,
            )
        elif args.vbm_cmd == "get":
            _emit(_api_get(api, f"/api/v1/vbm/blocks/{urllib.parse.quote(args.block_id, safe='')}"), args.json)
        elif args.vbm_cmd == "audit":
            _emit(_api_get(api, "/api/v1/vbm/audit"), args.json)
        elif args.vbm_cmd == "audit-toolchain":
            if args.retract:
                res = _http_json(
                    f"{api}/api/v1/vbm/audit-toolchain",
                    method="POST",
                    body={"target_toolchain": args.target_toolchain, "retract": True},
                    extra_headers=_auth_headers(args.key, args.token),
                )
            else:
                res = _api_get(api, "/api/v1/vbm/audit-toolchain", {"target_toolchain": args.target_toolchain})
            _emit(res, args.json)
        elif args.vbm_cmd == "export":
            res = _api_get(
                api,
                "/api/v1/vbm/export",
                {
                    "block_ids": args.block_ids,
                    "include_retracted": "true" if args.include_retracted else "false",
                    "target_toolchain": args.target_toolchain,
                },
            )
            if args.out_dir and isinstance(res.get("files"), dict):
                out_root = args.out_dir.resolve()
                for rel_p, content in res["files"].items():
                    dest = (out_root / rel_p).resolve()
                    if not str(dest).startswith(str(out_root)):
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(str(content), encoding="utf-8")
                    if rel_p.endswith(".sh"):
                        dest.chmod(0o755)
            _emit(res, args.json)
    elif args.cmd == "verifier-status":
        _emit(_api_get(api, "/api/v1/verifier/status"), args.json)
    elif args.cmd == "submission":
        sid = urllib.parse.quote(args.submission_id, safe="")
        if args.subm_cmd == "get":
            _emit(_api_get(api, f"/api/v1/submissions/{sid}"), args.json)
        elif args.subm_cmd == "receipt":
            _emit(_api_get(api, f"/api/v1/submissions/{sid}/receipt"), args.json)
    elif args.cmd == "audit":
        code = args.file.read_text(encoding="utf-8")
        res = _http_json(f"{api}/api/v1/audit-lean", method="POST", body={"lean_code": code})
        _emit(res, args.json)
    elif args.cmd == "submit":
        extra = _auth_headers(args.key, args.token)
        payload: dict[str, Any] = {
            "kind": args.kind,
            "title": args.title,
            "author": args.author,
            "domain": args.domain,
            "affiliation": args.affiliation,
            "paper_id": args.paper_id,
            "lean_toolchain": args.lean_toolchain,
        }
        if args.kind == "proof_snippet":
            code = args.file.read_text(encoding="utf-8") if args.file else (args.lean_code or "")
            if not code.strip():
                raise SystemExit("proof_snippet submission requires --file <path> or --lean-code <code>.")
            payload["lean_code"] = code
        else:
            if not args.repo_url:
                raise SystemExit("repo submission requires --repo-url <url>.")
            payload["repo_url"] = args.repo_url
        res = _http_json(f"{api}/api/v1/submissions", method="POST", body=payload, extra_headers=extra)
        _emit(res, args.json)
    elif args.cmd == "doctor":
        _cmd_doctor(api, args.json)


if __name__ == "__main__":
    main()
PYEOF

chmod +x "$CLI_PATH"

# 2. Install portable GigaLean Agent Skill (SKILL.md)
if [ "$INSTALL_SKILL" -eq 1 ]; then
  SKILL_TMP="$GIGALEAN_HOME/SKILL.md.tmp"
  if curl -fsSL "${SITE_URL}/skills/gigalean/SKILL.md" -o "$SKILL_TMP" 2>/dev/null; then
    for sdir in "$HOME/.agents/skills/gigalean"; do
      mkdir -p "$sdir"
      cp "$SKILL_TMP" "$sdir/SKILL.md"
    done
    info "Installed Agent Skill to $HOME/.agents/skills/gigalean/SKILL.md"
    if [ -d "$HOME/.claude" ]; then
      mkdir -p "$HOME/.claude/skills/gigalean"
      cp "$SKILL_TMP" "$HOME/.claude/skills/gigalean/SKILL.md"
      info "Installed Agent Skill to $HOME/.claude/skills/gigalean/SKILL.md"
    fi
    if [ -d "$HOME/.codex" ]; then
      mkdir -p "$HOME/.codex/skills/gigalean"
      cp "$SKILL_TMP" "$HOME/.codex/skills/gigalean/SKILL.md"
      info "Installed Agent Skill to $HOME/.codex/skills/gigalean/SKILL.md"
    fi
    if [ "$INSTALL_PROJECT_SKILL" -eq 1 ]; then
      mkdir -p ".agents/skills/gigalean"
      cp "$SKILL_TMP" ".agents/skills/gigalean/SKILL.md"
      info "Installed project-local Agent Skill to ./.agents/skills/gigalean/SKILL.md"
    fi
    rm -f "$SKILL_TMP"
  else
    rm -f "$SKILL_TMP"
    warn "Could not download SKILL.md from ${SITE_URL}/skills/gigalean/SKILL.md (continuing)"
  fi
fi

# 3. Auto-configure hosted Streamable HTTP MCP server for detected agents
if [ "$INSTALL_MCP" -eq 1 ]; then
  python3 - "$MCP_URL" "$GIGALEAN_HOME" <<'PYEOF'
import json
import os
import sys
from pathlib import Path

mcp_url = sys.argv[1]
gl_home = Path(sys.argv[2])
home = Path.home()

# Always write portable reference MCP config
ref_path = gl_home / "mcp.json"
ref_doc = {
    "mcpServers": {
        "gigalean": {
            "url": mcp_url,
        }
    }
}
ref_path.write_text(json.dumps(ref_doc, indent=2) + "\n", encoding="utf-8")
print(f"[gigalean] Wrote portable MCP config to {ref_path}")

def merge_json_mcp(cfg_path: Path, entry: dict, label: str) -> None:
    try:
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8") or "{}")
            if not isinstance(data, dict):
                return
        else:
            data = {}
        servers = data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            return
        if "gigalean" not in servers:
            servers["gigalean"] = entry
            tmp = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, cfg_path)
            print(f"[gigalean] Configured {label} MCP server in {cfg_path}")
        else:
            print(f"[gigalean] {label} MCP server already configured in {cfg_path}")
    except Exception as exc:
        print(f"[gigalean] warning: skipped {label} MCP config ({cfg_path}): {exc}", file=sys.stderr)

# Cursor
if (home / ".cursor").is_dir():
    merge_json_mcp(home / ".cursor" / "mcp.json", {"url": mcp_url}, "Cursor")

# Gemini CLI
if (home / ".gemini").is_dir():
    merge_json_mcp(home / ".gemini" / "settings.json", {"httpUrl": mcp_url, "url": mcp_url}, "Gemini CLI")

# OpenResearch (orx)
if (home / ".config" / "openresearch").is_dir():
    merge_json_mcp(home / ".config" / "openresearch" / "mcp.json", {"url": mcp_url}, "OpenResearch")

# Zed editor (~/.config/zed/settings.json -> context_servers.gigalean)
zed_dir = home / ".config" / "zed"
if zed_dir.is_dir():
    zed_cfg = zed_dir / "settings.json"
    try:
        if zed_cfg.is_file():
            zdata = json.loads(zed_cfg.read_text(encoding="utf-8") or "{}")
            if not isinstance(zdata, dict):
                zdata = None
        else:
            zdata = {}
        if isinstance(zdata, dict):
            ctx = zdata.setdefault("context_servers", {})
            if isinstance(ctx, dict) and "gigalean" not in ctx:
                ctx["gigalean"] = {"url": mcp_url}
                tmp = zed_cfg.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(zdata, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp, zed_cfg)
                print(f"[gigalean] Configured Zed MCP server in {zed_cfg}")
            elif isinstance(ctx, dict):
                print(f"[gigalean] Zed MCP server already configured in {zed_cfg}")
    except Exception as exc:
        print(f"[gigalean] warning: skipped Zed MCP config ({zed_cfg}): {exc}", file=sys.stderr)

# Codex CLI (TOML)
codex_dir = home / ".codex"
if codex_dir.is_dir():
    toml_path = codex_dir / "config.toml"
    try:
        existing = toml_path.read_text(encoding="utf-8") if toml_path.is_file() else ""
        if "[mcp_servers.gigalean]" not in existing:
            block = f'\n[mcp_servers.gigalean]\nurl = "{mcp_url}"\n'
            toml_path.write_text(existing.rstrip("\n") + "\n" + block if existing.strip() else block.lstrip("\n"), encoding="utf-8")
            print(f"[gigalean] Configured Codex CLI MCP server in {toml_path}")
        else:
            print(f"[gigalean] Codex CLI MCP server already configured in {toml_path}")
    except Exception as exc:
        print(f"[gigalean] warning: skipped Codex CLI config ({toml_path}): {exc}", file=sys.stderr)
PYEOF

  # Claude Code CLI registration (official command, non-fatal if unavailable)
  if [ -z "${GIGALEAN_SKIP_CLAUDE_CLI:-}" ] && command -v claude >/dev/null 2>&1; then
    if claude mcp list 2>/dev/null | grep -q "gigalean"; then
      info "Claude Code MCP server 'gigalean' already configured"
    else
      if claude mcp add -s user --transport http gigalean "$MCP_URL" >/dev/null 2>&1; then
        info "Configured Claude Code MCP server 'gigalean' ($MCP_URL)"
      else
        warn "Could not auto-register with 'claude mcp add' — run: claude mcp add -s user --transport http gigalean $MCP_URL"
      fi
    fi
  fi
fi

# 4. Optional local clone (--local) for offline SQLite FTS5 & private Layer-3 VBM
if [ "$INSTALL_LOCAL" -eq 1 ]; then
  if ! command -v git >/dev/null 2>&1; then
    warn "git not found — skipping --local clone"
  else
    LOCAL_REPO="$GIGALEAN_HOME/repo"
    if [ -d "$LOCAL_REPO/.git" ]; then
      info "Updating local GigaLean repository in $LOCAL_REPO"
      git -C "$LOCAL_REPO" pull --ff-only >/dev/null 2>&1 || warn "git pull failed in $LOCAL_REPO"
    else
      info "Cloning mit-cba-gigalean (shallow) into $LOCAL_REPO"
      git clone --depth 1 "$REPO_GIT_URL" "$LOCAL_REPO"
    fi
    info "Local stdio MCP server available at: python3 $LOCAL_REPO/scripts/gigalean_mcp.py --transport stdio"
  fi
fi

# 5. Live health check & PATH guidance
if [ "$RUN_DOCTOR" -eq 1 ]; then
  GIGALEAN_INSTALL_SOURCE="install.sh" "$CLI_PATH" --api-url "$API_URL" doctor || true
fi

case ":${PATH:-}:" in
  *":$BIN_DIR:"*) ;;
  *)
    printf "\n[gigalean] Add %s to your PATH to run 'gigalean' directly:\n" "$BIN_DIR"
    printf "  export PATH=\"%s:\$PATH\"\n" "$BIN_DIR"
    ;;
esac

cat <<EOF

[gigalean] Setup complete. Try:
  gigalean stats
  gigalean leaderboard --kind megatheorem --limit 10
  gigalean typesearch '|- _ * _ = _ * _'
  gigalean search "Riemann" --domain number-theory
EOF
