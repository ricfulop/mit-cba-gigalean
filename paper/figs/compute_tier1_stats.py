#!/usr/bin/env python3
"""Compute audited Tier 1 paper-clustered CIs, Holm adjustments, and amortization ledgers.

Reads the 27 Spark v3 raw JSONL run directories and writes
`paper/snapshot_20261211/tier1_stats_and_amortization.json`.
"""

from __future__ import annotations

import json
import pathlib
import random
import re
from collections import defaultdict
from math import comb
from typing import Any

ARTIFACTS_DIR = pathlib.Path(
    "/Users/ricfulop/.local/share/openresearch/files/scratch-d9c7b0d2/gigalean-paper-eval"
)
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
OUT_PATH = REPO_ROOT / "paper" / "snapshot_20261211" / "tier1_stats_and_amortization.json"
MODELS: tuple[str, ...] = ("opus", "gpt62", "neon")


def load_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def cluster_rate_ci(
    items: list[tuple[str, int]],
    *,
    seed: int = 42,
    n_boot: int = 10000,
) -> dict[str, Any]:
    """Compute exact pass count/rate and paper-clustered bootstrap 95% CI."""
    by_paper: dict[str, list[int]] = defaultdict(list)
    for paper, passed in items:
        by_paper[paper].append(int(bool(passed)))
    papers = sorted(by_paper)
    p_data = [(len(by_paper[p]), sum(by_paper[p])) for p in papers]
    n_tot = sum(cnt for cnt, _ in p_data)
    s_tot = sum(s for _, s in p_data)
    rng = random.Random(seed)
    m_p = len(p_data)
    boots: list[float] = []
    for _ in range(n_boot):
        nn = ss = 0
        for _ in range(m_p):
            cn, cs = p_data[rng.randrange(m_p)]
            nn += cn
            ss += cs
        boots.append(100.0 * ss / nn)
    boots.sort()
    return {
        "n": n_tot,
        "passes": s_tot,
        "papers": m_p,
        "pct": round(100.0 * s_tot / n_tot, 4),
        "cl_ci95": [round(boots[int(0.025 * n_boot)], 4), round(boots[int(0.975 * n_boot)], 4)],
    }


def cluster_diff_stats(
    pairs: list[tuple[str, int, int]],
    *,
    seed: int = 42,
    n_boot: int = 10000,
) -> dict[str, Any]:
    """Compute exact McNemar p, paper-clustered sign-flip p, and paper-clustered 95% diff CI."""
    n = len(pairs)
    a_sum = sum(a for _, a, _ in pairs)
    b_sum = sum(b for _, _, b in pairs)
    diff_pp = 100.0 * (a_sum - b_sum) / n
    wins = sum(1 for _, a, b in pairs if a == 1 and b == 0)
    losses = sum(1 for _, a, b in pairs if a == 0 and b == 1)
    k = wins + losses
    mcnemar_p = (
        sum(comb(k, i) for i in range(min(wins, losses) + 1)) * 2.0 / (2**k)
        if k
        else 1.0
    )

    by_paper: dict[str, list[int]] = defaultdict(list)
    for paper, a, b in pairs:
        by_paper[paper].append(int(a) - int(b))
    papers = sorted(by_paper)
    nz = [sum(by_paper[p]) for p in papers if sum(by_paper[p]) != 0]
    obs = abs(sum(nz))
    if not nz:
        cluster_p = 1.0
    elif len(nz) <= 18:
        ge = sum(
            1
            for mask in range(1 << len(nz))
            if abs(sum(v if (mask >> j) & 1 else -v for j, v in enumerate(nz))) >= obs
        )
        cluster_p = ge / (1 << len(nz))
    else:
        rng_p = random.Random(seed)
        r_perms = 20000
        ge = sum(
            1
            for _ in range(r_perms)
            if abs(sum(v if rng_p.random() < 0.5 else -v for v in nz)) >= obs
        )
        cluster_p = (ge + 1) / (r_perms + 1)

    rng_b = random.Random(seed)
    p_data = [(len(by_paper[p]), sum(by_paper[p])) for p in papers]
    m_p = len(p_data)
    boots: list[float] = []
    for _ in range(n_boot):
        num = den = 0
        for _ in range(m_p):
            cn, cs = p_data[rng_b.randrange(m_p)]
            num += cs
            den += cn
        boots.append(100.0 * num / den)
    boots.sort()

    return {
        "n": n,
        "papers": len(papers),
        "a_passes": a_sum,
        "b_passes": b_sum,
        "a_pct": round(100.0 * a_sum / n, 4),
        "b_pct": round(100.0 * b_sum / n, 4),
        "diff_pp": round(diff_pp, 4),
        "cl_ci95": [round(boots[int(0.025 * n_boot)], 4), round(boots[int(0.975 * n_boot)], 4)],
        "wins": wins,
        "losses": losses,
        "mcnemar_p": mcnemar_p,
        "cluster_p": cluster_p,
    }


