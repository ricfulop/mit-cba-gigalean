#!/usr/bin/env python3
"""Track B Concurrency, Latency, Consistency, and Shard Verification Benchmark.

Tests all quantitative acceptance gates against a local uvicorn or live https://api.gigalean.org:
1. Concurrency ramp w in (1, 2, 16, 64), >=200 mixed requests:
   - 0 "database is locked"
   - 0 HTTP 5xx
   - 0 stale_snapshot
2. Server-Timing: db latency budgets:
   - Exact/qualified typesearch: p50 <= 5 ms, p95 <= 20 ms
   - Short-name & conclusion-pattern typesearch: p50 <= 30 ms, p95 <= 100 ms
   - POST /api/v1/decls/batch (50 names): p50 <= 15 ms
3. Consistency, recall & bulk shard checks:
   - typesearch and read_decls agree on exact (snapshot_id, commit_sha) for leanprover/lean4
   - "List.map_append" returns public List.map_append
   - exclude_private=true filters private Init.Omega.IntList collisions on List.length_map
   - GET /api/v1/shards/leanprover/lean4/<commit>.jsonl.gz streams cleanly with matching SHA-256
     and contains Nat.lt_of_le_of_lt (src/Init/Prelude.lean)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import hashlib
import json
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_DB_DUR_RE = re.compile(r"db;dur=([0-9.]+)")
_TOT_DUR_RE = re.compile(r"total;dur=([0-9.]+)")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def _req(
    base_url: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    api_key: str = "",
    timeout: float = 30.0,
) -> tuple[int, dict[str, str], bytes, float]:
    url = base_url.rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": "gigalean-track-b-bench/1.0", "Accept": "application/json"}
    if api_key:
        headers["X-GigaLean-Key"] = api_key
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, body, round((time.monotonic() - t0) * 1000.0, 2)
    except urllib.error.HTTPError as exc:
        body = exc.read()
        hdrs = {k.lower(): v for k, v in exc.headers.items()}
        return exc.code, hdrs, body, round((time.monotonic() - t0) * 1000.0, 2)


def _parse_server_timing(hdrs: dict[str, str]) -> tuple[float | None, float | None]:
    st = hdrs.get("server-timing", "")
    m_db = _DB_DUR_RE.search(st)
    m_tot = _TOT_DUR_RE.search(st)
    return (float(m_db.group(1)) if m_db else None, float(m_tot.group(1)) if m_tot else None)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Track B verification & concurrency benchmark.")
    parser.add_argument("--base-url", default="https://api.gigalean.org")
    parser.add_argument("--api-key", default="", help="Optional X-GigaLean-Key header")
    parser.add_argument("--workers", nargs="*", type=int, default=[1, 2, 16, 64])
    parser.add_argument("--requests-per-level", type=int, default=200)
    parser.add_argument("--skip-shard", action="store_true")
    parser.add_argument("--vbm-write-key", default="", help="Optional X-GigaLean-Key to also exercise live VBM writes")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    report: dict[str, Any] = {"base_url": base, "gates": {}, "passed": True}

    def _gate(name: str, ok: bool, detail: Any) -> None:
        report["gates"][name] = {"ok": ok, "detail": detail}
        if not ok:
            report["passed"] = False
        tag = "PASS" if ok else "FAIL"
        print(f"[{tag}] {name}: {detail}", flush=True)

    # 1. Consistency & recall checks
    st_l, hdr_l, body_l, _ = _req(
        base,
        "GET",
        "/api/v1/typesearch",
        params={"q": '"List.map_append"', "repo": "leanprover/lean4", "include_upstream": "false"},
        api_key=args.api_key,
    )
    doc_l = json.loads(body_l) if st_l == 200 else {}
    hits_l = doc_l.get("hits") or []
    map_hit = next((h for h in hits_l if h.get("name") == "List.map_append" and not h.get("is_private")), None)
    _gate(
        "recall_list_map_append",
        st_l == 200 and map_hit is not None and bool(map_hit.get("source_header")),
        {
            "status": st_l,
            "snapshot_id": hdr_l.get("x-snapshot-id"),
            "commit_sha": map_hit.get("commit_sha") if map_hit else None,
            "module": map_hit.get("module") if map_hit else None,
            "has_source_header": bool(map_hit.get("source_header")) if map_hit else False,
        },
    )

    lean4_sha = (map_hit or {}).get("commit_sha") or (map_hit or {}).get("head_sha")
    ts_snap_id = hdr_l.get("x-snapshot-id")

    st_rd, hdr_rd, body_rd, _ = _req(
        base,
        "GET",
        "/api/v1/decls",
        params={"repo": "leanprover/lean4", "path": "src/Init/Prelude.lean", "max_decls": "50"},
        api_key=args.api_key,
    )
    doc_rd = json.loads(body_rd) if st_rd == 200 else {}
    rd_sha = doc_rd.get("commit_sha") or doc_rd.get("head_sha")
    rd_snap_id = hdr_rd.get("x-snapshot-id")
    _gate(
        "cross_endpoint_commit_consistency",
        st_rd == 200 and bool(lean4_sha) and lean4_sha == rd_sha and ts_snap_id == rd_snap_id,
        {
            "typesearch_sha": lean4_sha,
            "read_decls_sha": rd_sha,
            "typesearch_snapshot_id": ts_snap_id,
            "read_decls_snapshot_id": rd_snap_id,
        },
    )

    # Private filtering check on List.length_map
    st_priv, _, body_priv, _ = _req(
        base,
        "GET",
        "/api/v1/typesearch",
        params={
            "q": '"List.length_map"',
            "repo": "leanprover/lean4",
            "exclude_private": "true",
            "include_upstream": "false",
        },
        api_key=args.api_key,
    )
    priv_hits = (json.loads(body_priv).get("hits") or []) if st_priv == 200 else []
    has_omega_collision = any("Omega.IntList" in str(h.get("module") or "") or h.get("is_private") for h in priv_hits)
    _gate(
        "exclude_private_list_length_map",
        st_priv == 200 and len(priv_hits) > 0 and not has_omega_collision,
        {"status": st_priv, "hits": len(priv_hits), "omega_private_collision": has_omega_collision},
    )

    # 2. Latency profiles (serial warm measurements for clean Server-Timing: db)
    def _measure_db(label: str, method: str, path: str, params: dict[str, Any] | None = None, body: Any = None, n: int = 15) -> dict[str, float]:
        db_vals: list[float] = []
        rtt_vals: list[float] = []
        # 2 warmup calls
        for _ in range(2):
            _req(base, method, path, params=params, json_body=body, api_key=args.api_key)
        for _ in range(n):
            st, hdrs, _, rtt = _req(base, method, path, params=params, json_body=body, api_key=args.api_key)
            if st == 200:
                db_ms, _ = _parse_server_timing(hdrs)
                if db_ms is not None:
                    db_vals.append(db_ms)
                rtt_vals.append(rtt)
        return {
            "n": len(db_vals),
            "db_p50_ms": _pct(db_vals, 50),
            "db_p95_ms": _pct(db_vals, 95),
            "rtt_p50_ms": _pct(rtt_vals, 50),
        }

    q_nat = _measure_db("qualified_nat_add_comm", "GET", "/api/v1/typesearch", {"q": '"Nat.add_comm"', "include_upstream": "false"})
    q_list = _measure_db("qualified_list_map_append", "GET", "/api/v1/typesearch", {"q": '"List.map_append"', "include_upstream": "false"})
    q_short = _measure_db("short_add_comm", "GET", "/api/v1/typesearch", {"q": '"add_comm"', "include_upstream": "false"})
    q_concl = _measure_db("conclusion_add_comm", "GET", "/api/v1/typesearch", {"q": "|- _ + _ = _ + _", "include_upstream": "false"})

    batch_items = [
        {"repo": "leanprover/lean4", "qualified_name": nm}
        for nm in [
            "Nat.add_comm", "Nat.add_assoc", "Nat.mul_comm", "Nat.mul_assoc", "Nat.zero_add",
            "Nat.add_zero", "Nat.lt_of_le_of_lt", "Nat.le_trans", "Nat.succ_le_succ", "Nat.le_refl",
            "List.map_append", "List.length_map", "List.length_append", "List.reverse_reverse", "List.map_id",
            "List.map_map", "List.append_nil", "List.nil_append", "List.append_assoc", "List.length_nil",
            "List.length_cons", "List.mem_append", "List.mem_map", "List.filter_append", "List.foldl_append",
        ] * 2
    ]
    q_batch = _measure_db("batch_50", "POST", "/api/v1/decls/batch", body={"items": batch_items})

    _gate(
        "latency_qualified_nat_add_comm",
        q_nat["n"] > 0 and q_nat["db_p50_ms"] <= 5.0 and q_nat["db_p95_ms"] <= 20.0,
        q_nat,
    )
    _gate(
        "latency_qualified_list_map_append",
        q_list["n"] > 0 and q_list["db_p50_ms"] <= 5.0 and q_list["db_p95_ms"] <= 20.0,
        q_list,
    )
    _gate(
        "latency_short_add_comm",
        q_short["n"] > 0 and q_short["db_p50_ms"] <= 30.0 and q_short["db_p95_ms"] <= 100.0,
        q_short,
    )
    _gate(
        "latency_conclusion_pattern",
        q_concl["n"] > 0 and q_concl["db_p50_ms"] <= 30.0 and q_concl["db_p95_ms"] <= 100.0,
        q_concl,
    )
    _gate(
        "latency_batch_50",
        q_batch["n"] > 0 and q_batch["db_p50_ms"] <= 15.0,
        q_batch,
    )

    # 3. Bulk repo shard check
    if not args.skip_shard and lean4_sha:
        t_sh = time.monotonic()
        st_sh, hdr_sh, gz_bytes, rtt_sh = _req(
            base,
            "GET",
            f"/api/v1/shards/leanprover/lean4/{lean4_sha}.jsonl.gz",
            api_key=args.api_key,
            timeout=120.0,
        )
        sec_sh = round(time.monotonic() - t_sh, 2)
        actual_sha = hashlib.sha256(gz_bytes).hexdigest() if st_sh == 200 else ""
        hdr_sha = hdr_sh.get("x-content-sha256", "")
        has_lt = False
        decl_cnt = 0
        if st_sh == 200 and gz_bytes:
            for ln in gzip.decompress(gz_bytes).decode("utf-8").splitlines():
                if not ln.strip():
                    continue
                decl_cnt += 1
                if not has_lt and '"Nat.lt_of_le_of_lt"' in ln and "Init/Prelude.lean" in ln:
                    has_lt = True
        _gate(
            "bulk_shard_leanprover_lean4",
            st_sh == 200 and actual_sha == hdr_sha and has_lt and decl_cnt > 0,
            {
                "status": st_sh,
                "sec": sec_sh,
                "gz_mb": round(len(gz_bytes) / 1e6, 2),
                "decls": decl_cnt,
                "sha256_match": actual_sha == hdr_sha,
                "has_nat_lt_of_le_of_lt": has_lt,
            },
        )

    # 4. Concurrency ramp: w = 1, 2, 16, 64
    mixed_calls: list[tuple[str, str, dict[str, Any] | None, Any]] = [
        ("GET", "/api/v1/typesearch", {"q": '"Nat.add_comm"', "include_upstream": "false"}, None),
        ("GET", "/api/v1/typesearch", {"q": '"List.map_append"', "include_upstream": "false"}, None),
        ("GET", "/api/v1/typesearch", {"q": '"add_comm"', "include_upstream": "false"}, None),
        ("GET", "/api/v1/typesearch", {"q": "|- _ + _ = _ + _", "include_upstream": "false"}, None),
        ("GET", "/api/v1/search", {"q": "Nat add_comm", "limit": "10"}, None),
        ("POST", "/api/v1/decls/batch", None, {"items": batch_items[:10]}),
        ("GET", "/api/v1/decls", {"repo": "leanprover/lean4", "path": "src/Init/Prelude.lean", "max_decls": "50"}, None),
    ]

    for w in args.workers:
        n_reqs = max(args.requests_per_level, w * 4)
        locks = 0
        err_5xx = 0
        stale = 0
        other_err = 0
        db_vals: list[float] = []
        rtt_vals: list[float] = []

        def _do(i: int) -> tuple[int, str, float | None, float]:
            if args.vbm_write_key and i % 40 == 0:
                st, hdrs, body, rtt = _req(
                    base,
                    "POST",
                    "/api/v1/vbm/blocks",
                    json_body={
                        "block_id": f"vbm:bench-{w}-{i}",
                        "statement_title": f"Bench{w}_{i}",
                        "lean_statement": "theorem bench_ok : True := trivial",
                        "dependencies": [
                            {"repo": "leanprover/lean4", "path": "src/Init/Prelude.lean", "pinned_sha": lean4_sha or "0" * 40}
                        ],
                    },
                    api_key=args.vbm_write_key,
                )
            else:
                m, p, qs, jb = mixed_calls[i % len(mixed_calls)]
                st, hdrs, body, rtt = _req(base, m, p, params=qs, json_body=jb, api_key=args.api_key)
            db_ms, _ = _parse_server_timing(hdrs)
            return st, body[:400].decode("utf-8", errors="ignore"), db_ms, rtt

        t_w = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=w) as ex:
            for st, txt, db_ms, rtt in ex.map(_do, range(n_reqs)):
                if "database is locked" in txt.lower():
                    locks += 1
                if "stale_snapshot" in txt.lower():
                    stale += 1
                if st >= 500:
                    err_5xx += 1
                elif st not in (200, 201):
                    other_err += 1
                if db_ms is not None:
                    db_vals.append(db_ms)
                rtt_vals.append(rtt)
        elapsed = round(time.monotonic() - t_w, 2)
        _gate(
            f"concurrency_w{w}",
            locks == 0 and err_5xx == 0 and stale == 0 and other_err == 0,
            {
                "workers": w,
                "requests": n_reqs,
                "elapsed_sec": elapsed,
                "rps": round(n_reqs / max(elapsed, 0.01), 1),
                "locks": locks,
                "err_5xx": err_5xx,
                "stale_snapshot": stale,
                "other_err": other_err,
                "db_p50_ms": _pct(db_vals, 50),
                "db_p95_ms": _pct(db_vals, 95),
                "rtt_p50_ms": _pct(rtt_vals, 50),
                "rtt_p95_ms": _pct(rtt_vals, 95),
            },
        )

    print("\n=== SUMMARY ===", flush=True)
    print(json.dumps(report, indent=2), flush=True)
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
