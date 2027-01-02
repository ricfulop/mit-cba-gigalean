#!/usr/bin/env python3
"""Build or update GigaLean's local compiled `.olean` elaborated-type index (`compiled_types.db`).

Extracts kernel-elaborated types, conclusions, and exact kernel constant dependencies
(`Expr.getUsedConstants`) from ANY compiled Lean 4 library — core `Init`/`Std`/`Lean`,
Mathlib, Batteries, Physlib, FLT, or arbitrary community Lake projects — and writes an
immutable-read-ready SQLite sidecar usable by `GigaLeanLoogleEngine` and `get_decl`.

Examples:
  # Extract selected core Lean 4 modules into compiled_types.db
  python3 scripts/build_compiled_types_index.py \
      --module Init.Data.Nat.Gcd --module Init.Data.List.Lemmas \
      --repo leanprover/lean4 \
      --output /tmp/compiled_types.db

  # Extract all compiled modules from a built Lake project
  python3 scripts/build_compiled_types_index.py \
      --lake-dir /path/to/my-lean-project \
      --repo owner/my-lean-project \
      --output /path/to/compiled_types.db

  # Build from pre-extracted JSONL shards
  python3 scripts/build_compiled_types_index.py \
      --from-jsonl shard1.jsonl --from-jsonl shard2.jsonl \
      --output compiled_types.db
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if sys.path[:1] != [str(REPO_ROOT)]:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.compiled_types import (  # noqa: E402
    DEFAULT_MATHLIB_POOL_PACKAGES,
    build_compiled_types_db,
    discover_lake_olean_modules,
    extract_olean_records,
    find_lean_binary_and_sysroot,
    index_cslib_pool_compiled_types,
    index_gcs_t0_pools,
    index_lake_pool_compiled_types,
    index_lean_core_compiled_types,
    index_ready_cslib_pools,
    index_ready_t0_pools,
    iter_jsonl_records,
    upsert_compiled_records,
    upsert_compiled_records_atomic,
)


def _discover_lake_olean_modules(
    lake_dir: Path,
    *,
    package_name: str | None = None,
    module_prefix: str | None = None,
) -> tuple[list[Path], list[str], str, str]:
    """Backwards-compatible wrapper around `gigalean.compiled_types.discover_lake_olean_modules`."""
    return discover_lake_olean_modules(lake_dir, package_name=package_name, module_prefix=module_prefix)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build GigaLean compiled `.olean` elaborated-type SQLite index")
    parser.add_argument("--output", "-o", required=True, help="Output SQLite path (e.g. compiled_types.db)")
    parser.add_argument("--append", action="store_true", help="Upsert into an existing DB instead of replacing atomically")
    parser.add_argument("--module", action="append", default=[], help="Lean module name to extract (repeatable)")
    parser.add_argument("--lake-dir", default="", help="Built Lake project root containing .lake/build/lib/lean")
    parser.add_argument("--package", default="", help="Optional dependency package inside --lake-dir/.lake/packages/<name> (e.g. cslib)")
    parser.add_argument("--module-prefix", default="", help="Optional module prefix filter when scanning --lake-dir (e.g. Cslib)")
    parser.add_argument("--cslib-pool", default="", help="Built CSLib .olean pool or cslib-using Lake dir to index as leanprover/cslib")
    parser.add_argument("--mathlib-pool", default="", help="Built Mathlib .olean pool directory to index Mathlib + companion packages")
    parser.add_argument("--packages", default="", help="Comma-separated Lake packages to extract from --mathlib-pool / pool sweeps (default: mathlib,batteries,aesop,qq,importgraph,proofwidgets,plausible)")
    parser.add_argument("--lean-core", action="store_true", help="Extract Lean 4 core Init/Std/Lean elaborated types from sysroot")
    parser.add_argument("--from-t0-cslib-pools", action="store_true", help="Sweep all ready CSLib .olean pools from T0 pools dir / receipts DB")
    parser.add_argument("--from-t0-pools", action="store_true", help="Sweep Lean core + ready Mathlib & CSLib .olean pools from local T0 pools dir / receipts DB")
    parser.add_argument("--from-gcs-pools", default="", help="GCS pool bucket URI (e.g. gs://yoloneer-gigalean-t0-pools) to restore top pre-warmed pools and build compiled_types.db")
    parser.add_argument("--platform", default="", help="Optional GCS pool platform tag (e.g. linux-x86_64)")
    parser.add_argument("--work-dir", default="", help="Optional scratch directory for --from-gcs-pools pool extraction")
    parser.add_argument("--no-lean-core", action="store_true", help="Skip Lean core sysroot extraction during --from-t0-pools / --from-gcs-pools")
    parser.add_argument("--no-mathlib", action="store_true", help="Skip Mathlib pool extraction during --from-t0-pools / --from-gcs-pools")
    parser.add_argument("--no-cslib", action="store_true", help="Skip CSLib pool extraction during --from-t0-pools / --from-gcs-pools")
    parser.add_argument("--max-mathlib-pools", type=int, default=1, help="Max Mathlib pools to extract during pool sweeps (default 1)")
    parser.add_argument("--max-cslib-pools", type=int, default=1, help="Max CSLib pools to extract during pool sweeps (default 1)")
    parser.add_argument("--t0-db", default="", help="Path to t0_receipts.db (used with --from-t0-pools / --from-t0-cslib-pools)")
    parser.add_argument("--pools-dir", default="", help="Path to T0 base pools directory (used with --from-t0-pools / --from-t0-cslib-pools)")
    parser.add_argument("--search-path", action="append", default=[], help="Additional .olean search path (repeatable)")
    parser.add_argument("--from-jsonl", action="append", default=[], help="Pre-extracted JSONL file(s) to ingest")
    parser.add_argument("--repo", default="", help="Repository owner/name tag (e.g. leanprover/lean4)")
    parser.add_argument("--commit", default="", help="Commit SHA tag")
    parser.add_argument("--toolchain", default="", help="Lean toolchain tag (e.g. leanprover/lean4:v4.37.1)")
    parser.add_argument("--lean-bin", default="", help="Explicit path to lean binary")
    parser.add_argument("--sysroot", default="", help="Explicit Lean sysroot directory")
    parser.add_argument("--include-deps", action="store_true", help="Also extract transitive imported modules")
    parser.add_argument("--max-decls", type=int, default=0, help="Optional cap on extracted declarations per run")
    parser.add_argument("--batch-size", type=int, default=32, help="Modules per lean invocation (default 32)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel extractor worker processes for pool/core sweeps (default 4)")
    parser.add_argument("--no-atomic", action="store_true", help="Mutate existing DB in-place on --append instead of atomic copy-on-write os.replace")
    args = parser.parse_args(argv)

    lean_bin_opt = Path(args.lean_bin).resolve() if args.lean_bin else None
    sysroot_opt = Path(args.sysroot).resolve() if args.sysroot else None
    atomic_swap = not bool(args.no_atomic)
    pkg_list = [p.strip() for p in (args.packages or "").split(",") if p.strip()] or None

    if args.from_gcs_pools:
        res = index_gcs_t0_pools(
            args.from_gcs_pools,
            Path(args.output),
            platform_tag=args.platform or None,
            toolchain_filter=args.toolchain,
            include_core=not args.no_lean_core,
            include_mathlib=not args.no_mathlib,
            include_cslib=not args.no_cslib,
            max_mathlib_pools=args.max_mathlib_pools,
            max_cslib_pools=args.max_cslib_pools,
            packages=pkg_list or DEFAULT_MATHLIB_POOL_PACKAGES,
            work_dir=args.work_dir or None,
            append=args.append,
            atomic=atomic_swap,
            workers=args.workers,
            batch_size=args.batch_size,
            max_decls=args.max_decls,
            lean_bin=lean_bin_opt,
            sysroot=sysroot_opt,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    if args.from_t0_pools:
        from gigalean.t0_corpus import resolve_t0_receipts_db_path
        from gigalean.t0_pools import resolve_t0_pools_dir

        t0_p = Path(args.t0_db).resolve() if args.t0_db else resolve_t0_receipts_db_path(REPO_ROOT)
        pools_p = Path(args.pools_dir).resolve() if args.pools_dir else resolve_t0_pools_dir(REPO_ROOT)
        res = index_ready_t0_pools(
            t0_p,
            pools_p,
            Path(args.output),
            include_core=not args.no_lean_core,
            include_mathlib=not args.no_mathlib,
            include_cslib=not args.no_cslib,
            max_mathlib_pools=args.max_mathlib_pools,
            max_cslib_pools=args.max_cslib_pools,
            toolchain_filter=args.toolchain,
            packages=pkg_list or DEFAULT_MATHLIB_POOL_PACKAGES,
            append=args.append,
            atomic=atomic_swap,
            workers=args.workers,
            batch_size=args.batch_size,
            max_decls=args.max_decls,
            lean_bin=lean_bin_opt,
            sysroot=sysroot_opt,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    if args.lean_core:
        res = index_lean_core_compiled_types(
            Path(args.output),
            repo=args.repo or "leanprover/lean4",
            toolchain=args.toolchain,
            modules=list(args.module) or None,
            append=args.append,
            atomic=atomic_swap,
            workers=args.workers,
            batch_size=args.batch_size,
            max_decls=args.max_decls,
            lean_bin=lean_bin_opt,
            sysroot=sysroot_opt,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    if args.mathlib_pool:
        res = index_lake_pool_compiled_types(
            Path(args.mathlib_pool),
            Path(args.output),
            packages=pkg_list or DEFAULT_MATHLIB_POOL_PACKAGES,
            repo=args.repo,
            commit_sha=args.commit,
            toolchain=args.toolchain,
            modules=list(args.module) or None,
            module_prefix=args.module_prefix,
            append=args.append,
            atomic=atomic_swap,
            include_deps=args.include_deps,
            max_decls=args.max_decls,
            batch_size=args.batch_size,
            workers=args.workers,
            lean_bin=lean_bin_opt,
            sysroot=sysroot_opt,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    if args.cslib_pool:
        res = index_cslib_pool_compiled_types(
            Path(args.cslib_pool),
            Path(args.output),
            repo=args.repo or "leanprover/cslib",
            commit_sha=args.commit,
            toolchain=args.toolchain,
            modules=list(args.module) or None,
            module_prefix=args.module_prefix or "Cslib",
            append=args.append,
            atomic=atomic_swap,
            include_deps=args.include_deps,
            max_decls=args.max_decls,
            batch_size=args.batch_size,
            workers=args.workers,
            lean_bin=lean_bin_opt,
            sysroot=sysroot_opt,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    if args.from_t0_cslib_pools:
        from gigalean.t0_corpus import resolve_t0_receipts_db_path
        from gigalean.t0_pools import resolve_t0_pools_dir

        t0_p = Path(args.t0_db).resolve() if args.t0_db else resolve_t0_receipts_db_path(REPO_ROOT)
        pools_p = Path(args.pools_dir).resolve() if args.pools_dir else resolve_t0_pools_dir(REPO_ROOT)
        res = index_ready_cslib_pools(
            t0_p,
            pools_p,
            Path(args.output),
            append=args.append,
            module_prefix=args.module_prefix or "Cslib",
            batch_size=args.batch_size,
            max_decls=args.max_decls,
            lean_bin=lean_bin_opt,
            sysroot=sysroot_opt,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    records: list[dict[str, Any]] = []
    if args.from_jsonl:
        records.extend(iter_jsonl_records(args.from_jsonl))

    search_paths: list[Path] = [Path(p).resolve() for p in args.search_path]
    modules: list[str] = list(args.module)
    toolchain = args.toolchain
    commit_sha = args.commit

    if args.lake_dir:
        l_sp, l_mods, l_tc, l_sha = _discover_lake_olean_modules(
            Path(args.lake_dir),
            package_name=args.package or None,
            module_prefix=args.module_prefix or None,
        )
        search_paths.extend(l_sp)
        if not modules:
            modules.extend(l_mods)
        if not toolchain:
            toolchain = l_tc
        if not commit_sha:
            commit_sha = l_sha

    if modules:
        lean_bin = Path(args.lean_bin).resolve() if args.lean_bin else None
        sysroot = Path(args.sysroot).resolve() if args.sysroot else None
        if not toolchain:
            _, detected_sr = find_lean_binary_and_sysroot()
            if detected_sr is not None:
                toolchain = detected_sr.name.replace("---", ":").replace("--", "/")

        step = max(1, int(args.batch_size))
        for off in range(0, len(modules), step):
            chunk = modules[off : off + step]
            extracted = extract_olean_records(
                chunk,
                repo=args.repo,
                commit_sha=commit_sha,
                toolchain=toolchain,
                search_paths=search_paths,
                include_deps=args.include_deps,
                max_decls=args.max_decls,
                lean_bin=lean_bin,
                sysroot=sysroot,
            )
            records.extend(extracted)
            print(f"[compiled-types] extracted {len(extracted)} decls from {len(chunk)} module(s)", file=sys.stderr)

    if not records:
        print("Error: no declarations extracted or provided.", file=sys.stderr)
        return 1

    out_path = Path(args.output).resolve()
    if args.append:
        meta = upsert_compiled_records_atomic(out_path, records) if atomic_swap else upsert_compiled_records(out_path, records)
    else:
        meta = build_compiled_types_db(out_path, records)
    print(json.dumps({"ok": True, "output": str(out_path), **meta}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