def holm_bonferroni(entries: list[tuple[str, float]]) -> dict[str, float]:
    ordered = sorted(entries, key=lambda x: x[1])
    m = len(ordered)
    running_max = 0.0
    out: dict[str, float] = {}
    for idx, (key, raw_p) in enumerate(ordered):
        adj = min(1.0, max(running_max, raw_p * (m - idx)))
        running_max = adj
        out[key] = adj
    return out


def main() -> None:
    # 1. Discovery (Repository-cohort expansion T0..T3 vs A)
    hist_t3_a: list[tuple[str, int, int]] = []
    hist_t3_t0: list[tuple[str, int, int]] = []
    hist_t2_a: list[tuple[str, int, int]] = []
    for m in MODELS:
        rows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_hist_{m}" / "results.jsonl")
        by_c: dict[str, dict[str, tuple[str, int]]] = defaultdict(dict)
        for r in rows:
            cid = str(r.get("slice_id") or r.get("condition"))
            by_c[cid][r["task_id"]] = (r["paper"], int(bool(r["kernel_pass"])))
        for tid in sorted(by_c["T3_2026_12_08"]):
            p, t3 = by_c["T3_2026_12_08"][tid]
            hist_t3_a.append((p, t3, by_c["A_model_only"][tid][1]))
            hist_t3_t0.append((p, t3, by_c["T0_2024_01_01"][tid][1]))
            hist_t2_a.append((p, by_c["T2_2026_11_01"][tid][1], by_c["A_model_only"][tid][1]))

    # 2. Five-condition & Two-stage Composition
    r2_all_ea: list[tuple[str, int, int]] = []
    r2_all_eb: list[tuple[str, int, int]] = []
    r2_all_ec: list[tuple[str, int, int]] = []
    r2_all_ed: list[tuple[str, int, int]] = []
    r2_nm_ea: list[tuple[str, int, int]] = []
    r2_nm_eb: list[tuple[str, int, int]] = []
    r2_nm_ec: list[tuple[str, int, int]] = []
    r2_nm_ed: list[tuple[str, int, int]] = []
    for m in MODELS:
        rows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_r2_{m}" / "results.jsonl")
        by_c = defaultdict(dict)
        for r in rows:
            by_c[r["condition"]][r["task_id"]] = (r["paper"], r["stratum"], int(bool(r["kernel_pass"])))
        for tid in sorted(by_c["E_rlm_gigalean_vbm"]):
            p, st, e = by_c["E_rlm_gigalean_vbm"][tid]
            a = by_c["A_model_only"][tid][2]
            b = by_c["B_mathlib_search"][tid][2]
            c = by_c["C_gigalean_flat"][tid][2]
            d = by_c["D_rlm_gigalean"][tid][2]
            r2_all_ea.append((p, e, a))
            r2_all_eb.append((p, e, b))
            r2_all_ec.append((p, e, c))
            r2_all_ed.append((p, e, d))
            if st == "non_mathlib":
                r2_nm_ea.append((p, e, a))
                r2_nm_eb.append((p, e, b))
                r2_nm_ec.append((p, e, c))
                r2_nm_ed.append((p, e, d))

    # Option 2 two-stage Stage 2 & full chain
    opt2_s2_ed: list[tuple[str, int, int]] = []
    opt2_nm_s2_ed: list[tuple[str, int, int]] = []
    opt2_chain_ed: list[tuple[str, int, int]] = []
    for m in MODELS:
        rows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_opt2_{m}" / "results.jsonl")
        by_ac: dict[str, dict[str, dict[int, tuple[str, str, int]]]] = defaultdict(lambda: defaultdict(dict))
        for r in rows:
            stage = int(r.get("stage") or r.get("chain_pos") or 1)
            by_ac[r["arm"]][r["chain_id"]][stage] = (r["paper"], r["stratum"], int(bool(r["kernel_pass"])))
        for cid in sorted(by_ac["E_vbm"]):
            p, st, e2 = by_ac["E_vbm"][cid][2]
            _, _, d2 = by_ac["D_cold"][cid][2]
            e1 = by_ac["E_vbm"][cid][1][2]
            d1 = by_ac["D_cold"][cid][1][2]
            opt2_s2_ed.append((p, e2, d2))
            opt2_chain_ed.append((p, int(e1 and e2), int(d1 and d2)))
            if st == "non_mathlib":
                opt2_nm_s2_ed.append((p, e2, d2))

    # 3. Four-hop chains
    d4_ed: list[tuple[str, int, int]] = []
    d4_ec: list[tuple[str, int, int]] = []
    d4_h4_ed: list[tuple[str, int, int]] = []
    d4_h4_ec: list[tuple[str, int, int]] = []
    d4_curve_items: dict[str, dict[int, list[tuple[str, int]]]] = defaultdict(lambda: defaultdict(list))
    for m in MODELS:
        rows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_deep4_{m}" / "results.jsonl")
        by_ac = defaultdict(lambda: defaultdict(dict))
        paper_of: dict[str, str] = {}
        for r in rows:
            arm = str(r.get("arm") or r.get("condition"))
            hop = int(r["chain_pos"])
            passed = int(bool(r["kernel_pass"]))
            by_ac[arm][r["chain_id"]][hop] = passed
            paper_of[r["chain_id"]] = r["paper"]
            d4_curve_items[arm][hop].append((r["paper"], passed))
        for cid in sorted(by_ac["E_vbm"]):
            p = paper_of[cid]
            e_all = int(all(by_ac["E_vbm"][cid].get(h, 0) for h in (1, 2, 3, 4)))
            d_all = int(all(by_ac["D_cold"][cid].get(h, 0) for h in (1, 2, 3, 4)))
            c_all = int(all(by_ac["C_cold"][cid].get(h, 0) for h in (1, 2, 3, 4)))
            d4_ed.append((p, e_all, d_all))
            d4_ec.append((p, e_all, c_all))
            d4_h4_ed.append((p, by_ac["E_vbm"][cid][4], by_ac["D_cold"][cid][4]))
            d4_h4_ec.append((p, by_ac["E_vbm"][cid][4], by_ac["C_cold"][cid][4]))

    d4_pooled_curve = {
        arm: {f"hop_{h}": cluster_rate_ci(d4_curve_items[arm][h]) for h in (1, 2, 3, 4)}
        for arm in ("C_cold", "D_cold", "E_vbm")
    }

    # 4. Scaling K=0..8 & Transfer K=8 & Amortization
    sc_ea: list[tuple[str, int, int]] = []
    sc_ed: list[tuple[str, int, int]] = []
    sc_xfer_self: list[tuple[str, int, int]] = []
    sc_xfer_d: list[tuple[str, int, int]] = []
    sc_curve_items: dict[str, dict[int, list[tuple[str, int]]]] = defaultdict(lambda: defaultdict(list))
    self_by_m: dict[str, dict[str, tuple[str, int]]] = {}
    d8_by_m: dict[str, dict[str, tuple[str, int]]] = {}

    amort_per_model: dict[str, Any] = {}
    tot_wave_cost = tot_wave_pass = tot_wave_rows = 0
    tot_arm_cost: dict[str, float] = defaultdict(float)
    tot_arm_pass: dict[str, int] = defaultdict(int)
    tot_arm_n: dict[str, int] = defaultdict(int)

    for m in MODELS:
        wrows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_scaling_{m}" / "waves_results.jsonl")
        rrows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_scaling_{m}" / "results.jsonl")
        wcost = sum(float(r.get("cost_usd", 0) or 0) for r in wrows)
        wpass = sum(1 for r in wrows if r.get("kernel_pass"))
        tot_wave_cost += wcost
        tot_wave_pass += wpass
        tot_wave_rows += len(wrows)

        by_ak: dict[tuple[str, int], dict[str, tuple[str, int]]] = defaultdict(dict)
        for r in rrows:
            arm = r["arm"]
            k = int(r["k_waves"])
            passed = int(bool(r["kernel_pass"]))
            by_ak[(arm, k)][r["dag_id"]] = (r["paper"], passed)
            sc_curve_items[arm][k].append((r["paper"], passed))

        self_by_m[m] = by_ak[("E_vbm_accum", 8)]
        d8_by_m[m] = by_ak[("D_index_accum", 8)]
        for did in sorted(by_ak[("E_vbm_accum", 8)]):
            p, e = by_ak[("E_vbm_accum", 8)][did]
            sc_ea.append((p, e, by_ak[("A_fixed", 0)][did][1]))
            sc_ed.append((p, e, by_ak[("D_index_accum", 8)][did][1]))

        def _arm_cost(arm: str, k: int) -> dict[str, Any]:
            sub = [r for r in rrows if r["arm"] == arm and int(r["k_waves"]) == k]
            n_sub = len(sub)
            c_sub = sum(float(r.get("cost_usd", 0) or 0) for r in sub)
            p_sub = sum(1 for r in sub if r.get("kernel_pass"))
            return {
                "n": n_sub,
                "passes": p_sub,
                "pass_rate_pct": round(100.0 * p_sub / n_sub, 4),
                "total_cost_usd": round(c_sub, 4),
                "marginal_cost_per_dag_usd": round(c_sub / n_sub, 6),
                "marginal_cost_per_solve_usd": round(c_sub / p_sub, 6),
            }

        a0 = _arm_cost("A_fixed", 0)
        d8 = _arm_cost("D_index_accum", 8)
        e8 = _arm_cost("E_vbm_accum", 8)
        for key, st in (("A_fixed", a0), ("D_index_accum", d8), ("E_vbm_accum", e8)):
            tot_arm_cost[key] += st["total_cost_usd"]
            tot_arm_pass[key] += st["passes"]
            tot_arm_n[key] += st["n"]

        c_acc_dag = wcost / 25.0
        p_e = e8["passes"] / 25.0
        be_vs_a = c_acc_dag / (p_e * a0["marginal_cost_per_solve_usd"] - e8["marginal_cost_per_dag_usd"])
        be_vs_d_zero_build = c_acc_dag / (
            p_e * d8["marginal_cost_per_solve_usd"] - e8["marginal_cost_per_dag_usd"]
        )
        amort_per_model[m] = {
            "waves_solved": wpass,
            "waves_total": len(wrows),
            "wave_total_cost_usd": round(wcost, 4),
            "accum_cost_per_dag_usd": round(c_acc_dag, 4),
            "A_fixed": a0,
            "D_index_accum_k8": d8,
            "E_vbm_accum_k8": e8,
            "breakeven_tasks_vs_A_fixed": round(be_vs_a, 3),
            "breakeven_tasks_vs_D_if_D_zero_build": round(be_vs_d_zero_build, 3),
        }

    # Off-diagonal Scaling K=8 transfer + Sol-shared cross-model amortization
    sol_shared_runs: list[dict[str, Any]] = []
    sol_shared_runs.extend(
        r
        for r in load_jsonl(ARTIFACTS_DIR / "spark_v3_scaling_gpt62" / "results.jsonl")
        if r["arm"] == "E_vbm_accum" and int(r["k_waves"]) == 8
    )
    for donor in MODELS:
        for recip in MODELS:
            if donor == recip:
                continue
            rows = load_jsonl(ARTIFACTS_DIR / f"spark_v3_scaling_xfer_{donor}_to_{recip}" / "results.jsonl")
            if donor == "gpt62":
                sol_shared_runs.extend(rows)
            for r in rows:
                did = r["dag_id"]
                p, sp = self_by_m[recip][did]
                dp = d8_by_m[recip][did][1]
                xp = int(bool(r["kernel_pass"]))
                sc_xfer_self.append((p, xp, sp))
                sc_xfer_d.append((p, xp, dp))

    # Sol donor shared across 3 models (25 DAGs * 3 recipients = 75 capstone solves attempted)
    sol_wave_total = amort_per_model["gpt62"]["wave_total_cost_usd"]
    sol_shared_passes = sum(1 for r in sol_shared_runs if r.get("kernel_pass"))
    sol_shared_marginal_cost = sum(float(r.get("cost_usd", 0) or 0) for r in sol_shared_runs)
    sol_shared_dags = 25
    sol_accum_per_shared_dag_use = sol_wave_total / (sol_shared_dags * 3.0)  # shared once across 3 models per DAG!
    sol_shared_p = sol_shared_passes / len(sol_shared_runs)
    sol_shared_marginal_per_run = sol_shared_marginal_cost / len(sol_shared_runs)
    sol_shared_marginal_per_solve = sol_shared_marginal_cost / sol_shared_passes

    pooled_c_acc_dag = tot_wave_cost / 75.0
    pooled_a0_s = tot_arm_cost["A_fixed"] / tot_arm_pass["A_fixed"]
    pooled_d8_s = tot_arm_cost["D_index_accum"] / tot_arm_pass["D_index_accum"]
    pooled_e8_s = tot_arm_cost["E_vbm_accum"] / tot_arm_pass["E_vbm_accum"]
    pooled_d8_run = tot_arm_cost["D_index_accum"] / tot_arm_n["D_index_accum"]
    pooled_e8_run = tot_arm_cost["E_vbm_accum"] / tot_arm_n["E_vbm_accum"]
    pooled_p_d8 = tot_arm_pass["D_index_accum"] / tot_arm_n["D_index_accum"]
    pooled_p_e8 = tot_arm_pass["E_vbm_accum"] / tot_arm_n["E_vbm_accum"]

    be_pooled_vs_a = pooled_c_acc_dag / (pooled_p_e8 * pooled_a0_s - pooled_e8_run)
    be_pooled_vs_d_zero = pooled_c_acc_dag / (pooled_p_e8 * pooled_d8_s - pooled_e8_run)

    # Curve C_average(n) for n = 1..20 (n = downstream capstone tasks per DAG)
    curve_n = list(range(1, 21))
    amort_curves = {
        "n_downstream_tasks": curve_n,
        "A_fixed_usd_per_solve": [round(pooled_a0_s, 4) for _ in curve_n],
        "D_index_amortized_usd_per_solve": [
            round((pooled_c_acc_dag / n + pooled_d8_run) / pooled_p_d8, 4) for n in curve_n
        ],
        "E_vbm_amortized_usd_per_solve": [
            round((pooled_c_acc_dag / n + pooled_e8_run) / pooled_p_e8, 4) for n in curve_n
        ],
        # Cross-model sharing: building once with GPT-6.2-Sol ($0.6416/DAG) reduces per-use accumulation cost by M models;
        # evaluated over 1..20 downstream tasks amortized against GPT-6.2-Sol's build cost + pooled E marginal solve cost
        # AND empirical 3-model Sol-donor regime!
        "Sol_donor_3model_shared_usd_per_solve": [
            round(((sol_wave_total / 25.0) / (3.0 * n) + sol_shared_marginal_per_run) / sol_shared_p, 4)
            for n in curve_n
        ],
        "Sol_build_pooled_eval_usd_per_solve": [
            round(((sol_wave_total / 25.0) / n + pooled_e8_run) / pooled_p_e8, 4) for n in curve_n
        ],
    }

    # 5. Primary contrasts (5 pre-specified) + Secondary contrasts
    primary_raw = {
        "discovery_t3_vs_a": cluster_diff_stats(hist_t3_a),
        "r2_non_mathlib_e_vs_a": cluster_diff_stats(r2_nm_ea),
        "r2_non_mathlib_e_vs_c": cluster_diff_stats(r2_nm_ec),
        "depth4_full_e_vs_d": cluster_diff_stats(d4_ed),
        "scaling_k8_e_vs_d": cluster_diff_stats(sc_ed),
    }
    holm_p = holm_bonferroni([(k, v["cluster_p"]) for k, v in primary_raw.items()])
    for k, v in primary_raw.items():
        v["holm_cluster_p"] = holm_p[k]

    secondary = {
        "discovery_t3_vs_t0": cluster_diff_stats(hist_t3_t0),
        "discovery_t2_vs_a": cluster_diff_stats(hist_t2_a),
        "r2_non_mathlib_e_vs_b": cluster_diff_stats(r2_nm_eb),
        "r2_non_mathlib_e_vs_d": cluster_diff_stats(r2_nm_ed),
        "r2_all_e_vs_a": cluster_diff_stats(r2_all_ea),
        "r2_all_e_vs_b": cluster_diff_stats(r2_all_eb),
        "r2_all_e_vs_c": cluster_diff_stats(r2_all_ec),
        "r2_all_e_vs_d": cluster_diff_stats(r2_all_ed),
        "opt2_stage2_e_vs_d": cluster_diff_stats(opt2_s2_ed),
        "opt2_non_mathlib_stage2_e_vs_d": cluster_diff_stats(opt2_nm_s2_ed),
        "opt2_full_chain_e_vs_d": cluster_diff_stats(opt2_chain_ed),
        "depth4_full_e_vs_c": cluster_diff_stats(d4_ec),
        "depth4_hop4_e_vs_d": cluster_diff_stats(d4_h4_ed),
        "depth4_hop4_e_vs_c": cluster_diff_stats(d4_h4_ec),
        "scaling_k8_e_vs_a": cluster_diff_stats(sc_ea),
        "scaling_k8_offdiag_vs_d": cluster_diff_stats(sc_xfer_d),
        "scaling_k8_offdiag_vs_self": cluster_diff_stats(sc_xfer_self),
    }

    scaling_pooled_curve = {
        "A_fixed": {"k_0": cluster_rate_ci(sc_curve_items["A_fixed"][0])},
        "D_index_accum": {f"k_{k}": cluster_rate_ci(sc_curve_items["D_index_accum"][k]) for k in (0, 2, 4, 6, 8)},
        "E_vbm_accum": {f"k_{k}": cluster_rate_ci(sc_curve_items["E_vbm_accum"][k]) for k in (0, 2, 4, 6, 8)},
    }

    out = {
        "primary_contrasts_holm": primary_raw,
        "secondary_contrasts_exploratory": secondary,
        "scaling_pooled_curve_cl_ci": scaling_pooled_curve,
        "depth4_pooled_curve_cl_ci": d4_pooled_curve,
        "amortization": {
            "per_model": amort_per_model,
            "pooled": {
                "waves_solved": tot_wave_pass,
                "waves_total": tot_wave_rows,
                "wave_total_cost_usd": round(tot_wave_cost, 4),
                "accum_cost_per_model_dag_usd": round(pooled_c_acc_dag, 4),
                "A_fixed_marginal_per_solve_usd": round(pooled_a0_s, 4),
                "D_index_k8_marginal_per_solve_usd": round(pooled_d8_s, 4),
                "E_vbm_k8_marginal_per_solve_usd": round(pooled_e8_s, 4),
                "E_vs_A_cost_reduction_pct": round(100.0 * (1.0 - pooled_e8_s / pooled_a0_s), 2),
                "E_vs_D_cost_reduction_pct": round(100.0 * (1.0 - pooled_e8_s / pooled_d8_s), 2),
                "breakeven_tasks_vs_A_fixed": round(be_pooled_vs_a, 3),
                "breakeven_tasks_vs_D_if_D_zero_build": round(be_pooled_vs_d_zero, 3),
                "E_amortized_at_1_task_per_dag_usd_per_solve": amort_curves["E_vbm_amortized_usd_per_solve"][0],
                "E_amortized_at_5_tasks_per_dag_usd_per_solve": amort_curves["E_vbm_amortized_usd_per_solve"][4],
                "E_amortized_at_10_tasks_per_dag_usd_per_solve": amort_curves["E_vbm_amortized_usd_per_solve"][9],
            },
            "cross_model_sol_donor": {
                "sol_wave_total_usd": round(sol_wave_total, 4),
                "sol_accum_per_dag_usd": round(sol_wave_total / 25.0, 4),
                "accum_per_solve_across_3_recipients_usd": round(sol_wave_total / sol_shared_passes, 4),
                "shared_attempts": len(sol_shared_runs),
                "shared_solves": sol_shared_passes,
                "shared_pass_rate_pct": round(100.0 * sol_shared_p, 2),
                "shared_marginal_cost_usd": round(sol_shared_marginal_cost, 4),
                "shared_marginal_per_solve_usd": round(sol_shared_marginal_per_solve, 4),
                "total_all_in_per_solve_across_75_runs_usd": round(
                    (sol_wave_total + sol_shared_marginal_cost) / sol_shared_passes, 4
                ),
            },
            "curves_n1_to_20": amort_curves,
        },
    }

    txt = json.dumps(out, indent=2) + "\n"
    forbidden = [
        "fuzzy-null-cone", "MIT CBA Original", "graviton", "bmn3_su2",
        "cosmo_susy", "uv_completion", r"\bclm\b", "clm_bridge", "forgejo",
    ]
    for pat in forbidden:
        assert not re.search(pat, txt, re.I), f"Guardrail violation: {pat}"

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(txt, encoding="utf-8")
    print(f"Wrote {OUT_PATH} ({len(txt)} bytes, GUARDRAIL_CLEAN)")
    print("PRIMARY HOLM:")
    for k, v in out["primary_contrasts_holm"].items():
        print(f"  {k:24s}: Δ={v['diff_pp']:+5.1f} pp {v['cl_ci95']} | raw cl_p={v['cluster_p']:.4f} | Holm p={v['holm_cluster_p']:.4f}")
    print("AMORTIZATION POOLED:", out["amortization"]["pooled"])
    print("SOL DONOR SHARED:", out["amortization"]["cross_model_sol_donor"])


if __name__ == "__main__":
    main()
