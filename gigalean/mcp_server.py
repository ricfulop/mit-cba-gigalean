"""GigaLean Model Context Protocol (MCP) & HTTP REST API Server.

Connects MIT CBA GigaLean (https://gigalean.org) to:
- alphaXiv OpenResearch (`orx`), Claude Code, Cursor, Codex, Zed, Gemini CLI (MCP stdio + Streamable HTTP `/mcp/v1`)
- Lean 4 toolchains, autonomous provers, and browsers (REST `/api/v1/*` + proof submission endpoint)
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .analytics import (
    count_served_declarations_from_hits,
    record_declarations_served,
    resolve_analytics_db_path,
)
from .clm_bridge import CLMVerifiedStore, DEFAULT_LEAN_TOOLCHAIN
from .decl_identity import read_error, read_status
from .leaderboard import GigaLeanLeaderboard
from .lean_to_english import translate_declarations, translate_lean
from .loogle_engine import StaleSnapshotError, parse_optional_bool
from .profiles import GigaLeanProfileStore
from .rlm_env import GigaLeanRLMEnv
from .spec_alignment import audit_statement_alignment
from .submissions import (
    audit_lean_code,
    get_submission,
    get_submission_receipt,
    list_submissions,
    render_formalization_yaml,
    save_submission,
)


def configured_write_keys() -> set[str]:
    """Return configured API keys accepted for write endpoints (`X-GigaLean-Key`)."""
    raw = os.environ.get("GIGALEAN_WRITE_API_KEYS", "").strip()
    keys = {k.strip() for k in raw.split(",") if k.strip()}
    if not keys and os.environ.get("GIGALEAN_REQUIRE_WRITE_AUTH", "").strip().lower() in ("1", "true", "yes", "on"):
        keys = {k.strip() for k in os.environ.get("GIGALEAN_API_KEYS", "").split(",") if k.strip()}
    return keys


def write_auth_enforced() -> bool:
    """True when write endpoints (`vbm_register`, `vbm_audit` retract, `submit_proof`) require `X-GigaLean-Key`."""
    if os.environ.get("GIGALEAN_WRITE_API_KEYS", "").strip():
        return True
    return os.environ.get("GIGALEAN_REQUIRE_WRITE_AUTH", "").strip().lower() in ("1", "true", "yes", "on")


def verify_write_key(api_key: str | None) -> bool:
    """Verify `X-GigaLean-Key` when write auth is enabled."""
    if not write_auth_enforced():
        return True
    key = (api_key or "").strip()
    if not key:
        return False
    allowed = configured_write_keys()
    return bool(allowed) and key in allowed

MCP_PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_MCP_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)


def negotiate_mcp_protocol_version(requested: str | None) -> str:
    """Echo a mutually supported MCP protocol version, falling back to latest."""
    req = str(requested or "").strip()
    if req in SUPPORTED_MCP_PROTOCOL_VERSIONS:
        return req
    return MCP_PROTOCOL_VERSION


SERVER_INFO = {
    "name": "mit-cba-gigalean",
    "version": "1.3.0",
    "websiteUrl": "https://gigalean.org",
}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "gigalean_stats",
        "description": "Return live MIT CBA GigaLean corpus totals (Lean 4 & cross-assistant files, repository count, trust-level counts, compression ratios, sync deltas).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gigalean_search",
        "description": "Sub-10ms SQLite FTS5 search across all formal proof modules (Lean 4, Isabelle/HOL, Rocq, Metamath) with optional domain/repo/tier/trust/assistant filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (e.g. 'graviton', 'TensorLean', 'Sparkle', 'arXiv:2601')."},
                "domain": {"type": "string", "description": "Optional canonical domain slug (e.g. 'analysis', 'tensors-ml-gpu', 'hardware-circuits-zk', 'quantum-computation-info')."},
                "repo": {"type": "string", "description": "Optional owner/repo filter (e.g. 'TauCetiProject/TauCeti')."},
                "assistant": {"type": "string", "enum": ["lean4", "isabelle", "rocq", "metamath", "multi"]},
                "tier": {"type": "string", "description": "Optional tier slug (mit-cba, core-foundation, formalized-papers, conjectures-blueprints, systems-hardware-physics, ai-provers, cross-assistant, community-discovered)."},
                "trust_level": {"type": "string", "enum": ["verified_core", "curated", "community"], "description": "Filter by trust tier."},
                "verified_only": {"type": "boolean", "default": False, "description": "If true, exclude auto-discovered community repos and search only verified_core/curated repos."},
                "exclude_flagged": {"type": "boolean", "default": False, "description": "If true, exclude repositories with high-severity Layer-1 integrity alerts (e.g. axiom : False, prompt injection, hidden bidi Unicode, lakefile shell exec)."},
                "sorry_free": {"type": "boolean", "default": True, "description": "Default true: exclude modules containing indexed sorry/admit/sorryAx declarations. Pass false to include incomplete proofs."},
                "t0_only": {"type": "boolean", "default": False, "description": "If true, return only T0 kernel-verified modules carrying a valid cryptographic cone receipt."},
                "lean_version": {"type": "string", "description": "Optional Lean version filter (e.g. '4.28.0' or '4.37.1')."},
                "commit_sha": {"type": "string", "description": "Optional commit SHA prefix filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "required": ["query"],
        },
    },
    {
        "name": "gigalean_search_papers",
        "description": "Search 29,000+ formalized research papers (arXiv, journals, MIT CBA manuscripts) and 1,043+ Isabelle AFP entries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": "", "description": "arXiv ID, paper slug, or topic keyword."},
                "domain": {"type": "string", "description": "Optional canonical domain slug."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
    {
        "name": "gigalean_get_decl",
        "description": "Read one proof-free source header by a pinned decl_id from gigalean_type_search. Retry search on stale_snapshot. Syntax scans do not establish transitive dependencies.",
        "inputSchema": {
            "type": "object",
            "properties": {"decl_id": {"type": "string", "maxLength": 4096}},
            "required": ["decl_id"],
        },
    },
    {
        "name": "gigalean_read_decls",
        "description": "Read source headers in file order. Pass next_cursor as cursor while truncated is true. File-level sorry/axiom scans are syntactic only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository full name (owner/repo)."},
                "path": {"type": "string", "description": "File path inside the repository."},
                "cursor": {"type": "string", "description": "Opaque continuation for the same file and revision."},
                "after_id": {"type": "integer", "minimum": 0, "description": "Optional line-number keyset cursor (returns declarations strictly after this line)."},
                "max_decls": {"type": "integer", "default": 200, "minimum": 1, "maximum": 1000},
            },
            "required": ["repo", "path"],
        },
    },
    {
        "name": "gigalean_get_decls_batch",
        "description": "Resolve up to 256 (repo, qualified_name) pairs in a single B-tree index lookup with inline source_header, is_private, module, commit_sha, lean_toolchain, and snapshot_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snapshot_id": {"type": "string", "description": "Optional expected snapshot_id (returns stale_snapshot if changed)."},
                "exclude_private": {"type": "boolean", "default": False, "description": "If true, exclude private declarations."},
                "items": {
                    "type": "array",
                    "maxItems": 256,
                    "items": {
                        "type": "object",
                        "properties": {
                            "repo": {"type": "string"},
                            "qualified_name": {"type": "string"},
                        },
                        "required": ["repo", "qualified_name"],
                    },
                },
            },
            "required": ["items"],
        },
    },
    {
        "name": "gigalean_imports",
        "description": "Inspect Lean 4 import statements in a pinned file and resolve them back to upstream GigaLean repositories (Mathlib, TauCeti, PaperLib, Physlib, Cslib).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["repo", "path"],
        },
    },
    {
        "name": "gigalean_megatheorems",
        "description": "Audit @[megatheorem] private axioms, corollaries, and unproved axiom declarations in a pinned Lean 4 file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["repo", "path"],
        },
    },
    {
        "name": "gigalean_domains",
        "description": "List all auto-classified mathematical, physics, tensor, hardware/circuit, and verification domains with file counts and top subareas.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gigalean_repos",
        "description": "List tracked repositories with exact pinned commit SHAs, Lean toolchains, trust levels, tiers, and file counts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tier": {"type": "string"},
                "domain": {"type": "string"},
                "assistant": {"type": "string"},
                "trust_level": {"type": "string", "enum": ["verified_core", "curated", "community"]},
                "verified_only": {"type": "boolean", "default": False},
                "exclude_flagged": {"type": "boolean", "default": False, "description": "If true, exclude repositories with high-severity Layer-1 integrity alerts."},
                "sorry_free": {"type": "boolean", "default": False, "description": "If true, return only repositories with zero indexed sorry/admit/sorryAx declarations."},
                "t0_only": {"type": "boolean", "default": False, "description": "If true, return only repositories with at least one T0 kernel-verified file."},
                "max_sorry_ratio": {"type": "number", "minimum": 0, "maximum": 1, "description": "Optional maximum allowed fraction of sorry declarations in a repository."},
            },
        },
    },
    {
        "name": "gigalean_type_search",
        "description": "Type Search: Lean 4 declaration, type-signature, and conclusion pattern search across GigaLean's cross-repository declaration index plus optional live Mathlib4 .olean type-unification pass-through. Supports '\"substr\"', '|- <conclusion>', '(?a -> ?b) -> List ?a -> List ?b', 'Constant.Name', and comma-separated conjunctions. Pass a pinned decl_id to gigalean_get_decl.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Type Search query string (e.g. '|- _ * _ = _ * _', '(?a -> ?b) -> List ?a -> List ?b', 'Finset.sum, \"comm\"')."},
                "repo": {"type": "string", "description": "Optional owner/repo scope filter."},
                "domain": {"type": "string", "description": "Optional canonical domain slug filter."},
                "kind": {"type": "string", "enum": ["theorem", "lemma", "def", "abbrev", "structure", "class", "inductive", "axiom", "opaque", "instance"], "description": "Optional declaration kind filter."},
                "exclude_private": {"type": "boolean", "default": False, "description": "If true, filter out private declarations (e.g. private Init.Omega.IntList collisions)."},
                "prefer_mathlib": {"type": "boolean", "default": False, "description": "If true, prioritize directly importable Mathlib 4 / Lean 4 core / Batteries declarations ahead of community repos."},
                "prefer_cslib": {"type": "boolean", "description": "Optional override to boost canonical leanprover/cslib into the directly importable foundation stack. Omit for auto-detection (activates on computer-science-verification domain or lake_manifest requiring cslib)."},
                "lake_manifest": {"type": "string", "description": "Optional inline lake-manifest.json JSON string (max 256 KiB) so cslib dependencies auto-enable CSLib core boosting. Server filesystem paths are ignored on network endpoints."},
                "sorry_free": {"type": "boolean", "default": True, "description": "Default true: exclude declarations containing sorry/admit/sorryAx. Pass false to include incomplete declarations."},
                "t0_only": {"type": "boolean", "default": False, "description": "If true, return only T0 kernel-verified declarations carrying a valid cone receipt."},
                "lean_version": {"type": "string", "description": "Optional Lean toolchain version filter (e.g. '4.37.1')."},
                "commit_sha": {"type": "string", "description": "Optional commit SHA prefix filter."},
                "snapshot_id": {"type": "string", "description": "Optional expected snapshot_id (returns stale_snapshot if changed)."},
                "include_upstream": {"type": "boolean", "default": True, "description": "Also merge live Mathlib4 .olean type-unification matches from external upstream."},
                "include_compiled": {"type": "boolean", "default": True, "description": "Also search local compiled .olean elaborated types (non-Mathlib + core Lean libraries) when indexed."},
                "deduplicate": {"type": "boolean", "default": True, "description": "Collapse identical cross-repo/mirror declaration copies while preserving canonical provenance and also_in."},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            },
            "required": ["query"],
        },
    },
    {
        "name": "gigalean_type_search_batch",
        "description": "Batched Type Search for model-directed and mid-proof subgoal retrieval: resolve up to 16 type/conclusion/name queries in a single RPC with server-side deduplication, exclude_private=true, and Mathlib-first ranking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "queries": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 16, "description": "List of up to 16 Type Search queries."},
                "repo": {"type": "string"},
                "domain": {"type": "string"},
                "kind": {"type": "string", "enum": ["theorem", "lemma", "def", "abbrev", "structure", "class", "inductive", "axiom", "opaque", "instance"]},
                "exclude_private": {"type": "boolean", "default": True},
                "prefer_mathlib": {"type": "boolean", "default": True},
                "prefer_cslib": {"type": "boolean", "description": "Optional override to include leanprover/cslib in the foundation core stack; omit for auto-detection."},
                "lake_manifest": {"type": "string", "description": "Optional inline lake-manifest.json JSON string (max 256 KiB) to detect cslib dependencies."},
                "sorry_free": {"type": "boolean", "default": True, "description": "Default true: exclude declarations containing sorry/admit/sorryAx. Pass false to include them."},
                "t0_only": {"type": "boolean", "default": False, "description": "If true, return only T0 kernel-verified declarations."},
                "lean_version": {"type": "string"},
                "commit_sha": {"type": "string"},
                "snapshot_id": {"type": "string"},
                "include_upstream": {"type": "boolean", "default": False},
                "include_compiled": {"type": "boolean", "default": True},
                "deduplicate": {"type": "boolean", "default": True},
                "limit_per_query": {"type": "integer", "default": 6, "minimum": 1, "maximum": 50},
                "merged_limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 100},
            },
            "required": ["queries"],
        },
    },
    {
        "name": "gigalean_hybrid_search",
        "description": "Chat 1.2 Stage 1 hybrid retrieval: search declarations (Mathlib-first, plus CSLib auto-boost in CS/verification domains or cslib projects, public-only by default), repository modules, and formalized papers in one call, partitioning declaration hits into directly_callable (is_foundation_core=true) vs external_reference.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Theorem topic, identifier, or mathematical query."},
                "domain": {"type": "string"},
                "repo": {"type": "string"},
                "verified_only": {"type": "boolean", "default": False},
                "prefer_mathlib": {"type": "boolean", "default": True},
                "prefer_cslib": {"type": "boolean", "description": "Optional override to include leanprover/cslib in directly_callable foundation hits; omit for auto-detection."},
                "lake_manifest": {"type": "string", "description": "Optional inline lake-manifest.json JSON string (max 256 KiB) to detect cslib dependencies."},
                "exclude_private": {"type": "boolean", "default": True},
                "sorry_free": {"type": "boolean", "default": True, "description": "Default true: exclude declarations and modules containing sorry/admit/sorryAx. Pass false to include them."},
                "t0_only": {"type": "boolean", "default": False, "description": "If true, return only T0 kernel-verified declarations and modules."},
                "lean_version": {"type": "string"},
                "commit_sha": {"type": "string"},
                "snapshot_id": {"type": "string"},
                "include_upstream": {"type": "boolean", "default": False},
                "include_compiled": {"type": "boolean", "default": True, "description": "Also search local compiled .olean elaborated types when indexed."},
                "deduplicate": {"type": "boolean", "default": True, "description": "Collapse identical cross-repo/mirror declaration copies while preserving canonical provenance and also_in."},
                "limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 100},
                "paper_limit": {"type": "integer", "default": 6, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
    },
    {
        "name": "gigalean_subgoal_retrieve",
        "description": "v10 P1 mid-proof retrieval: extract up to 4 (max 16) missing-lemma queries from a failed Lean proof, compiler diagnostic, and stuck goal statement, then run a single-RTT foundation-first (Mathlib + auto-detected CSLib) sorry-free batched lookup partitioned into directly_callable vs external_reference hits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal_statement": {"type": "string", "default": "", "description": "Theorem/subgoal statement being proved."},
                "diagnostic": {"type": "string", "default": "", "description": "Lean 4 compiler diagnostic or extracted stuck goal (including ⊢ lines)."},
                "failed_code": {"type": "string", "default": "", "description": "Failed Lean proof attempt whose attempted qualified names guide retrieval."},
                "queries": {"type": "array", "items": {"type": "string"}, "maxItems": 16, "description": "Optional explicit extra queries to include before diagnostic extraction."},
                "max_queries": {"type": "integer", "default": 4, "minimum": 1, "maximum": 16},
                "repo": {"type": "string"},
                "domain": {"type": "string"},
                "kind": {"type": "string", "enum": ["theorem", "lemma", "def", "abbrev", "structure", "class", "inductive", "axiom", "opaque", "instance"]},
                "prefer_mathlib": {"type": "boolean", "default": True},
                "prefer_cslib": {"type": "boolean", "description": "Optional override to boost leanprover/cslib into directly_callable; omit for auto-detection from domain, lake_manifest, or Cslib imports."},
                "lake_manifest": {"type": "string", "description": "Optional inline lake-manifest.json JSON string (max 256 KiB) to detect cslib dependencies."},
                "exclude_private": {"type": "boolean", "default": True},
                "sorry_free": {"type": "boolean", "default": True},
                "t0_only": {"type": "boolean", "default": False, "description": "If true, return only T0 kernel-verified declarations."},
                "lean_version": {"type": "string"},
                "commit_sha": {"type": "string"},
                "snapshot_id": {"type": "string"},
                "include_upstream": {"type": "boolean", "default": False},
                "include_compiled": {"type": "boolean", "default": True, "description": "Also search local compiled .olean elaborated types when indexed."},
                "deduplicate": {"type": "boolean", "default": True, "description": "Collapse identical cross-repo/mirror declaration copies while preserving canonical provenance and also_in."},
                "limit_per_query": {"type": "integer", "default": 4, "minimum": 1, "maximum": 50},
                "merged_limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "name": "gigalean_vbm_register",
        "description": "Layer 3 VBM (Verified Block Model): persist a Lean-verified synthesis block pinned to exact upstream (repo, path, pinned_sha) dependencies and lean_toolchain. Note: the hosted registry is a convenience mirror; keep authoritative proof state locally.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "statement_title": {"type": "string"},
                "lean_statement": {"type": "string"},
                "domain": {"type": "string"},
                "lean_toolchain": {"type": "string", "default": DEFAULT_LEAN_TOOLCHAIN},
                "lean_commit": {"type": "string", "default": ""},
                "dependencies": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "repo": {"type": "string"},
                            "path": {"type": "string"},
                            "pinned_sha": {"type": "string"},
                        },
                        "required": ["repo", "path", "pinned_sha"],
                    },
                },
                "proof_notes": {"type": "string", "default": ""},
                "megatheorem_free": {"type": "boolean", "default": True},
                "cone_sha256": {"type": "string", "description": "Optional Merkle dependency cone SHA-256 for opt-in T0 corpus receipt write-back."},
                "t0_receipt": {"type": "object", "description": "Optional Ed25519-signed T0 receipt validated fail-closed before writing to corpus receipts DB."},
            },
            "required": ["statement_title", "lean_statement", "domain", "dependencies"],
        },
    },
    {
        "name": "gigalean_vbm_audit",
        "description": "Layer 3 VBM (Verified Block Model): audit verified blocks against api/changes.json upstream SHA & toolchain deltas and optionally retract stale derivation chains.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "retract": {"type": "boolean", "default": False, "description": "If true, atomically retract affected blocks and downstream dependents."},
            },
        },
    },
    {
        "name": "gigalean_vbm_audit_toolchain",
        "description": "Layer 3 VBM toolchain drift audit: treat a Lean toolchain upgrade as an upstream change, identify ACTIVE blocks pinned to another toolchain, and optionally cascade-retract them.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_toolchain": {"type": "string", "default": DEFAULT_LEAN_TOOLCHAIN, "description": "Target Lean toolchain (e.g. 'leanprover/lean4:v4.37.1')."},
                "retract": {"type": "boolean", "default": False, "description": "If true (requires write key), cascade-retract mismatched blocks and dependents."},
            },
        },
    },
    {
        "name": "gigalean_vbm_export_bundle",
        "description": "Export active hosted VBM blocks as a portable, version-controllable local Lean 4 repository bundle (lean-toolchain, lakefile.toml, Blocks/*.lean, vbm_manifest.json, recheck_local.sh) for local-first authoritative storage and offline recheck.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "block_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional subset of block IDs to export."},
                "include_retracted": {"type": "boolean", "default": False},
                "target_toolchain": {"type": "string", "description": "Optional toolchain filter (e.g. 'leanprover/lean4:v4.37.1')."},
            },
        },
    },
    {
        "name": "gigalean_vbm_get_block",
        "description": "Read-only Layer 3 VBM lookup: return a verified block's T0 cryptographic receipt and minimal pinned dependency slice for local -t0 verification.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "block_id": {"type": "string", "description": "VBM block identifier (e.g. 'vbm:0123456789')."},
            },
            "required": ["block_id"],
        },
    },
    {
        "name": "gigalean_leaderboard",
        "description": "Query the Missing Lemma & @[megatheorem] Leaderboard highlighting the highest-impact sorrys, PaperLib @[megatheorem] axioms, and blueprint axioms ranked by downstream fan-out for autonomous proving fleets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["megatheorem", "sorry", "axiom"], "description": "Optional target kind filter."},
                "domain": {"type": "string", "description": "Optional canonical domain slug (e.g. 'number-theory', 'algebraic-geometry')."},
                "repo": {"type": "string", "description": "Optional owner/repo filter (e.g. 'google-deepmind/formal-papers', 'ImperialCollegeLondon/FLT')."},
                "query": {"type": "string", "description": "Optional text filter across declaration name, type signature, path, and doc."},
                "sort": {"type": "string", "enum": ["impact", "fanout", "refs", "shortest"], "default": "impact"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
    },
    {
        "name": "gigalean_submit_proof",
        "description": "Submit a new Lean 4 proof snippet or formal repository to the MIT CBA GigaLean intake queue with static axiom/sorry audit and formalization.yaml generation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["proof_snippet", "repository"], "default": "proof_snippet"},
                "title": {"type": "string"},
                "author": {"type": "string"},
                "affiliation": {"type": "string", "default": ""},
                "domain": {"type": "string", "default": "formalized-papers-general"},
                "proof_assistant": {"type": "string", "default": "lean4"},
                "lean_toolchain": {"type": "string", "default": DEFAULT_LEAN_TOOLCHAIN},
                "paper_id": {"type": "string"},
                "repo_url": {"type": "string"},
                "commit_sha": {"type": "string"},
                "lean_code": {"type": "string"},
                "notes": {"type": "string", "default": ""},
                "license": {"type": "string", "default": "MIT"},
            },
            "required": ["title", "author"],
        },
    },
    {
        "name": "gigalean_search_researchers",
        "description": "Search GigaLean researcher profiles (@handle) by name, handle, affiliation, repo, or arXiv paper ID, ranked by formal Lean 4 files, declarations, repos, or followers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": "", "description": "Optional search string across handle, display name, affiliation, bio, repos, and connected accounts."},
                "entity_type": {"type": "string", "enum": ["researcher", "lab", "org"], "description": "Optional filter by entity type."},
                "claimed_only": {"type": "boolean", "default": False},
                "sort": {"type": "string", "enum": ["files", "decls", "repos", "followers", "papers", "recent"], "default": "files"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
    },
    {
        "name": "gigalean_get_researcher",
        "description": "Fetch a researcher's full GigaLean profile (@handle) including connected services (GitHub, ORCID, alphaXiv, OpenAlex, Scholar), attributed Lean 4 repositories, formalized papers, and follower/following graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "handle": {"type": "string", "description": "Researcher handle (with or without leading @, e.g. 'markus-j-buehler', 'ricfulop', 'kbuzzard')."},
            },
            "required": ["handle"],
        },
    },
    {
        "name": "gigalean_lean_to_english",
        "description": "Deterministic zero-LLM Lean 4 -> English mathematical statement reader (EST scientific English or STE separate sentences, adapted from Robin Miller's FVLT Apache-2.0 reader). Pass raw Lean `source` OR a SHA-pinned GigaLean (`repo`, `path`) to translate theorems, lemmas, defs, abbrevs, axioms, or @[megatheorem]s without hallucination. Set `include_spec_audit=true` to attach statement-specification alignment checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Raw Lean 4 declaration or proposition to translate (optional when repo+path are supplied)."},
                "repo": {"type": "string", "description": "Optional GigaLean owner/repo to translate sliced declarations from (use with path)."},
                "path": {"type": "string", "description": "Optional .lean file path inside repo."},
                "declaration": {"type": "string", "description": "Optional declaration name filter when translating a repo file."},
                "register": {"type": "string", "enum": ["est", "ste"], "default": "est", "description": "est = flowing scientific English; ste = short separate sentences."},
                "mode": {"type": "string", "enum": ["declaration", "proposition"], "default": "declaration", "description": "declaration (auto-parse theorem/lemma/def/axiom) or proposition only."},
                "include_spec_audit": {"type": "boolean", "default": False, "description": "If true, also attach deterministic statement-specification alignment findings."},
                "informal_statement": {"type": "string", "description": "Optional informal claim to cross-check against the formal statement when include_spec_audit=true."},
                "max_decls": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
        },
    },
    {
        "name": "gigalean_spec_audit",
        "description": "Statement–Specification Alignment Auditor: augments the English reader with deterministic formal-vs-informal trap detection (Nat truncated subtraction, unchecked division by zero, vacuous/contradictory hypotheses, trivial conclusions, unused binders, opaque custom predicates), informal-vs-formal cross-checks, and optional turbo-lean spec-card/falsify witnesses.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Lean 4 declaration or proposition to audit."},
                "informal_statement": {"type": "string", "description": "Optional informal mathematical/program claim to cross-check against the formal statement."},
                "register": {"type": "string", "enum": ["est", "ste"], "default": "est"},
                "mode": {"type": "string", "enum": ["declaration", "proposition"], "default": "declaration"},
                "run_turbo_lean": {"type": "boolean", "default": False, "description": "Also invoke turbo-lean spec-card if installed."},
                "run_falsify": {"type": "boolean", "default": False, "description": "Also invoke turbo-lean falsify counterexample search if installed."},
            },
            "required": ["source"],
        },
    },
    {
        "name": "gigalean_t0_coverage",
        "description": "Return live corpus-wide T0 kernel verification coverage: file-weighted, repo-weighted, and query-weighted T0%, deduplication amplification, lane breakdown, and transitive-T3 audit breakdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "top_pools": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
    {
        "name": "gigalean_t0_receipt",
        "description": "Fetch a cryptographic T0 kernel verification receipt by cone_sha256 or by pinned (repo, path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cone_sha256": {"type": "string", "description": "64-hex Merkle dependency cone SHA-256."},
                "repo": {"type": "string", "description": "Repository full name (owner/repo) when looking up by file."},
                "path": {"type": "string", "description": "Relative file path inside the repository."},
            },
        },
    },
    {
        "name": "gigalean_get_submission",
        "description": "Check the status, static audit, and T0 verification state of a submitted proof or repository by submission_id (sub-...).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "submission_id": {"type": "string", "description": "Submission identifier returned by gigalean_submit_proof (e.g. 'sub-0123456789ab')."},
            },
            "required": ["submission_id"],
        },
    },
    {
        "name": "gigalean_submission_receipt",
        "description": "Fetch the cryptographic T0 verification receipt (axiom check, kernel replay metadata, and signature) for a completed proof submission.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "submission_id": {"type": "string", "description": "Submission identifier (e.g. 'sub-0123456789ab')."},
            },
            "required": ["submission_id"],
        },
    },
    {
        "name": "gigalean_verifier_status",
        "description": "Return live status of GigaLean's T0 Lean 4 verifier daemon: online state, pinned Lean toolchain, bwrap sandbox status, turbo-lean version, and queue heartbeat.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gigalean_t3_summary",
        "description": "Return corpus-wide Transitive-T3 static audit summary: dependency-cone clean vs sorry/axiom counts, T0-eligible file counts, and top Lean toolchain / Mathlib base pools.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "top_pools": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
    {
        "name": "gigalean_t3_repo",
        "description": "Inspect the Transitive-T3 static audit report for a specific tracked repository, optionally including per-file transitive status and T0 eligibility.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository full name (owner/repo)."},
                "include_files": {"type": "boolean", "default": False, "description": "If true, include per-file T3 status rows."},
                "t3_status": {"type": "string", "description": "Optional filter on per-file T3 status (e.g. 't3_clean', 't3_sorry', 't3_axiom')."},
                "t0_eligible": {"type": "boolean", "description": "Optional filter for files eligible for T0 kernel replay."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
            },
            "required": ["repo"],
        },
    },
    {
        "name": "gigalean_t3_file",
        "description": "Inspect the Transitive-T3 static audit record (transitive sorry/axiom status, cone_sha256, and T0 eligibility) for one pinned (repo, path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository full name (owner/repo)."},
                "path": {"type": "string", "description": "Relative file path inside the repository."},
            },
            "required": ["repo", "path"],
        },
    },
    {
        "name": "gigalean_audit_lean",
        "description": "Run a fast deterministic static audit on a raw Lean 4 snippet: detects sorry/admit/sorryAx, unproved axioms, @[megatheorem] annotations, imports, and declarations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lean_code": {"type": "string", "description": "Raw Lean 4 source code to audit."},
            },
            "required": ["lean_code"],
        },
    },
    {
        "name": "gigalean_vbm_list_blocks",
        "description": "Layer 3 VBM (Verified Block Model): list or search registered verified blocks by keyword, domain, status, lean_toolchain, or name-invariant structural_query (alpha-normalized Lean statement). Note: the hosted registry is a convenience cache; keep authoritative proof state locally.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional keyword filter across block_id, statement, lean_code, and domain."},
                "domain": {"type": "string", "description": "Optional domain slug filter."},
                "status": {"type": "string", "enum": ["ACTIVE", "RETRACTED"], "description": "Optional block status filter."},
                "lean_toolchain": {"type": "string", "description": "Optional Lean toolchain filter (e.g. 'leanprover/lean4:v4.37.1')."},
                "structural_query": {"type": "string", "description": "Optional Lean 4 statement matched name-invariantly (declaration name and bound variables normalized)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
    },
]

MCP_RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "gigalean://llms.txt",
        "name": "GigaLean llms.txt",
        "description": "Single-fetch agent orientation manifest with live corpus totals and domain links.",
        "mimeType": "text/markdown",
    },
    {
        "uri": "gigalean://api/summary.json",
        "name": "GigaLean Summary JSON",
        "description": "Exact live counts, tier distribution, and deltas from the latest 6-hourly sync.",
        "mimeType": "application/json",
    },
    {
        "uri": "gigalean://api/leaderboard.json",
        "name": "GigaLean Missing Lemma & Megatheorem Leaderboard",
        "description": "Ranked high-impact sorrys, PaperLib @[megatheorem] axioms, and blueprint axioms with pinned SHAs and downstream fan-out.",
        "mimeType": "application/json",
    },
    {
        "uri": "gigalean://api/openapi.json",
        "name": "GigaLean OpenAPI 3.1 Specification",
        "description": "Machine-readable OpenAPI 3.1.0 schema covering every live REST and MCP endpoint.",
        "mimeType": "application/json",
    },
    {
        "uri": "gigalean://api/t0-coverage.json",
        "name": "GigaLean Live T0 Verification Coverage",
        "description": "Live corpus-wide T0 kernel verification coverage, deduplication amplification, and transitive-T3 audit breakdown.",
        "mimeType": "application/json",
    },
    {
        "uri": "gigalean://skills/gigalean/SKILL.md",
        "name": "GigaLean Agent Skill (OpenResearch / Lean 4)",
        "description": "Portable SKILL.md teaching research & proving agents how to chain GigaLean with OpenResearch and Lean 4.",
        "mimeType": "text/markdown",
    },
]


class GigaLeanMCPCore:
    """Shared JSON-RPC 2.0 MCP & tool dispatcher backed by GigaLeanRLMEnv + CLMVerifiedStore."""

    def __init__(self, repo_root: Path | str, *, mirror_root: Path | str | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.env = GigaLeanRLMEnv(self.repo_root, mirror_root=mirror_root)
        self.loogle = self.env.loogle
        self.leaderboard = GigaLeanLeaderboard(self.repo_root)
        self.profiles = GigaLeanProfileStore(self.repo_root)
        vbm_env = os.environ.get("GIGALEAN_VBM_DB", "").strip()
        vbm_path = Path(vbm_env).resolve() if vbm_env else (self.repo_root / ".cache" / "clm_store.json")
        self.clm = CLMVerifiedStore(vbm_path)

    def get_vbm_block(self, block_id: str) -> dict[str, Any] | None:
        """Return a VBM block with its T0 receipt and minimal dependency slice bound to the active snapshot."""
        handle = self.env.snapshots.get_active()

        def _resolve_dep(dep_repo: str, dep_path: str, pinned_sha: str | None = None) -> dict[str, Any]:
            return {
                "active_commit_sha": handle.commit_sha_for(dep_repo),
                "lean_toolchain": handle.toolchain_for(dep_repo),
            }

        return self.clm.get_block_with_receipt(
            block_id,
            snapshot_id=handle.snapshot_id,
            resolve_dep=_resolve_dep,
        )

    def authorize_researcher_write(
        self,
        api_key: str | None = None,
        auth_token: str | None = None,
    ) -> tuple[bool, str | None]:
        """Authorize proof submission or VBM block registration.

        Accepts either a configured server write key (`GIGALEAN_WRITE_API_KEYS`)
        or a claimed GigaLean researcher credential (active owner session token
        via `Authorization: Bearer` or researcher `glk_` login key via `X-GigaLean-Key`).
        Returns `(authorized, authenticated_handle)`.
        """
        if not write_auth_enforced():
            handle = self.profiles.authenticate_credential(auth_token) or self.profiles.authenticate_credential(api_key)
            return True, handle
        for cred in (api_key, auth_token):
            if verify_write_key(cred):
                handle = (
                    self.profiles.authenticate_credential(auth_token)
                    if auth_token and auth_token != cred
                    else None
                )
                return True, handle
        for cred in (auth_token, api_key):
            handle = self.profiles.authenticate_credential(cred)
            if handle:
                return True, handle
        return False, None

    def _record_mcp_decl_serve(self, name: str, out: Any) -> None:
        """Record served declarations for MCP declaration-retrieval tool calls (best-effort, non-throwing)."""
        if not isinstance(out, dict):
            return
        if out.get("ok") is False:
            return
        endpoint: str | None = None
        total = local_n = elab_n = up_n = 0
        if name in ("gigalean_type_search", "gigalean_loogle"):
            endpoint = "typesearch"
            total, local_n, elab_n, up_n = count_served_declarations_from_hits(out.get("hits"))
        elif name in ("gigalean_type_search_batch", "gigalean_loogle_batch"):
            endpoint = "typesearch_batch"
            total, local_n, elab_n, up_n = count_served_declarations_from_hits(out.get("merged_hits"))
        elif name == "gigalean_hybrid_search":
            endpoint = "hybrid_search"
            total, local_n, elab_n, up_n = count_served_declarations_from_hits(out.get("declarations"))
        elif name == "gigalean_subgoal_retrieve":
            endpoint = "subgoal_retrieve"
            total, local_n, elab_n, up_n = count_served_declarations_from_hits(out.get("merged_hits"))
        elif name == "gigalean_get_decl":
            if out.get("ok") is True and out.get("name"):
                endpoint = "get_decl"
                total = 1
                if out.get("elaborated_type"):
                    elab_n = 1
                else:
                    local_n = 1
        elif name == "gigalean_read_decls":
            decls = out.get("declarations")
            if isinstance(decls, list) and decls:
                endpoint = "read_decls"
                total, local_n, elab_n, up_n = count_served_declarations_from_hits(decls)
        elif name == "gigalean_get_decls_batch":
            if out.get("ok") is True:
                endpoint = "decls_batch"
                results = out.get("results")
                if isinstance(results, list):
                    found_decls = [
                        r.get("declaration")
                        for r in results
                        if isinstance(r, dict) and r.get("found") and isinstance(r.get("declaration"), dict)
                    ]
                    total, local_n, elab_n, up_n = count_served_declarations_from_hits(found_decls)
                    if total == 0:
                        total = int(out.get("found") or 0)
                        local_n = total
                else:
                    total = int(out.get("found") or 0)
                    local_n = total

        if endpoint and total > 0:
            try:
                record_declarations_served(
                    resolve_analytics_db_path(self.repo_root),
                    endpoint=endpoint,
                    channel="mcp",
                    declarations_served=total,
                    local_decls=local_n,
                    elaborated_decls=elab_n,
                    upstream_decls=up_n,
                )
            except Exception:
                pass

    def call_tool(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        api_key: str = "",
        auth_token: str = "",
        timing_out: dict[str, float] | None = None,
        _record_serves: bool = True,
    ) -> Any:
        out = self._dispatch_tool(
            name,
            args,
            api_key=api_key,
            auth_token=auth_token,
            timing_out=timing_out,
        )
        if _record_serves:
            self._record_mcp_decl_serve(name, out)
        return out

    def _dispatch_tool(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        api_key: str = "",
        auth_token: str = "",
        timing_out: dict[str, float] | None = None,
    ) -> Any:
        args = args or {}
        if name == "gigalean_stats":
            return self.env.stats()
        if name == "gigalean_search":
            return self.env.search(
                str(args["query"]),
                domain=args.get("domain"),
                repo=args.get("repo"),
                assistant=args.get("assistant"),
                tier=args.get("tier"),
                trust_level=args.get("trust_level"),
                verified_only=bool(args.get("verified_only", False)),
                exclude_flagged=bool(args.get("exclude_flagged", False)),
                sorry_free=bool(args.get("sorry_free", True)),
                t0_only=bool(args.get("t0_only", False)),
                lean_version=args.get("lean_version"),
                commit_sha=args.get("commit_sha"),
                limit=int(args.get("limit", 20)),
                timing_out=timing_out,
            )
        if name == "gigalean_search_papers":
            return self.env.papers(
                str(args.get("query", "")),
                domain=args.get("domain"),
                limit=int(args.get("limit", 20)),
                timing_out=timing_out,
            )
        if name == "gigalean_get_decl":
            return self.env.get_decl(args.get("decl_id", ""), timing_out=timing_out)
        if name == "gigalean_read_decls":
            size = args.get("max_decls", 200)
            if type(size) is not int or not 1 <= size <= 1000:
                return read_error("invalid_page_size")
            after_id = args.get("after_id")
            if after_id is not None and type(after_id) is not int:
                return read_error("invalid_cursor")
            return self.env.read_decls(
                str(args["repo"]),
                str(args["path"]),
                cursor=args.get("cursor"),
                after_id=after_id,
                max_decls=size,
            )
        if name == "gigalean_get_decls_batch":
            try:
                res = self.loogle.batch_lookup_decls(
                    list(args.get("items") or []),
                    snapshot_id=args.get("snapshot_id"),
                    exclude_private=bool(args.get("exclude_private", False)),
                )
                if timing_out is not None and "db_ms" in res:
                    timing_out["db_ms"] = float(res["db_ms"])
                return res
            except StaleSnapshotError:
                return read_error("stale_snapshot")
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if name == "gigalean_imports":
            return self.env.imports(str(args["repo"]), str(args["path"]))
        if name == "gigalean_megatheorems":
            return self.env.megatheorems(str(args["repo"]), str(args["path"]))
        if name == "gigalean_domains":
            return self.env.domains()
        if name == "gigalean_repos":
            return self.env.repos(
                tier=args.get("tier"),
                domain=args.get("domain"),
                assistant=args.get("assistant"),
                trust_level=args.get("trust_level"),
                verified_only=bool(args.get("verified_only", False)),
                exclude_flagged=bool(args.get("exclude_flagged", False)),
                sorry_free=bool(args.get("sorry_free", False)),
                t0_only=bool(args.get("t0_only", False)),
                max_sorry_ratio=float(args["max_sorry_ratio"]) if args.get("max_sorry_ratio") is not None else None,
            )
        if name in ("gigalean_type_search", "gigalean_loogle"):
            inc = args.get("include_upstream")
            if inc is None:
                inc = args.get("include_loogle", True)
            try:
                return self.env.type_search(
                    str(args["query"]),
                    repo=args.get("repo"),
                    domain=args.get("domain"),
                    kind=args.get("kind"),
                    exclude_private=bool(args.get("exclude_private", False)),
                    prefer_mathlib=bool(args.get("prefer_mathlib", False)),
                    prefer_cslib=parse_optional_bool(args.get("prefer_cslib")),
                    lake_manifest=args.get("lake_manifest"),
                    sorry_free=bool(args.get("sorry_free", True)),
                    t0_only=bool(args.get("t0_only", False)),
                    lean_version=args.get("lean_version"),
                    commit_sha=args.get("commit_sha"),
                    snapshot_id=args.get("snapshot_id"),
                    include_upstream=bool(inc),
                    include_compiled=bool(args.get("include_compiled", True)),
                    deduplicate=bool(args.get("deduplicate", True)),
                    limit=int(args.get("limit", 20)),
                    timing_out=timing_out,
                )
            except StaleSnapshotError as exc:
                return {**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if name in ("gigalean_type_search_batch", "gigalean_loogle_batch"):
            inc = args.get("include_upstream")
            if inc is None:
                inc = args.get("include_loogle", False)
            try:
                return self.env.type_search_batch(
                    list(args.get("queries") or []),
                    repo=args.get("repo"),
                    domain=args.get("domain"),
                    kind=args.get("kind"),
                    exclude_private=bool(args.get("exclude_private", True)),
                    prefer_mathlib=bool(args.get("prefer_mathlib", True)),
                    prefer_cslib=parse_optional_bool(args.get("prefer_cslib")),
                    lake_manifest=args.get("lake_manifest"),
                    sorry_free=bool(args.get("sorry_free", True)),
                    t0_only=bool(args.get("t0_only", False)),
                    lean_version=args.get("lean_version"),
                    commit_sha=args.get("commit_sha"),
                    snapshot_id=args.get("snapshot_id"),
                    include_upstream=bool(inc),
                    include_compiled=bool(args.get("include_compiled", True)),
                    deduplicate=bool(args.get("deduplicate", True)),
                    limit_per_query=int(args.get("limit_per_query", 6)),
                    merged_limit=int(args.get("merged_limit", 12)),
                    timing_out=timing_out,
                )
            except StaleSnapshotError as exc:
                return {**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if name == "gigalean_hybrid_search":
            try:
                return self.env.hybrid_search(
                    str(args["query"]),
                    domain=args.get("domain"),
                    repo=args.get("repo"),
                    verified_only=bool(args.get("verified_only", False)),
                    prefer_mathlib=bool(args.get("prefer_mathlib", True)),
                    prefer_cslib=parse_optional_bool(args.get("prefer_cslib")),
                    lake_manifest=args.get("lake_manifest"),
                    exclude_private=bool(args.get("exclude_private", True)),
                    sorry_free=bool(args.get("sorry_free", True)),
                    t0_only=bool(args.get("t0_only", False)),
                    lean_version=args.get("lean_version"),
                    commit_sha=args.get("commit_sha"),
                    snapshot_id=args.get("snapshot_id"),
                    include_upstream=bool(args.get("include_upstream", False)),
                    include_compiled=bool(args.get("include_compiled", True)),
                    deduplicate=bool(args.get("deduplicate", True)),
                    limit=int(args.get("limit", 12)),
                    paper_limit=int(args.get("paper_limit", 6)),
                    timing_out=timing_out,
                )
            except StaleSnapshotError as exc:
                return {**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if name == "gigalean_subgoal_retrieve":
            try:
                return self.env.subgoal_retrieve(
                    goal_statement=str(args.get("goal_statement") or ""),
                    diagnostic=str(args.get("diagnostic") or ""),
                    failed_code=str(args.get("failed_code") or ""),
                    queries=list(args.get("queries") or []) or None,
                    max_queries=int(args.get("max_queries", 4)),
                    repo=args.get("repo"),
                    domain=args.get("domain"),
                    kind=args.get("kind"),
                    prefer_mathlib=bool(args.get("prefer_mathlib", True)),
                    prefer_cslib=parse_optional_bool(args.get("prefer_cslib")),
                    lake_manifest=args.get("lake_manifest"),
                    exclude_private=bool(args.get("exclude_private", True)),
                    sorry_free=bool(args.get("sorry_free", True)),
                    t0_only=bool(args.get("t0_only", False)),
                    lean_version=args.get("lean_version"),
                    commit_sha=args.get("commit_sha"),
                    snapshot_id=args.get("snapshot_id"),
                    include_upstream=bool(args.get("include_upstream", False)),
                    include_compiled=bool(args.get("include_compiled", True)),
                    deduplicate=bool(args.get("deduplicate", True)),
                    limit_per_query=int(args.get("limit_per_query", 4)),
                    merged_limit=int(args.get("merged_limit", 8)),
                    timing_out=timing_out,
                )
            except StaleSnapshotError as exc:
                return {**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if name == "gigalean_t0_coverage":
            from .analytics import resolve_analytics_db_path
            from .t0_corpus import query_t0_coverage, resolve_t0_receipts_db_path
            from .t3_audit import resolve_t3_db_path

            t3_p = resolve_t3_db_path(self.repo_root)
            t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
            return query_t0_coverage(
                t3_p,
                t0_p,
                analytics_db_path=resolve_analytics_db_path(self.repo_root),
                top_pools=int(args.get("top_pools", 20)),
            )
        if name == "gigalean_t0_receipt":
            from .t0_corpus import query_cone_receipt, query_file_t0, resolve_t0_receipts_db_path
            from .t3_audit import resolve_t3_db_path

            t3_p = resolve_t3_db_path(self.repo_root)
            t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
            cone_q = str(args.get("cone_sha256") or args.get("cone") or "").strip()
            if cone_q:
                rec = query_cone_receipt(t0_p, cone_q)
                return rec if rec is not None else {"ok": False, "error": "not_found", "cone_sha256": cone_q}
            r_q = str(args.get("repo") or "").strip()
            p_q = str(args.get("path") or "").strip()
            if r_q and p_q:
                rec = query_file_t0(t3_p, t0_p, r_q, p_q)
                return rec if rec is not None else {"ok": False, "error": "not_found", "repo": r_q, "path": p_q}
            return {"ok": False, "error": "Provide either cone_sha256 or both repo and path"}
        if name in ("gigalean_vbm_register", "gigalean_clm_register"):
            auth_ok, _auth_handle = self.authorize_researcher_write(api_key, auth_token)
            if not auth_ok:
                return {
                    "ok": False,
                    "error": "Unauthorized: valid X-GigaLean-Key or signed-in GigaLean researcher session required for VBM writes.",
                }
            title = str(args["statement_title"])
            lean_stmt = str(args["lean_statement"])
            block_id = str(args.get("block_id") or f"vbm:{abs(hash((title, lean_stmt))) % 10**10:010d}")
            lean_tc = str(args.get("lean_toolchain") or DEFAULT_LEAN_TOOLCHAIN)
            lean_commit = str(args.get("lean_commit") or "")
            spec_audit = audit_statement_alignment(lean_stmt, informal_statement=title, run_turbo_lean=False)
            reg_out = self.clm.register_block(
                block_id=block_id,
                statement=title,
                lean_code=lean_stmt,
                deps=list(args["dependencies"]),
                lean_toolchain=lean_tc,
                lean_commit=lean_commit,
                domain=str(args.get("domain") or "").strip(),
                spec_audit={
                    "alignment_status": spec_audit.get("alignment_status"),
                    "severity_counts": spec_audit.get("severity_counts"),
                    "findings": spec_audit.get("findings"),
                },
            )
            wb_rcpt = args.get("t0_receipt") if isinstance(args.get("t0_receipt"), dict) else None
            if wb_rcpt is not None:
                from .t0_corpus import resolve_t0_receipts_db_path
                from .t0_replay import writeback_t0_receipt_for_vbm
                from .t0_verifier import resolve_t0_state_dir
                from .t3_audit import resolve_t3_db_path

                t3_p = resolve_t3_db_path(self.repo_root)
                t0_p = resolve_t0_receipts_db_path(self.repo_root, t3_db_path=t3_p)
                st_p = resolve_t0_state_dir(self.repo_root)
                deps_list = list(args["dependencies"])
                first_dep = deps_list[0] if deps_list and isinstance(deps_list[0], dict) else {}
                trusted_pubs_raw = os.environ.get("GIGALEAN_T0_TRUSTED_PUBKEYS", "").strip()
                trusted_pubs = {p.strip() for p in trusted_pubs_raw.split(",") if p.strip()} if trusted_pubs_raw else None
                wb_res = writeback_t0_receipt_for_vbm(
                    t0_db_path=t0_p,
                    t3_db_path=t3_p,
                    state_dir=st_p,
                    cone_sha256=str(args.get("cone_sha256") or "") or None,
                    repo=str(args.get("repo") or first_dep.get("repo") or ""),
                    path=str(args.get("path") or first_dep.get("path") or ""),
                    head_sha=str(args.get("head_sha") or lean_commit or first_dep.get("pinned_sha") or ""),
                    lean_toolchain=lean_tc,
                    t0_receipt=wb_rcpt,
                    trusted_pubkeys=trusted_pubs,
                    replay_socket=(os.environ.get("GIGALEAN_T0_REPLAY_SOCKET") or "").strip() or None,
                    lane="vbm_writeback",
                )
                if isinstance(reg_out, dict):
                    reg_out = {**reg_out, "t0_writeback": wb_res}
            return reg_out
        if name in ("gigalean_vbm_audit", "gigalean_clm_audit"):
            if args.get("retract") and not (verify_write_key(api_key) or verify_write_key(auth_token)):
                return {"ok": False, "error": "Unauthorized: valid X-GigaLean-Key header required for VBM retraction."}
            changes_path = self.repo_root / "api" / "changes.json"
            affected = self.clm.audit_upstream_changes(changes_path)
            if args.get("retract") and affected.get("impacted_blocks"):
                seeds = [(b["dep_repo"], b["dep_path"]) for b in affected["impacted_blocks"]]
                seed_ids = sorted({b["block_id"] for b in affected["impacted_blocks"]})
                retracted = self.clm.retract_affected(
                    seeds, reason="Upstream SHA or toolchain changed in api/changes.json", seed_block_ids=seed_ids
                )
                return {"affected": affected, "retracted": retracted, "stats": self.clm.stats()}
            return {"affected": affected, "retracted": [], "stats": self.clm.stats()}
        if name == "gigalean_vbm_audit_toolchain":
            target_tc = str(args.get("target_toolchain") or DEFAULT_LEAN_TOOLCHAIN)
            if args.get("retract"):
                if not (verify_write_key(api_key) or verify_write_key(auth_token)):
                    return {"ok": False, "error": "Unauthorized: valid X-GigaLean-Key header required for VBM toolchain retraction."}
                res = self.clm.retract_on_toolchain_change(target_tc)
                return {**res, "stats": self.clm.stats()}
            return {"audit": self.clm.audit_toolchain_drift(target_tc), "retraction": None, "stats": self.clm.stats()}
        if name == "gigalean_vbm_export_bundle":
            return self.clm.export_local_bundle(
                block_ids=list(args.get("block_ids") or []) or None,
                include_retracted=bool(args.get("include_retracted", False)),
                target_toolchain=args.get("target_toolchain"),
            )
        if name == "gigalean_vbm_get_block":
            bid = str(args.get("block_id") or "").strip()
            if not bid:
                return {"ok": False, "error": "Missing block_id"}
            blk = self.get_vbm_block(bid)
            if blk is None:
                return {"ok": False, "error": "not_found", "block_id": bid}
            return blk
        if name == "gigalean_leaderboard":
            return self.leaderboard.query(
                kind=args.get("kind"),
                domain=args.get("domain"),
                repo=args.get("repo"),
                q=args.get("query") or args.get("q"),
                sort=str(args.get("sort", "impact")),
                limit=int(args.get("limit", 25)),
                offset=int(args.get("offset", 0)),
            )
        if name == "gigalean_submit_proof":
            auth_ok, auth_handle = self.authorize_researcher_write(api_key, auth_token)
            if not auth_ok:
                return {
                    "ok": False,
                    "error": "Unauthorized: valid X-GigaLean-Key or signed-in GigaLean researcher session required for proof submissions.",
                }
            ok, errors, record = save_submission(self.repo_root, args, submitted_by_handle=auth_handle)
            if not ok:
                return {"ok": False, "errors": errors, "submission": record}
            return {
                "ok": True,
                "submission": record,
                "formalization_yaml": render_formalization_yaml(record),
            }
        if name == "gigalean_search_researchers":
            return self.profiles.list_profiles(
                q=str(args.get("query") or args.get("q") or ""),
                entity_type=args.get("entity_type"),
                claimed_only=bool(args.get("claimed_only", False)),
                sort=str(args.get("sort", "files")),
                limit=int(args.get("limit", 25)),
                offset=int(args.get("offset", 0)),
            )
        if name == "gigalean_get_researcher":
            prof = self.profiles.get_profile(str(args["handle"]))
            if not prof:
                return {"found": False, "handle": str(args["handle"])}
            return {"found": True, "profile": prof}
        if name == "gigalean_lean_to_english":
            register = str(args.get("register") or "est")
            mode = str(args.get("mode") or "declaration")
            source = str(args.get("source") or "").strip()
            include_audit = bool(args.get("include_spec_audit", False))
            informal = args.get("informal_statement")
            if source:
                out = translate_lean(source, register=register, mode=mode)
                if include_audit:
                    out["spec_audit"] = audit_statement_alignment(
                        source,
                        informal_statement=str(informal) if informal else None,
                        register=register,
                        mode=mode,
                        run_turbo_lean=False,
                    )
                return out
            repo = str(args.get("repo") or "").strip()
            fpath = str(args.get("path") or "").strip()
            if repo and fpath:
                sliced = self.env.read_decls(repo, fpath)
                res = translate_declarations(
                    list(sliced.get("declarations") or []),
                    register=register,
                    declaration_filter=args.get("declaration"),
                    max_decls=int(args.get("max_decls") or 25),
                )
                res["repo"] = repo
                res["path"] = fpath
                res["head_sha"] = sliced.get("head_sha")
                res["blob_url"] = sliced.get("blob_url")
                return res
            return {
                "ok": False,
                "error": "Provide either 'source' (raw Lean 4 declaration/proposition) or both 'repo' and 'path'.",
            }
        if name == "gigalean_spec_audit":
            return audit_statement_alignment(
                str(args.get("source") or args.get("lean_code") or ""),
                informal_statement=args.get("informal_statement"),
                register=str(args.get("register") or "est"),
                mode=str(args.get("mode") or "declaration"),
                run_turbo_lean=bool(args.get("run_turbo_lean", False)),
                run_falsify=bool(args.get("run_falsify", False)),
            )
        if name == "gigalean_get_submission":
            sub_id = str(args.get("submission_id") or "").strip()
            if not sub_id:
                return {"ok": False, "error": "Missing submission_id"}
            rec = get_submission(self.repo_root, sub_id)
            if not rec:
                return {"ok": False, "error": "not_found", "submission_id": sub_id}
            return {"ok": True, "submission": rec}
        if name == "gigalean_submission_receipt":
            sub_id = str(args.get("submission_id") or "").strip()
            if not sub_id:
                return {"ok": False, "error": "Missing submission_id"}
            rcpt = get_submission_receipt(self.repo_root, sub_id)
            if not rcpt:
                return {"ok": False, "error": "not_found", "submission_id": sub_id}
            return {"ok": True, "submission_id": sub_id, "receipt": rcpt}
        if name == "gigalean_verifier_status":
            from .t0_verifier import read_verifier_status, resolve_t0_state_dir

            return read_verifier_status(resolve_t0_state_dir(self.repo_root))
        if name == "gigalean_t3_summary":
            from .t3_audit import query_t3_summary, resolve_t3_db_path

            top_pools = max(1, min(100, int(args.get("top_pools", 20))))
            return query_t3_summary(resolve_t3_db_path(self.repo_root), top_pools=top_pools)
        if name == "gigalean_t3_repo":
            from .t3_audit import query_repo_t3, resolve_t3_db_path

            repo_q = str(args.get("repo") or "").strip()
            if not repo_q:
                return {"ok": False, "error": "Missing repo"}
            t0_elig = args.get("t0_eligible")
            res = query_repo_t3(
                resolve_t3_db_path(self.repo_root),
                repo_q,
                include_files=bool(args.get("include_files", False)),
                t3_status=str(args.get("t3_status") or "").strip() or None,
                t0_eligible=bool(t0_elig) if t0_elig is not None else None,
                limit=max(1, min(500, int(args.get("limit", 100)))),
            )
            return res if res is not None else {"ok": False, "error": "not_found", "repo": repo_q}
        if name == "gigalean_t3_file":
            from .t3_audit import query_file_t3, resolve_t3_db_path

            repo_q = str(args.get("repo") or "").strip()
            path_q = str(args.get("path") or "").strip()
            if not repo_q or not path_q:
                return {"ok": False, "error": "Provide both repo and path"}
            res = query_file_t3(resolve_t3_db_path(self.repo_root), repo_q, path_q)
            return res if res is not None else {"ok": False, "error": "not_found", "repo": repo_q, "path": path_q}
        if name == "gigalean_audit_lean":
            return {"ok": True, "audit": audit_lean_code(str(args.get("lean_code") or ""))}
        if name == "gigalean_vbm_list_blocks":
            return self.clm.search_blocks(
                query=str(args.get("query") or args.get("q") or "").strip() or None,
                domain=str(args.get("domain") or "").strip() or None,
                status=str(args.get("status") or "").strip() or None,
                lean_toolchain=str(args.get("lean_toolchain") or "").strip() or None,
                structural_query=str(args.get("structural_query") or "").strip() or None,
                limit=max(1, min(100, int(args.get("limit", 50)))),
                offset=max(0, int(args.get("offset", 0))),
            )
        raise ValueError(f"Unknown tool: {name}")

    def read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "gigalean://api/t0-coverage.json":
            cov = self.call_tool("gigalean_t0_coverage", {"top_pools": 20})
            return {
                "uri": uri,
                "mimeType": "application/json",
                "text": json.dumps(cov, indent=2, ensure_ascii=False),
            }
        mapping = {
            "gigalean://llms.txt": (self.repo_root / "llms.txt", "text/markdown"),
            "gigalean://api/summary.json": (self.repo_root / "api" / "summary.json", "application/json"),
            "gigalean://api/leaderboard.json": (self.repo_root / "api" / "leaderboard.json", "application/json"),
            "gigalean://api/openapi.json": (self.repo_root / "api" / "openapi.json", "application/json"),
            "gigalean://skills/gigalean/SKILL.md": (self.repo_root / "skills" / "gigalean" / "SKILL.md", "text/markdown"),
        }
        if uri not in mapping:
            raise ValueError(f"Unknown resource URI: {uri}")
        path, mime = mapping[uri]
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return {"uri": uri, "mimeType": mime, "text": text}

    def handle_jsonrpc(
        self,
        req: dict[str, Any],
        *,
        api_key: str = "",
        auth_token: str = "",
        timing_out: dict[str, float] | None = None,
    ) -> dict[str, Any] | None:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        # Notifications have no id and expect no reply.
        if method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                negotiated = negotiate_mcp_protocol_version(params.get("protocolVersion"))
                result = {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": (
                        "MIT CBA GigaLean Directory (https://gigalean.org). Follow the v10 + Chat 1.2 Verify-mode loop: "
                        "(1) Run initial hybrid retrieval across declarations, repos, and papers with gigalean_hybrid_search "
                        "(prefer_mathlib=true, exclude_private=true, sorry_free=true; pass lake_manifest or domain for "
                        "auto-detected leanprover/cslib boosting and t0_only=true for cryptographic kernel receipts); "
                        "(2) issue up to 5 model-directed follow-up queries via gigalean_type_search_batch / gigalean_search / "
                        "gigalean_search_papers; (3) when a Lean proof attempt fails, run P1 mid-proof retrieval with "
                        "gigalean_subgoal_retrieve using the failed proof, Lean diagnostics, and extracted stuck goal "
                        "(up to 4 queries per repair round); (4) adaptively repair using directly_callable "
                        "(is_foundation_core=true: Mathlib 4 core + CSLib when active) lemmas first and treat external_reference "
                        "hits as blueprints. Inspect pinned headers with gigalean_get_decl or gigalean_read_decls, run "
                        "gigalean_spec_audit before trusting or submitting a theorem statement, check T0/T3 receipts via "
                        "gigalean_t0_coverage / gigalean_t0_receipt / gigalean_t3_* / gigalean_verifier_status, track "
                        "submissions with gigalean_get_submission / gigalean_submission_receipt, and treat the hosted "
                        "VBM registry (gigalean_vbm_*) as a convenience cache—keep authoritative proof state locally "
                        "and use gigalean_vbm_export_bundle / gigalean_vbm_audit_toolchain."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": MCP_TOOLS}
            elif method == "tools/call":
                tool_name = params.get("name")
                tool_args = params.get("arguments") or {}
                out = self.call_tool(tool_name, tool_args, api_key=api_key, auth_token=auth_token, timing_out=timing_out)
                result = {
                    "content": [{"type": "text", "text": json.dumps(out, indent=2, ensure_ascii=False)}],
                    "structuredContent": out if isinstance(out, dict) else {"items": out},
                    "isError": (
                        isinstance(out, dict)
                        and out.get("ok") is False
                        and ("alignment_status" not in out or bool(out.get("error")))
                    ),
                }
            elif method == "resources/list":
                result = {"resources": MCP_RESOURCES}
            elif method == "resources/read":
                res = self.read_resource(str(params.get("uri", "")))
                result = {"contents": [res]}
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc), "data": traceback.format_exc(limit=3)},
            }


def serve_stdio(core: GigaLeanMCPCore) -> None:
    """Run MCP JSON-RPC 2.0 over newline-delimited stdin/stdout."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = core.handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


