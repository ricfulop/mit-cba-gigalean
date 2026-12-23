#!/usr/bin/env python3
"""Build GigaLean's static + seed researcher profile & proof attribution snapshot (`api/profiles.json`).

Enriches all repository owners from `api/repos.json` with public GitHub profile metadata,
merges curated flagship human researchers (linking org-hosted repos & arXiv papers to the
right researchers, e.g. `@markus-j-buehler` -> `lamm-mit/FormalGen` / `arXiv:2611.41809`),
attaches declaration counts from live `/api/v1/typesearch/stats?include_repos=1` (or local manifest),
and exports a compact `api/profiles.json` for both zero-backend static CDN rendering and
cold-boot seeding of Fly.io `/data/gigalean_profiles.db`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.profiles import GIGALEAN_PAPER, _fetch_alphaxiv_og, _fetch_openalex_author, curated_paper_metadata, normalize_handle


GIGALEAN_AUTHOR = {
    "paper_id": GIGALEAN_PAPER["paper_id"],
    "role": "paper_author",
    "repo": "",
    "verified": True,
    "evidence": f"Manuscript byline: {GIGALEAN_PAPER['authors']}",
}

# Curated human researcher enrichments that link org-hosted repos & papers to the exact researchers
CURATED_RESEARCHERS: list[dict[str, Any]] = [
    {
        "handle": "ricfulop",
        "display_name": "Ric Fulop",
        "affiliation": "MIT Center for Bits and Atoms",
        "location": "Cambridge, MA",
        "bio": "Researcher at MIT Center for Bits and Atoms working on GigaLean, agentic formal proof infrastructure, and fuzzy-sphere algebraic null-cone quantum gravity in Lean 4.",
        "entity_type": "researcher",
        "claimed": True,
        "verified_level": "github_verified",
        "connected_accounts": [
            {"provider": "github", "external_handle": "ricfulop", "external_url": "https://github.com/ricfulop", "verified": True},
            {"provider": "website", "external_handle": "gigalean.org", "external_url": "https://gigalean.org", "verified": True},
        ],
        "extra_attributions": [
            {"role": "paper_author", "repo": "ricfulop/fuzzy-null-cone-gravity", "paper_id": "mit-cba:fuzzy-gravity", "verified": True, "evidence": "MIT CBA manuscript & Lean 4 author"},
            {"role": "formalizer", "repo": "ricfulop/fuzzy-null-cone-gravity", "paper_id": "", "verified": True, "evidence": "MIT CBA primary Lean 4 author"},
            {"role": "paper_author", "repo": "ricfulop/mit-cba-vbm", "paper_id": "mit-cba:vbm-cba-innovations", "verified": True, "evidence": "MIT CBA Verified Block Models (VBM) manuscript & Lean 4 demo author"},
            {"role": "formalizer", "repo": "ricfulop/mit-cba-vbm", "paper_id": "", "verified": True, "evidence": "MIT CBA VBM Lean 4 kernel & 89 interactive demos author"},
            GIGALEAN_AUTHOR,
        ],
    },
    {
        "handle": "neil-gershenfeld",
        "display_name": "Neil Gershenfeld",
        "affiliation": "Director, MIT Center for Bits and Atoms",
        "location": "Cambridge, MA",
        "bio": "Professor and Director of MIT's Center for Bits and Atoms. Co-author of GigaLean and research across physical computation, digital fabrication, and formal physics.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "website", "external_handle": "cba.mit.edu", "external_url": "https://cba.mit.edu", "verified": False},
        ],
        "extra_attributions": [GIGALEAN_AUTHOR],
    },
    {
        "handle": "markus-j-buehler",
        "display_name": "Markus J. Buehler",
        "affiliation": "McAfee Professor of Engineering, MIT (LAMM)",
        "location": "Cambridge, MA",
        "bio": "McAfee Professor of Engineering at MIT leading the Laboratory for Atomistic and Molecular Mechanics (LAMM). Co-author of FormalGen (arXiv:2611.41809): agentic Lean 4 formalization and verification of physical mechanisms for compositional design.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "avatar_url": "https://github.com/lamm-mit.png?size=160",
        "connected_accounts": [
            {"provider": "alphaxiv", "external_handle": "@markus-j-buehler", "external_url": "https://www.alphaxiv.org/@markus-j-buehler", "verified": False},
            {"provider": "github", "external_handle": "lamm-mit", "external_url": "https://github.com/lamm-mit", "verified": False},
            {"provider": "orcid", "external_id": "0000-0002-4173-9659", "external_handle": "0000-0002-4173-9659", "external_url": "https://orcid.org/0000-0002-4173-9659", "verified": False},
        ],
        "extra_attributions": [
            {"role": "paper_author", "repo": "lamm-mit/FormalGen", "paper_id": "arXiv:2611.41809", "verified": True, "evidence": "arXiv:2611.41809 co-author (MIT LAMM)"},
            {"role": "formalizer", "repo": "lamm-mit/FormalGen", "paper_id": "arXiv:2611.41809", "verified": True, "evidence": "MIT LAMM FormalGen repository"},
        ],
    },
    {
        "handle": "lee-marom",
        "display_name": "Lee Marom",
        "affiliation": "MIT Laboratory for Atomistic and Molecular Mechanics (LAMM)",
        "location": "Cambridge, MA",
        "bio": "Researcher at MIT LAMM and lead author of FormalGen (arXiv:2611.41809): agentic formalization and Lean 4 verification of physical mechanisms for compositional design.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "avatar_url": "https://github.com/lamm-mit.png?size=160",
        "connected_accounts": [
            {"provider": "github", "external_handle": "lamm-mit", "external_url": "https://github.com/lamm-mit", "verified": False},
        ],
        "extra_attributions": [
            {"role": "paper_author", "repo": "lamm-mit/FormalGen", "paper_id": "arXiv:2611.41809", "verified": True, "evidence": "arXiv:2611.41809 lead author (MIT LAMM)"},
            {"role": "formalizer", "repo": "lamm-mit/FormalGen", "paper_id": "arXiv:2611.41809", "verified": True, "evidence": "MIT LAMM FormalGen repository"},
        ],
    },
    {
        "handle": "jonathan-gorard",
        "display_name": "Jonathan Gorard",
        "affiliation": "Co-Founder, Lanyon AI",
        "location": "United States",
        "bio": "Co-founder of Lanyon AI (lanyon.ai) building formally verified scientific computing solvers in Lean 4 for Maxwell, GR Maxwell, compressible Euler, ideal MHD, Burgers, advection-diffusion, and electrostatic Vlasov PDEs.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "avatar_url": "https://avatars.githubusercontent.com/u/273609201?v=4",
        "connected_accounts": [
            {"provider": "github", "external_handle": "lanyonai", "external_url": "https://github.com/lanyonai", "verified": False},
            {"provider": "website", "external_handle": "lanyon.ai", "external_url": "https://lanyon.ai", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "lanyonai/AdvectionDiffusion", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/MaxwellEquations", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/GeneralRelativisticMaxwell", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/BurgersEquation", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/ElectrostaticVlasov", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/CompressibleEuler", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/IdealMHD", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
        ],
    },
    {
        "handle": "ammar-hakim",
        "display_name": "Ammar Hakim",
        "affiliation": "Co-Founder, Lanyon AI",
        "location": "United States",
        "bio": "Co-founder of Lanyon AI (lanyon.ai) and computational plasma physicist working on formally verified PDE, Vlasov, Maxwell, and MHD solvers in Lean 4.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "avatar_url": "https://avatars.githubusercontent.com/u/273609201?v=4",
        "connected_accounts": [
            {"provider": "github", "external_handle": "lanyonai", "external_url": "https://github.com/lanyonai", "verified": False},
            {"provider": "website", "external_handle": "lanyon.ai", "external_url": "https://lanyon.ai", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "lanyonai/AdvectionDiffusion", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/MaxwellEquations", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/GeneralRelativisticMaxwell", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/BurgersEquation", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/ElectrostaticVlasov", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/CompressibleEuler", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/IdealMHD", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
        ],
    },
    {
        "handle": "jimmy-juno",
        "display_name": "Jimmy Juno",
        "affiliation": "Co-Founder, Lanyon AI",
        "location": "United States",
        "bio": "Co-founder of Lanyon AI (lanyon.ai) and computational physicist developing formally verified kinetic plasma, fluid, and Maxwell equation solvers in Lean 4.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "avatar_url": "https://avatars.githubusercontent.com/u/273609201?v=4",
        "connected_accounts": [
            {"provider": "github", "external_handle": "lanyonai", "external_url": "https://github.com/lanyonai", "verified": False},
            {"provider": "website", "external_handle": "lanyon.ai", "external_url": "https://lanyon.ai", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "lanyonai/AdvectionDiffusion", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/MaxwellEquations", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/GeneralRelativisticMaxwell", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/BurgersEquation", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/ElectrostaticVlasov", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/CompressibleEuler", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
            {"role": "formalizer", "repo": "lanyonai/IdealMHD", "paper_id": "", "verified": True, "evidence": "Lanyon AI co-founder"},
        ],
    },
    {
        "handle": "teorth",
        "display_name": "Terence Tao",
        "affiliation": "UCLA Department of Mathematics",
        "location": "Los Angeles, CA",
        "bio": "Professor of Mathematics at UCLA. Leads Lean 4 collaborative formalization projects including the Polynomial Freiman-Ruzsa conjecture (PFR), Equational Theories, PrimeNumberTheoremAnd, and Analysis.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "github", "external_handle": "teorth", "external_url": "https://github.com/teorth", "verified": False},
            {"provider": "alphaxiv", "external_handle": "@terence-tao", "external_url": "https://www.alphaxiv.org/@terence-tao", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "AlexKontorovich/PrimeNumberTheoremAnd", "paper_id": "", "verified": True, "evidence": "Co-lead of PrimeNumberTheoremAnd"},
        ],
    },
    {
        "handle": "kbuzzard",
        "display_name": "Kevin Buzzard",
        "affiliation": "Imperial College London",
        "location": "London, UK",
        "bio": "Professor of Pure Mathematics at Imperial College London leading the Lean 4 formalization of Fermat's Last Theorem (FLT) and Class Field Theory.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "github", "external_handle": "kbuzzard", "external_url": "https://github.com/kbuzzard", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "ImperialCollegeLondon/FLT", "paper_id": "", "verified": True, "evidence": "Lead of ImperialCollegeLondon/FLT"},
            {"role": "formalizer", "repo": "leanprover-community/mathlib4", "paper_id": "", "verified": True, "evidence": "Mathlib4 contributor"},
        ],
    },
    {
        "handle": "alexkontorovich",
        "display_name": "Alex Kontorovich",
        "affiliation": "Rutgers University",
        "location": "New Brunswick, NJ",
        "bio": "Professor of Mathematics at Rutgers University leading PrimeNumberTheoremAnd and RealAnalysisGame in Lean 4.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "github", "external_handle": "AlexKontorovich", "external_url": "https://github.com/AlexKontorovich", "verified": False},
        ],
        "extra_attributions": [],
    },
    {
        "handle": "fpvandoorn",
        "display_name": "Floris van Doorn",
        "affiliation": "University of Bonn",
        "location": "Bonn, Germany",
        "bio": "Professor at University of Bonn leading the Carleson theorem Lean 4 formalization and Mathlib4 maintainer.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "github", "external_handle": "fpvandoorn", "external_url": "https://github.com/fpvandoorn", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "leanprover-community/mathlib4", "paper_id": "", "verified": True, "evidence": "Mathlib4 maintainer"},
        ],
    },
    {
        "handle": "kim-em",
        "display_name": "Kim Morrison",
        "affiliation": "Lean FRO",
        "bio": "Lean FRO core maintainer and author of Mathlib4 category theory, Batteries, and Exotic S4 formalizations.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "github", "external_handle": "kim-em", "external_url": "https://github.com/kim-em", "verified": False},
        ],
        "extra_attributions": [
            {"role": "formalizer", "repo": "leanprover-community/mathlib4", "paper_id": "", "verified": True, "evidence": "Mathlib4 maintainer"},
            {"role": "formalizer", "repo": "leanprover-community/batteries", "paper_id": "", "verified": True, "evidence": "Batteries maintainer"},
        ],
    },
    {
        "handle": "manolesc",
        "display_name": "Ciprian Manolescu",
        "affiliation": "Stanford University",
        "location": "Stanford, CA",
        "bio": "Professor of Mathematics at Stanford University working on low-dimensional topology, Heegaard Floer homology, and Lean 4 formalizations of 4-manifold topology.",
        "entity_type": "researcher",
        "claimed": False,
        "verified_level": "unclaimed",
        "connected_accounts": [
            {"provider": "github", "external_handle": "manolesc", "external_url": "https://github.com/manolesc", "verified": False},
        ],
        "extra_attributions": [],
    },
]


def _get_gh_token() -> str:
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""


def _fetch_gh_user(login: str, token: str) -> dict[str, Any] | None:
    hdrs = {"Accept": "application/vnd.github+json", "User-Agent": "GigaLean-Profiles/1.0"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"https://api.github.com/users/{urllib.parse.quote(login)}", headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _fetch_decl_counts(repo_root: Path) -> dict[str, int]:
    """Fetch per-repo declaration counts from live Fly.io API or local manifest."""
    try:
        req = urllib.request.Request(
            "https://api.gigalean.org/api/v1/typesearch/stats?include_repos=1",
            headers={"User-Agent": "GigaLean-Profiles/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {str(r["repo"]): int(r.get("decl_count") or 0) for r in data.get("repositories") or []}
    except Exception:
        pass
    manifest = read_json(repo_root / "index" / "decls_manifest.json", {}) or {}
    return {str(r["repo"]): int(r.get("decl_count") or 0) for r in manifest.get("repositories") or []}


def build_profiles_snapshot(
    repo_root: Path,
    *,
    fetch_github: bool = True,
    max_gh_lookups: int = 800,
    max_workers: int = 10,
) -> dict[str, Any]:
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    repos = [r for r in repos_doc.get("repositories", []) if int(r.get("formal_files") or 0) > 0]
    repo_map = {r["full_name"]: r for r in repos}
    decl_counts = _fetch_decl_counts(repo_root)
    prev_doc = read_json(repo_root / "api" / "profiles.json", {}) or {}
    prev_by_handle = {
        str(p.get("handle") or "").lower(): p
        for p in (prev_doc.get("profiles") or [])
        if p.get("handle")
    }

    # Index sample paper_ids per repo (up to 5 per repo for direct repo-owner paper attribution when single-paper)
    papers_by_repo: dict[str, list[str]] = {}
    p_path = repo_root / "index" / "papers.jsonl.gz"
    if p_path.is_file():
        with gzip.open(p_path, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                row = json.loads(line)
                rname = str(row.get("repo") or "")
                pid = str(row.get("paper_id") or "")
                if rname and pid:
                    lst = papers_by_repo.setdefault(rname, [])
                    if pid not in lst and len(lst) < 25:
                        lst.append(pid)

    # Group repos by GitHub owner
    by_owner: dict[str, list[dict[str, Any]]] = {}
    for r in repos:
        owner = str(r["full_name"]).split("/")[0]
        by_owner.setdefault(owner, []).append(r)

    # Rank owners by total formal_files so we enrich the highest-impact owners with live GitHub metadata
    ranked_owners = sorted(
        by_owner.keys(),
        key=lambda o: (-sum(int(x.get("formal_files") or 0) for x in by_owner[o]), o.lower()),
    )

    gh_meta: dict[str, dict[str, Any]] = {}
    if fetch_github:
        token = _get_gh_token()
        targets = ranked_owners[:max_gh_lookups]
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = {ex.submit(_fetch_gh_user, o, token): o for o in targets}
            for fut in concurrent.futures.as_completed(futs):
                o = futs[fut]
                res = fut.result()
                if res and res.get("login"):
                    gh_meta[o] = res

    profiles_by_handle: dict[str, dict[str, Any]] = {}
    for owner in ranked_owners:
        handle = normalize_handle(owner)
        if not handle:
            continue
        gm = gh_meta.get(owner) or {}
        prev = prev_by_handle.get(handle) or {}
        if gm:
            gh_type = str(gm.get("type") or "User")
            entity_type = "org" if gh_type.lower() == "organization" else "researcher"
            display_name = str(gm.get("name") or prev.get("display_name") or owner).strip()
            bio = str(gm.get("bio") or prev.get("bio") or "").strip()
            affiliation = str(gm.get("company") or prev.get("affiliation") or "").strip().lstrip("@")
            location = str(gm.get("location") or prev.get("location") or "").strip()
            avatar_url = str(gm.get("avatar_url") or prev.get("avatar_url") or f"https://github.com/{owner}.png?size=160")
            blog = str(gm.get("blog") or prev.get("website_url") or "").strip()
        else:
            entity_type = str(prev.get("entity_type") or "researcher")
            display_name = str(prev.get("display_name") or owner).strip()
            bio = str(prev.get("bio") or "").strip()
            affiliation = str(prev.get("affiliation") or "").strip().lstrip("@")
            location = str(prev.get("location") or "").strip()
            avatar_url = str(prev.get("avatar_url") or f"https://github.com/{owner}.png?size=160")
            blog = str(prev.get("website_url") or "").strip()
        if blog and not blog.startswith(("http://", "https://")):
            blog = f"https://{blog}"

        conns: list[dict[str, Any]] = [
            {
                "provider": "github",
                "external_id": owner.lower(),
                "external_handle": owner,
                "external_url": f"https://github.com/{owner}",
                "verified": False,
            }
        ]
        tw = str(gm.get("twitter_username") or "").strip().lstrip("@")
        if not tw and not gm:
            prev_x = next((c for c in (prev.get("connected_accounts") or []) if c.get("provider") == "x"), None)
            if prev_x:
                tw = str(prev_x.get("external_handle") or prev_x.get("external_id") or "").strip().lstrip("@")
        if tw:
            conns.append(
                {
                    "provider": "x",
                    "external_id": tw.lower(),
                    "external_handle": f"@{tw}",
                    "external_url": f"https://x.com/{tw}",
                    "verified": False,
                }
            )
        if blog:
            conns.append(
                {
                    "provider": "website",
                    "external_id": blog,
                    "external_handle": urllib.parse.urlparse(blog).netloc or blog,
                    "external_url": blog,
                    "verified": False,
                }
            )

        attrs: list[dict[str, Any]] = []
        for r in sorted(by_owner[owner], key=lambda x: (-int(x.get("formal_files") or 0), x["full_name"])):
            rname = r["full_name"]
            fc = int(r.get("formal_files") or 0)
            dc = int(decl_counts.get(rname, 0))
            rpapers = papers_by_repo.get(rname, [])
            single_pid = rpapers[0] if len(rpapers) == 1 else ""
            attrs.append(
                {
                    "role": "repo_owner",
                    "repo": rname,
                    "path": "",
                    "paper_id": single_pid,
                    "file_count": fc,
                    "decl_count": dc,
                    "verified": True,
                    "evidence": f"GitHub repository owner (@{owner})",
                }
            )

        profiles_by_handle[handle] = {
            "handle": handle,
            "display_name": display_name,
            "bio": bio,
            "affiliation": affiliation,
            "location": location,
            "avatar_url": avatar_url,
            "website_url": blog,
            "entity_type": entity_type,
            "claimed": False,
            "verified_level": "unclaimed",
            "metrics": {},
            "connected_accounts": conns,
            "attributions": attrs,
        }

    # Merge curated human researchers (including OpenAlex metrics & alphaXiv OG enrichment when reachable)
    for cur in CURATED_RESEARCHERS:
        h = normalize_handle(cur["handle"])
        base = profiles_by_handle.get(
            h,
            {
                "handle": h,
                "display_name": cur["display_name"],
                "bio": "",
                "affiliation": "",
                "location": "",
                "avatar_url": "",
                "website_url": "",
                "entity_type": "researcher",
                "claimed": False,
                "verified_level": "unclaimed",
                "metrics": {},
                "connected_accounts": [],
                "attributions": [],
            },
        )
        base["display_name"] = cur.get("display_name") or base["display_name"]
        base["bio"] = cur.get("bio") or base["bio"]
        base["affiliation"] = cur.get("affiliation") or base["affiliation"]
        base["location"] = cur.get("location") or base["location"]
        base["entity_type"] = cur.get("entity_type") or "researcher"
        if cur.get("avatar_url") and not base.get("avatar_url"):
            base["avatar_url"] = cur["avatar_url"]
        if cur.get("claimed"):
            base["claimed"] = True
            base["verified_level"] = cur.get("verified_level") or "claimed"

        existing_provs = {c["provider"] for c in base["connected_accounts"]}
        for acc in cur.get("connected_accounts") or []:
            if acc["provider"] not in existing_provs:
                base["connected_accounts"].append(acc)
                existing_provs.add(acc["provider"])

        # Enrich Markus J. Buehler (or any curated ORCID) with OpenAlex summary metrics
        orcid_acc = next((c for c in base["connected_accounts"] if c["provider"] == "orcid"), None)
        if orcid_acc and orcid_acc.get("external_id"):
            oa = _fetch_openalex_author(orcid=orcid_acc["external_id"])
            if oa and oa.get("openalex_id"):
                base["metrics"] = {
                    "openalex_id": oa["openalex_id"],
                    "h_index": oa["h_index"],
                    "works_count": oa["works_count"],
                    "cited_by_count": oa["cited_by_count"],
                }
                if "openalex" not in existing_provs:
                    base["connected_accounts"].append(
                        {
                            "provider": "openalex",
                            "external_id": oa["openalex_id"],
                            "external_handle": oa["openalex_id"],
                            "external_url": oa["openalex_url"],
                            "verified": True,
                        }
                    )

        # Merge extra attributions (enriching with real file_count & decl_count)
        existing_attr_keys = {(a["role"], a["repo"], a["paper_id"]) for a in base["attributions"]}
        for ea in cur.get("extra_attributions") or []:
            rname = ea.get("repo") or ""
            pid = ea.get("paper_id") or ""
            role = ea.get("role") or "formalizer"
            if (role, rname, pid) in existing_attr_keys:
                continue
            rm = repo_map.get(rname) or {}
            base["attributions"].append(
                {
                    "role": role,
                    "repo": rname,
                    "path": "",
                    "paper_id": pid,
                    "file_count": int(rm.get("formal_files") or 0),
                    "decl_count": int(decl_counts.get(rname, 0)),
                    "verified": bool(ea.get("verified", True)),
                    "evidence": ea.get("evidence") or "",
                    **curated_paper_metadata(pid),
                }
            )
            existing_attr_keys.add((role, rname, pid))

        profiles_by_handle[h] = base

    ordered_profiles = sorted(
        profiles_by_handle.values(),
        key=lambda p: (
            -int(bool(p.get("claimed"))),
            -sum(int(a.get("file_count") or 0) for a in p.get("attributions") or []),
            p["handle"],
        ),
    )

    # Compact repo -> researchers lookup map for fast client badge rendering
    repo_to_researchers: dict[str, list[dict[str, Any]]] = {}
    for p in ordered_profiles:
        seen_r: set[str] = set()
        for a in p.get("attributions") or []:
            rname = a.get("repo") or ""
            if not rname or rname in seen_r:
                continue
            seen_r.add(rname)
            lst = repo_to_researchers.setdefault(rname, [])
            if len(lst) < 5:
                lst.append(
                    {
                        "handle": p["handle"],
                        "display_name": p["display_name"],
                        "avatar_url": p["avatar_url"],
                        "role": a["role"],
                        "verified": bool(a.get("verified", False)),
                    }
                )

    return {
        "generated_at_utc": utcnow_iso(),
        "profile_count": len(ordered_profiles),
        "attribution_count": sum(len(p.get("attributions") or []) for p in ordered_profiles),
        "profiles": ordered_profiles,
        "repo_researchers": repo_to_researchers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build api/profiles.json researcher profile & attribution index.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--no-github", action="store_true", help="Skip live GitHub user metadata fetches.")
    parser.add_argument("--max-gh-lookups", type=int, default=800)
    args = parser.parse_args()

    root = args.root.resolve()
    out_path = args.out or (root / "api" / "profiles.json")
    snap = build_profiles_snapshot(
        root,
        fetch_github=not args.no_github,
        max_gh_lookups=args.max_gh_lookups,
    )
    write_json(out_path, snap)
    print(
        f"Wrote {snap['profile_count']} researcher profiles ({snap['attribution_count']} proof attributions) -> {out_path}"
    )


if __name__ == "__main__":
    main()
