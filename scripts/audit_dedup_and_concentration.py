#!/usr/bin/env python3
"""Audit GigaLean corpus concentration, repository mirrors/subsets, and declaration-level duplication.

Produces a transparent, reproducible JSON report addressing the corpus-counting caveats in
Section II & Section IX of the GigaLean paper:
  1. File-level and declaration-level repository concentration (Gini, HHI, effective repo
     count = 1/HHI, top-1/5/10/25/50/100 shares).
  2. Catalog-wide mirror, near-duplicate, asymmetric subset, and superset-aggregator audit
     from `index/lean-content.json.gz` (using FracMinHash + bottom-k containment).
  3. Intra-repository and cross-repository canonical declaration duplication analysis
     (exact on smaller DBs; stratified per-repo + global sampling with 95% confidence
     intervals on 200M+ declaration snapshots, strictly read-only).
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if sys.path[:1] != [str(REPO_ROOT)]:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.common import read_json, utcnow_iso, write_json
from gigalean.dedup import (
    compute_concentration_stats,
    decl_name_sig_fingerprint,
    decl_sig_fingerprint,
)
from gigalean.repository_screen import ContentIndex
from gigalean.snapshot import open_readonly_sqlite


def _audit_decls_duplication(
    decls_db: Path,
    lookup_db: Path | None,
    *,
    top_repos_to_profile: int = 30,
    per_repo_sample: int = 2000,
    global_sample: int = 10000,
    seed: int = 20261231,
) -> dict[str, Any]:
    """Measure declaration-level concentration, intra-repo duplication, and cross-repo duplication."""
    t0 = time.monotonic()
    rng = random.Random(seed)
    dconn = open_readonly_sqlite(decls_db, mmap_bytes=0, cache_kib=16384)
    lconn = (
        open_readonly_sqlite(lookup_db, mmap_bytes=0, cache_kib=16384)
        if lookup_db and lookup_db.is_file()
        else None
    )
    try:
        repo_rows = dconn.execute(
            "SELECT repo, decl_count, files_parsed FROM repo_state WHERE decl_count > 0 ORDER BY decl_count DESC, repo ASC"
        ).fetchall()
        decl_counts = {str(r): int(cnt) for r, cnt, _ in repo_rows}
        file_counts = {str(r): int(fp or 0) for r, _, fp in repo_rows}
        total_decls = sum(decl_counts.values())
        decl_conc = compute_concentration_stats(decl_counts)
        parsed_file_conc = compute_concentration_stats(file_counts)

        # Map repo -> repo_id in lookup_db for O(log N) random sampling without full table scan
        repo_ids: dict[str, int] = {}
        if lconn is not None:
            try:
                repo_ids = {
                    str(r): int(rid)
                    for rid, r in lconn.execute("SELECT repo_id, repo FROM decls_repos").fetchall()
                }
            except sqlite3.Error:
                repo_ids = {}

        def _sample_repo_decls(repo: str, total_in_repo: int, n_sample: int) -> list[tuple[str, str, str, str, str]]:
            """Return up to n_sample tuples (name, kind, type_sig, conclusion, path) evenly spread across repo."""
            if lconn is not None and repo in repo_ids:
                rid = repo_ids[repo]
                # Use evenly spaced OFFSET probes (or direct LIMIT when small) so we span the whole repo,
                # not just one file!
                if total_in_repo <= n_sample:
                    rowids = [
                        int(x[0])
                        for x in lconn.execute(
                            "SELECT decl_rowid FROM decls_index WHERE repo_id = ?",
                            (rid,),
                        ).fetchall()
                    ]
                else:
                    # Sample via index range chunks across decl_rowid or short_name ordering
                    n_probes = min(40, max(10, n_sample // 50))
                    per_probe = max(1, n_sample // n_probes)
                    rowids = []
                    # Spread probes across alphabetical qualified_name buckets (covered by idx_decls_repo_qname!)
                    step = max(1, total_in_repo // n_probes)
                    for p in range(n_probes):
                        off = p * step + rng.randint(0, max(0, min(step - per_probe, 500)))
                        part = lconn.execute(
                            "SELECT decl_rowid FROM decls_index WHERE repo_id = ? LIMIT ? OFFSET ?",
                            (rid, per_probe, off),
                        ).fetchall()
                        rowids.extend(int(x[0]) for x in part)
                if not rowids:
                    return []
                out: list[tuple[str, str, str, str, str]] = []
                for off in range(0, len(rowids), 900):
                    ch = rowids[off : off + 900]
                    ph = ",".join("?" for _ in ch)
                    for row in dconn.execute(
                        f"SELECT c0, c1, c2, c3, c7 FROM decls_fts_content WHERE id IN ({ph})",
                        ch,
                    ):
                        out.append((str(row[0] or ""), str(row[1] or ""), str(row[2] or ""), str(row[3] or ""), str(row[4] or "")))
                return out

            # Fallback without lookup_db: FTS5 repo match
            phrase = repo.replace('"', '""')
            rows = dconn.execute(
                "SELECT name, kind, type_sig, conclusion, path FROM decls_fts WHERE decls_fts MATCH ? AND repo = ? LIMIT ?",
                (f'repo : "{phrase}"', repo, n_sample),
            ).fetchall()
            return [(str(r[0] or ""), str(r[1] or ""), str(r[2] or ""), str(r[3] or ""), str(r[4] or "")) for r in rows]

        # 1. Profile top-N repositories for intra-repo duplication
        top_repo_profiles: list[dict[str, Any]] = []
        est_unique_by_repo: dict[str, int] = dict(decl_counts)
        exact_mode = total_decls <= 200_000

        if exact_mode:
            # Small DB: compute EXACT unique counts across entire DB
            all_sig: set[str] = set()
            all_nsig: set[str] = set()
            per_repo_sig: dict[str, set[str]] = {}
            per_repo_nsig: dict[str, set[str]] = {}
            sig_repos: dict[str, set[str]] = {}
            for row in dconn.execute("SELECT c0, c1, c2, c3, c6 FROM decls_fts_content"):
                name, kind, tsig, concl, rp = (
                    str(row[0] or ""),
                    str(row[1] or ""),
                    str(row[2] or ""),
                    str(row[3] or ""),
                    str(row[4] or ""),
                )
                sh = decl_sig_fingerprint(kind, tsig, concl) or f"raw:{name}"
                nsh = decl_name_sig_fingerprint(name, kind, tsig, concl)
                all_sig.add(sh)
                all_nsig.add(nsh)
                per_repo_sig.setdefault(rp, set()).add(sh)
                per_repo_nsig.setdefault(rp, set()).add(nsh)
                sig_repos.setdefault(nsh, set()).add(rp)
            for repo, cnt in list(decl_counts.items())[:top_repos_to_profile]:
                u_sig = len(per_repo_sig.get(repo, set()))
                u_nsig = len(per_repo_nsig.get(repo, set()))
                est_unique_by_repo[repo] = u_nsig
                top_repo_profiles.append(
                    {
                        "repo": repo,
                        "raw_decls": cnt,
                        "sampled": cnt,
                        "exact": True,
                        "unique_sig_ratio": round(u_sig / max(cnt, 1), 4),
                        "unique_name_sig_ratio": round(u_nsig / max(cnt, 1), 4),
                        "estimated_unique_decls": u_nsig,
                    }
                )
            for repo in decl_counts:
                est_unique_by_repo[repo] = len(per_repo_nsig.get(repo, set()))
            cross_repo_dup_sigs = sum(1 for rs in sig_repos.values() if len(rs) > 1)
            est_global_unique_name_sig = len(all_nsig)
            est_global_unique_sig = len(all_sig)
            global_sample_summary: dict[str, Any] = {
                "mode": "exact",
                "total_raw_decls": total_decls,
                "unique_name_sig_decls": est_global_unique_name_sig,
                "unique_sig_decls": est_global_unique_sig,
                "overall_unique_ratio": round(est_global_unique_name_sig / max(total_decls, 1), 4),
                "cross_repo_shared_name_sigs": cross_repo_dup_sigs,
            }
        else:
            # Large DB (e.g. 247M): profile top-N repos + stratified global random rowid sample
            for repo, cnt in list(decl_counts.items())[:top_repos_to_profile]:
                sampled = _sample_repo_decls(repo, cnt, per_repo_sample)
                if not sampled:
                    continue
                n_s = len(sampled)
                u_sig = len({decl_sig_fingerprint(k, t, c) or f"raw:{n}" for n, k, t, c, _ in sampled})
                u_nsig = len({decl_name_sig_fingerprint(n, k, t, c) for n, k, t, c, _ in sampled})
                # Note: within-sample unique ratio is an UPPER BOUND on true unique ratio when cnt >> n_s
                # because duplicates outside the sample are not seen unless also drawn.
                ratio_nsig = u_nsig / n_s
                ratio_sig = u_sig / n_s
                est_u = int(round(cnt * ratio_nsig))
                est_unique_by_repo[repo] = est_u
                top_repo_profiles.append(
                    {
                        "repo": repo,
                        "raw_decls": cnt,
                        "sampled": n_s,
                        "exact": n_s >= cnt,
                        "sample_unique_sig_ratio": round(ratio_sig, 4),
                        "sample_unique_name_sig_ratio": round(ratio_nsig, 4),
                        "upper_bound_unique_decls": est_u,
                    }
                )

            # Stratified global random sample by uniform random rowids across `decls_fts_content`
            max_id = int(dconn.execute("SELECT MAX(id) FROM decls_fts_content").fetchone()[0] or 0)
            sample_ids = sorted(rng.sample(range(1, max_id + 1), min(global_sample, max_id))) if max_id > 0 else []
            g_rows: list[tuple[str, str, str, str, str]] = []
            for off in range(0, len(sample_ids), 900):
                ch = sample_ids[off : off + 900]
                ph = ",".join("?" for _ in ch)
                for row in dconn.execute(
                    f"SELECT c0, c1, c2, c3, c6 FROM decls_fts_content WHERE id IN ({ph})",
                    ch,
                ):
                    g_rows.append((str(row[0] or ""), str(row[1] or ""), str(row[2] or ""), str(row[3] or ""), str(row[4] or "")))

            # Exact duplication multiplicity probe via `lookup.db` on a 500-decl subsample:
            # For each sampled decl, check how many rows in the ENTIRE 247M DB share its exact short_name
            # and (for up to 100 matching rowids) identical canonical name+signature!
            probe_n = min(500, len(g_rows))
            probe_rows = g_rows[:probe_n]
            multiplicity_inv_sum = 0.0
            has_intra_dup = 0
            has_cross_dup = 0
            total_probed = 0

            if lconn is not None and probe_rows:
                for name, kind, tsig, concl, rp in probe_rows:
                    short = name.rstrip(".").rsplit(".", 1)[-1]
                    if not short:
                        continue
                    target_nsh = decl_name_sig_fingerprint(name, kind, tsig, concl)
                    # Check total copies in lookup.db with same short_name
                    cands = lconn.execute(
                        "SELECT decl_rowid FROM decls_index WHERE short_name = ? LIMIT 200",
                        (short,),
                    ).fetchall()
                    if not cands:
                        continue
                    c_ids = [int(x[0]) for x in cands]
                    ph = ",".join("?" for _ in c_ids)
                    same_total = 0
                    same_repo = 0
                    other_repo = 0
                    for crow in dconn.execute(
                        f"SELECT c0, c1, c2, c3, c6 FROM decls_fts_content WHERE id IN ({ph})",
                        c_ids,
                    ):
                        cn, ck, ct, cc, crp = (
                            str(crow[0] or ""),
                            str(crow[1] or ""),
                            str(crow[2] or ""),
                            str(crow[3] or ""),
                            str(crow[4] or ""),
                        )
                        if decl_name_sig_fingerprint(cn, ck, ct, cc) == target_nsh:
                            same_total += 1
                            if crp == rp:
                                same_repo += 1
                            else:
                                other_repo += 1
                    # If short_name saturated LIMIT 200, scale multiplicity by total matching short_name rows
                    if len(cands) == 200 and same_total > 0:
                        tot_short = int(
                            lconn.execute(
                                "SELECT COUNT(*) FROM decls_index WHERE short_name = ?",
                                (short,),
                            ).fetchone()[0]
                            or 200
                        )
                        est_mult = max(float(same_total), (same_total / 200.0) * tot_short)
                    else:
                        est_mult = float(max(1, same_total))
                    total_probed += 1
                    multiplicity_inv_sum += 1.0 / est_mult
                    if same_repo > 1:
                        has_intra_dup += 1
                    if other_repo > 0:
                        has_cross_dup += 1

            # Horvitz-Thompson / Hansen-Hurwitz estimator of unique fraction: E[1 / m(x)] = |U| / N !
            ht_unique_ratio = (multiplicity_inv_sum / total_probed) if total_probed > 0 else 1.0
            # Approximate standard error of bounded [0, 1] mean (conservative <= 0.5 / sqrt(n))
            ht_se = 0.5 / math.sqrt(max(total_probed, 1))
            est_unique_total = int(round(total_decls * ht_unique_ratio))

            # Sample-only collision stats
            g_nsig_counts = Counter(decl_name_sig_fingerprint(n, k, t, c) for n, k, t, c, _ in g_rows)
            global_sample_summary = {
                "mode": "horvitz_thompson_probe",
                "total_raw_decls": total_decls,
                "global_sample_size": len(g_rows),
                "sample_unique_name_sig_ratio": round(len(g_nsig_counts) / max(len(g_rows), 1), 4),
                "multiplicity_probe_n": total_probed,
                "estimated_unique_ratio": round(ht_unique_ratio, 4),
                "estimated_unique_ratio_ci95": [
                    round(max(0.0, ht_unique_ratio - 1.96 * ht_se), 4),
                    round(min(1.0, ht_unique_ratio + 1.96 * ht_se), 4),
                ],
                "estimated_unique_decls": est_unique_total,
                "estimated_duplicate_decls": total_decls - est_unique_total,
                "fraction_with_intra_repo_duplicate": round(has_intra_dup / max(total_probed, 1), 4),
                "fraction_with_cross_repo_duplicate": round(has_cross_dup / max(total_probed, 1), 4),
            }

        dedup_conc = compute_concentration_stats(est_unique_by_repo)

        return {
            "declaration_concentration": decl_conc,
            "parsed_files_concentration": parsed_file_conc,
            "post_top_repo_dedup_concentration": dedup_conc,
            "top_repo_duplication_profiles": top_repo_profiles,
            "global_duplication_summary": global_sample_summary,
            "elapsed_sec": round(time.monotonic() - t0, 2),
        }
    finally:
        dconn.close()
        if lconn is not None:
            lconn.close()


def run_audit(
    repo_root: Path,
    *,
    decls_db: Path | None = None,
    lookup_db: Path | None = None,
    top_repos: int = 30,
    per_repo_sample: int = 2000,
    global_sample: int = 10000,
) -> dict[str, Any]:
    """Run full corpus concentration, mirror/containment, and declaration-deduplication audit."""
    repos_doc = read_json(repo_root / "api" / "repos.json", {}) or {}
    repos_list = repos_doc.get("repositories") or []
    file_counts = {
        str(r["full_name"]): int(r.get("formal_files") or 0)
        for r in repos_list
        if isinstance(r, dict) and r.get("full_name")
    }
    lean4_file_counts = {
        str(r["full_name"]): int(r.get("formal_files") or 0)
        for r in repos_list
        if isinstance(r, dict) and r.get("full_name") and r.get("proof_assistant") == "lean4"
    }

    catalog_file_conc = compute_concentration_stats(file_counts)
    lean4_file_conc = compute_concentration_stats(lean4_file_counts)

    # Mirror & asymmetric containment audit on lean-content.json.gz
    fps = ContentIndex.load(repo_root)
    mirror_audit = ContentIndex.audit_catalog(fps) if fps else {
        "fingerprinted_repos": 0,
        "eligible_repos": 0,
        "exact_duplicate_group_count": 0,
        "near_duplicate_pair_count": 0,
        "subset_mirror_pair_count": 0,
        "superset_aggregator_count": 0,
        "flagged_overlap_repo_count": 0,
        "flagged_overlap_repos": [],
    }
    mirror_audit["catalog_coverage_ratio"] = round(
        len(fps) / max(len(lean4_file_counts) or len(file_counts), 1), 4
    )

    # Declaration-level audit if decls_db exists
    eff_decls = decls_db
    if eff_decls is None:
        cand = repo_root / ".cache" / "gigalean_decls.db"
        if cand.is_file():
            eff_decls = cand
    decl_audit: dict[str, Any] | None = None
    if eff_decls is not None and eff_decls.is_file():
        eff_lookup = lookup_db
        if eff_lookup is None:
            for name in ("lookup.db", f"{eff_decls.stem}_lookup.db"):
                c = eff_decls.parent / name
                if c.is_file():
                    eff_lookup = c
                    break
        decl_audit = _audit_decls_duplication(
            eff_decls,
            eff_lookup,
            top_repos_to_profile=top_repos,
            per_repo_sample=per_repo_sample,
            global_sample=global_sample,
        )

    return {
        "audited_at_utc": utcnow_iso(),
        "catalog_file_concentration": catalog_file_conc,
        "lean4_file_concentration": lean4_file_conc,
        "repository_mirror_audit": mirror_audit,
        "declaration_audit": decl_audit,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit GigaLean concentration, mirrors, and declaration duplication.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--decls-db", type=Path, default=None)
    parser.add_argument("--lookup-db", type=Path, default=None)
    parser.add_argument("--top-repos", type=int, default=30)
    parser.add_argument("--per-repo-sample", type=int, default=2000)
    parser.add_argument("--global-sample", type=int, default=10000)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path")
    args = parser.parse_args(argv)

    report = run_audit(
        args.root.resolve(),
        decls_db=args.decls_db.resolve() if args.decls_db else None,
        lookup_db=args.lookup_db.resolve() if args.lookup_db else None,
        top_repos=args.top_repos,
        per_repo_sample=args.per_repo_sample,
        global_sample=args.global_sample,
    )
    if args.out:
        write_json(args.out.resolve(), report)
        print(f"Wrote audit report to {args.out.resolve()}", flush=True)
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