READ_ROUTES = {
    "/api/v1/decl": "gigalean_get_decl",
    "/api/v1/decls": "gigalean_read_decls",
    "/api/v1/imports": "gigalean_imports",
    "/api/v1/megatheorems": "gigalean_megatheorems",
}


def read_request(
    core: GigaLeanMCPCore,
    path: str,
    query: dict[str, list[str]],
    *,
    timing_out: dict[str, float] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Both HTTP implementations use the same parameters, dispatcher and error payloads."""
    args: dict[str, Any] = {k: v[0] for k, v in query.items() if v}
    if path == "/api/v1/decl":
        if not args.get("decl_id"):
            return 400, read_error("missing_decl_id")
    elif not args.get("repo") or not args.get("path"):
        return 400, read_error("missing_repo_or_path")
    if path == "/api/v1/decls" and "max_decls" in args:
        try:
            args["max_decls"] = int(args["max_decls"])
        except ValueError:
            return 400, read_error("invalid_page_size")
    if path == "/api/v1/decls" and "after_id" in args:
        try:
            args["after_id"] = int(args["after_id"])
        except ValueError:
            return 400, read_error("invalid_cursor")
    out = core.call_tool(READ_ROUTES[path], args, timing_out=timing_out, _record_serves=False)
    return read_status(out), out


def make_http_handler(core: GigaLeanMCPCore) -> type[BaseHTTPRequestHandler]:
    """Build an HTTP handler exposing Streamable HTTP MCP (`/mcp/v1`), REST (`/api/v1/*`), and static web UI."""

    class GigaLeanHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[gigalean-api] {self.address_string()} - {fmt % args}\n")

        def _cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Mcp-Session-Id")

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in {"/api/v1/health", "/health"}:
                self.send_response(HTTPStatus.OK)
                self._cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(HTTPStatus.OK)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/")

            if path in {"/mcp", "/mcp/v1"}:
                try:
                    req = self._read_json_body()
                except Exception as exc:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
                    return
                if isinstance(req, list):
                    out = [r for r in (core.handle_jsonrpc(item) for item in req) if r is not None]
                    self._send_json(200, out)
                    return
                resp = core.handle_jsonrpc(req)
                if resp is None:
                    self.send_response(HTTPStatus.ACCEPTED)
                    self._cors_headers()
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._send_json(200, resp)
                return

            if path in {"/api/v1/typesearch/batch", "/api/v1/loogle/batch"}:
                try:
                    payload = self._read_json_body()
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                queries = payload.get("queries")
                if not isinstance(queries, list) or not (1 <= len(queries) <= 16):
                    self._send_json(400, {"ok": False, "error": "'queries' must be a list of 1 to 16 query strings"})
                    return
                try:
                    res = core.env.type_search_batch(
                        [str(q) for q in queries],
                        repo=payload.get("repo"),
                        domain=payload.get("domain"),
                        kind=payload.get("kind"),
                        include_upstream=bool(payload.get("include_upstream", False)),
                        exclude_private=bool(payload.get("exclude_private", True)),
                        prefer_mathlib=bool(payload.get("prefer_mathlib", True)),
                        prefer_cslib=parse_optional_bool(payload.get("prefer_cslib")),
                        lake_manifest=payload.get("lake_manifest"),
                        sorry_free=bool(payload.get("sorry_free", True)),
                        lean_version=payload.get("lean_version"),
                        commit_sha=payload.get("commit_sha"),
                        snapshot_id=payload.get("snapshot_id"),
                        limit_per_query=min(25, max(1, int(payload.get("limit_per_query", 6)))),
                        merged_limit=min(50, max(1, int(payload.get("merged_limit", 12)))),
                    )
                except Exception as exc:
                    if exc.__class__.__name__ == "StaleSnapshotError":
                        self._send_json(409, {"ok": False, "error": "stale_snapshot", "message": str(exc)})
                        return
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path in {"/api/v1/typesearch", "/api/v1/loogle"}:
                content_len = int(self.headers.get("Content-Length", "0") or "0")
                if content_len > 0:
                    try:
                        payload = self._read_json_body()
                    except Exception as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                        return
                    ts_q = str(payload.get("query") or payload.get("q") or "").strip()
                    if not ts_q:
                        self._send_json(400, {"ok": False, "error": "Missing required field 'query' (or 'q')"})
                        return
                    inc_ts = payload.get("include_upstream")
                    if inc_ts is None:
                        inc_ts = payload.get("include_loogle", True)
                    try:
                        res = core.env.type_search(
                            ts_q,
                            repo=payload.get("repo"),
                            domain=payload.get("domain"),
                            kind=payload.get("kind"),
                            include_upstream=bool(inc_ts),
                            include_compiled=bool(payload.get("include_compiled", True)),
                            deduplicate=bool(payload.get("deduplicate", True)),
                            exclude_private=bool(payload.get("exclude_private", False)),
                            prefer_mathlib=bool(payload.get("prefer_mathlib", False)),
                            prefer_cslib=parse_optional_bool(payload.get("prefer_cslib")),
                            lake_manifest=payload.get("lake_manifest"),
                            sorry_free=bool(payload.get("sorry_free", True)),
                            t0_only=bool(payload.get("t0_only", False)),
                            lean_version=payload.get("lean_version"),
                            commit_sha=payload.get("commit_sha"),
                            snapshot_id=payload.get("snapshot_id"),
                            limit=min(100, max(1, int(payload.get("limit", 25)))),
                        )
                    except StaleSnapshotError as exc:
                        self._send_json(
                            409,
                            {**read_error("stale_snapshot"), "active_snapshot_id": exc.active_snapshot_id},
                        )
                        return
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                        return
                    self._send_json(200, res)
                    return
                self.close_connection = True
                self.do_GET()
                return

            if path in {"/api/v1/typesearch/stats", "/api/v1/loogle/stats", "/api/v1/leaderboard"}:
                # Legacy POST aliases use the same query parameters as GET.
                self.close_connection = True
                self.do_GET()
                return

            if path == "/api/v1/spec-audit":
                try:
                    payload = self._read_json_body()
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                src = str(payload.get("source") or payload.get("lean_code") or "").strip()
                if not src:
                    self._send_json(400, {"ok": False, "error": "Provide 'source' (or 'lean_code')."})
                    return
                self._send_json(
                    200,
                    audit_statement_alignment(
                        src,
                        informal_statement=payload.get("informal_statement"),
                        register=str(payload.get("register") or "est"),
                        mode=str(payload.get("mode") or "declaration"),
                        run_turbo_lean=bool(payload.get("run_turbo_lean", False)),
                        run_falsify=bool(payload.get("run_falsify", False)),
                    ),
                )
                return
            if path == "/api/v1/submissions":
                header_key = (self.headers.get("X-GigaLean-Key") or "").strip()
                auth_hdr = (self.headers.get("Authorization") or "").strip()
                bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
                auth_ok, auth_handle = core.authorize_researcher_write(header_key, bearer)
                if not auth_ok:
                    self._send_json(
                        401,
                        {"ok": False, "error": "Unauthorized: valid X-GigaLean-Key or signed-in GigaLean researcher session required."},
                    )
                    return
                try:
                    payload = self._read_json_body()
                    ok, errors, record = save_submission(core.repo_root, payload, submitted_by_handle=auth_handle)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "errors": [str(exc)]})
                    return
                if not ok:
                    self._send_json(422, {"ok": False, "errors": errors, "submission": record})
                    return
                self._send_json(
                    201,
                    {
                        "ok": True,
                        "submission": record,
                        "formalization_yaml": render_formalization_yaml(record),
                    },
                )
                return

            if path == "/api/v1/audit-lean":
                try:
                    payload = self._read_json_body()
                    code = str(payload.get("lean_code") or "")
                    self._send_json(200, {"ok": True, "audit": audit_lean_code(code)})
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"error": f"Unknown POST route: {path}"})

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query, keep_blank_values=path in READ_ROUTES)

            def q1(key: str, default: str | None = None) -> str | None:
                vals = qs.get(key)
                return vals[0] if vals else default

            if path in {"/api/v1/health", "/health"}:
                self._send_json(200, {"status": "ok", "server": SERVER_INFO, "mcp_endpoint": "/mcp/v1"})
                return
            if path == "/api/v1/stats":
                self._send_json(200, core.env.stats())
                return
            if path == "/api/v1/domains":
                self._send_json(200, {"domains": core.env.domains()})
                return
            if path == "/api/v1/repos":
                msr_raw = q1("max_sorry_ratio")
                try:
                    msr = float(msr_raw) if msr_raw not in (None, "") else None
                except ValueError:
                    msr = None
                self._send_json(
                    200,
                    {
                        "repositories": core.env.repos(
                            tier=q1("tier"),
                            domain=q1("domain"),
                            assistant=q1("assistant"),
                            trust_level=q1("trust_level"),
                            verified_only=(q1("verified_only", "false") or "").lower() in {"1", "true", "yes"},
                            sorry_free=(q1("sorry_free", "false") or "").lower() in {"1", "true", "yes"},
                            max_sorry_ratio=msr,
                        )
                    },
                )
                return
            if path == "/api/v1/search":
                query = q1("q", "") or ""
                if not query.strip():
                    self._send_json(400, {"error": "Missing query parameter 'q'"})
                    return
                sorry_free = (q1("sorry_free", "true") or "true").lower() not in {"0", "false", "no", "off"}
                hits = core.env.search(
                    query,
                    domain=q1("domain"),
                    repo=q1("repo"),
                    assistant=q1("assistant"),
                    tier=q1("tier"),
                    trust_level=q1("trust_level"),
                    verified_only=(q1("verified_only", "false") or "").lower() in {"1", "true", "yes"},
                    sorry_free=sorry_free,
                    limit=min(100, int(q1("limit", "25") or "25")),
                )
                self._send_json(200, {"query": query, "sorry_free": sorry_free, "count": len(hits), "results": hits})
                return
            if path == "/api/v1/papers":
                hits = core.env.papers(
                    q1("q", "") or "",
                    domain=q1("domain"),
                    limit=min(100, int(q1("limit", "25") or "25")),
                )
                self._send_json(200, {"count": len(hits), "papers": hits})
                return
            if path in READ_ROUTES:
                self._send_json(*read_request(core, path, qs))
                return
            if path in {"/api/v1/typesearch", "/api/v1/loogle"}:
                q = q1("q", "") or ""
                if not q.strip():
                    self._send_json(400, {"error": "Missing query parameter 'q'"})
                    return
                inc_raw = (q1("include_upstream") or q1("include_loogle") or "true").lower()
                include_upstream = inc_raw not in ("0", "false", "no")
                exclude_private = (q1("exclude_private", "0") or "0").lower() in ("1", "true", "yes")
                prefer_mathlib = (q1("prefer_mathlib", "0") or "0").lower() in ("1", "true", "yes")
                prefer_cslib = parse_optional_bool(q1("prefer_cslib"))
                sorry_free = (q1("sorry_free", "true") or "true").lower() not in ("0", "false", "no", "off")
                try:
                    res = core.env.type_search(
                        q,
                        repo=q1("repo"),
                        domain=q1("domain"),
                        kind=q1("kind"),
                        include_upstream=include_upstream,
                        exclude_private=exclude_private,
                        prefer_mathlib=prefer_mathlib,
                        prefer_cslib=prefer_cslib,
                        sorry_free=sorry_free,
                        lean_version=q1("lean_version"),
                        commit_sha=q1("commit_sha"),
                        snapshot_id=q1("snapshot_id"),
                        limit=int(q1("limit", "25") or "25"),
                    )
                except Exception as exc:
                    if exc.__class__.__name__ == "StaleSnapshotError":
                        self._send_json(409, {"ok": False, "error": "stale_snapshot", "message": str(exc)})
                        return
                    raise
                self._send_json(200, res)
                return
            if path in {"/api/v1/typesearch/stats", "/api/v1/loogle/stats"}:
                inc_repos = (q1("include_repos", "0") or "0").lower() in ("1", "true", "yes")
                self._send_json(200, core.loogle.index_stats(include_repos=inc_repos))
                return
            if path == "/api/v1/leaderboard":
                res = core.leaderboard.query(
                    kind=q1("kind"),
                    domain=q1("domain"),
                    repo=q1("repo"),
                    q=q1("q"),
                    sort=q1("sort", "impact") or "impact",
                    limit=int(q1("limit", "50") or "50"),
                    offset=int(q1("offset", "0") or "0"),
                )
                self._send_json(200, res)
                return
            if path == "/api/v1/submissions":
                self._send_json(200, {"submissions": list_submissions(core.repo_root)})
                return
            if path.startswith("/api/v1/submissions/"):
                sub_parts = path.rstrip("/").split("/")
                if len(sub_parts) == 5 and sub_parts[4] == "receipt":
                    rcpt = get_submission_receipt(core.repo_root, sub_parts[3])
                    if not rcpt:
                        self._send_json(404, {"error": f"No T0 receipt for {sub_parts[3]}"})
                        return
                    self._send_json(200, {"submission_id": sub_parts[3], "receipt": rcpt})
                    return
                if len(sub_parts) == 4:
                    rec = get_submission(core.repo_root, sub_parts[3])
                    if not rec:
                        self._send_json(404, {"error": f"Submission {sub_parts[3]} not found"})
                        return
                    self._send_json(200, {"submission": rec})
                    return
            if path == "/api/v1/verifier/status":
                self._send_json(200, core.call_tool("gigalean_verifier_status", {}))
                return
            if path == "/api/v1/t0/coverage":
                self._send_json(200, core.call_tool("gigalean_t0_coverage", {"top_pools": int(q1("top_pools", "20") or "20")}))
                return
            if path == "/api/v1/t0/receipt":
                out = core.call_tool(
                    "gigalean_t0_receipt",
                    {"cone_sha256": q1("cone") or q1("cone_sha256") or "", "repo": q1("repo") or "", "path": q1("path") or ""},
                )
                self._send_json(404 if out.get("error") == "not_found" else (400 if out.get("ok") is False else 200), out)
                return
            if path == "/api/v1/t3/summary":
                self._send_json(200, core.call_tool("gigalean_t3_summary", {"top_pools": int(q1("top_pools", "20") or "20")}))
                return
            if path == "/api/v1/t3/repo":
                out = core.call_tool(
                    "gigalean_t3_repo",
                    {
                        "repo": q1("repo") or "",
                        "include_files": (q1("include_files", "false") or "").lower() in {"1", "true", "yes"},
                        "t3_status": q1("t3_status"),
                        "t0_eligible": parse_optional_bool(q1("t0_eligible")),
                        "limit": int(q1("limit", "100") or "100"),
                    },
                )
                self._send_json(404 if out.get("error") == "not_found" else (400 if out.get("ok") is False else 200), out)
                return
            if path == "/api/v1/t3/file":
                out = core.call_tool("gigalean_t3_file", {"repo": q1("repo") or "", "path": q1("path") or ""})
                self._send_json(404 if out.get("error") == "not_found" else (400 if out.get("ok") is False else 200), out)
                return
            if path.rstrip("/") == "/api/v1/vbm/blocks":
                self._send_json(
                    200,
                    core.clm.search_blocks(
                        query=q1("q") or q1("query"),
                        domain=q1("domain"),
                        status=q1("status"),
                        lean_toolchain=q1("lean_toolchain"),
                        structural_query=q1("structural_query"),
                        limit=min(100, max(1, int(q1("limit", "50") or "50"))),
                        offset=max(0, int(q1("offset", "0") or "0")),
                    ),
                )
                return
            if path in ("/api/v1/vbm/audit", "/api/v1/clm/audit"):
                changes_path = core.repo_root / "api" / "changes.json"
                affected = core.clm.audit_upstream_changes(changes_path)
                self._send_json(200, {"affected": affected, "stats": core.clm.stats()})
                return
            if path in {"/mcp", "/mcp/v1"}:
                accept = (self.headers.get("Accept") or "").lower()
                if "text/event-stream" in accept:
                    raw = json.dumps(
                        {"error": "Server-initiated SSE stream on GET /mcp/v1 is not offered; use POST /mcp/v1."},
                        ensure_ascii=False,
                    ).encode("utf-8")
                    self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Allow", "POST, OPTIONS")
                    self._cors_headers()
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self._send_json(
                    200,
                    {
                        "name": SERVER_INFO["name"],
                        "version": SERVER_INFO["version"],
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "supportedProtocolVersions": list(SUPPORTED_MCP_PROTOCOL_VERSIONS),
                        "transport": "streamable-http",
                        "tools": [t["name"] for t in MCP_TOOLS],
                        "docs": "https://gigalean.org/#mcp",
                    },
                )
                return

            # Static asset serving: check docs/ first, then repo root (for api/, index/, paper/, llms.txt, skills/).
            rel = path.lstrip("/") or "index.html"
            if ".." in Path(rel).parts:
                self._send_json(403, {"error": "Forbidden path"})
                return
            candidates = [core.repo_root / "docs" / rel, core.repo_root / rel]
            target = next((c for c in candidates if c.is_file()), None)
            if target is None:
                self._send_json(404, {"error": f"Not found: {path}"})
                return

            data = target.read_bytes()
            ctype, _ = mimetypes.guess_type(str(target))
            if target.name.endswith(".jsonl.gz"):
                ctype = "application/gzip"
            elif target.suffix == ".md" or target.name == "llms.txt":
                ctype = "text/plain; charset=utf-8"
            elif target.suffix == ".svg":
                ctype = "image/svg+xml"
            self.send_response(200)
            self._cors_headers()
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return GigaLeanHTTPHandler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def serve_http(core: GigaLeanMCPCore, host: str = "127.0.0.1", port: int = 8420) -> None:
    """Start the threaded Streamable HTTP MCP + REST + Web UI server (auto-stepping port if busy)."""
    handler = make_http_handler(core)
    httpd: ReusableThreadingHTTPServer | None = None
    bound_port = port
    for candidate in range(port, port + 25):
        try:
            httpd = ReusableThreadingHTTPServer((host, candidate), handler)
            bound_port = candidate
            if candidate != port:
                sys.stderr.write(f"Notice: port {port} is already in use; bound GigaLean to port {bound_port} instead.\n")
            break
        except OSError as exc:
            if exc.errno != 48 and "Address already in use" not in str(exc):
                raise
    if httpd is None:
        raise OSError(f"Could not bind GigaLean HTTP server to any port in {port}..{port + 24}")
    sys.stderr.write(f"MIT CBA GigaLean server listening on http://{host}:{bound_port}\n")
    sys.stderr.write(f"  Web UI       : http://{host}:{bound_port}/\n")
    sys.stderr.write(f"  MCP Endpoint : http://{host}:{bound_port}/mcp/v1\n")
    sys.stderr.write(f"  REST API     : http://{host}:{bound_port}/api/v1/stats\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
