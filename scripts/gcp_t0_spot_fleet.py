#!/usr/bin/env python3
"""Milestone 3: GCP Spot Fleet Orchestrator for GigaLean T0 Corpus Verification.

Spins up 1–10 ephemeral Local-NVMe GCP Spot VMs (default: `c3d-standard-60-lssd` in
`us-east4`, same VPC as `gigalean-api-host`), assigns strictly disjoint pool-affine
shards via `gigalean.t0_corpus.assign_queue_shards()`, enforces `--max-run-duration`
and `--instance-termination-action=DELETE` cost guards, and self-deletes each VM when
its shard drains.

Subcommands:
  plan      Inspect live queue / local T3 DB, compute pool-affine shards, runtime & USD cost.
  cadence   Print data-driven ongoing refresh schedule & auto-scaling thresholds.
  launch    Provision ephemeral Spot workers (`--dry-run` prints exact `gcloud` commands).
  status    Show live Spot worker VMs + current `/api/v1/t0/coverage` progress.
  teardown  Delete all `role=t0-spot-worker` Spot VMs immediately.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT_STR = str(REPO_ROOT)
if _REPO_ROOT_STR in sys.path:
    sys.path.remove(_REPO_ROOT_STR)
sys.path.insert(0, _REPO_ROOT_STR)

from gigalean.t0_corpus import (
    assign_queue_shards,
    query_t0_coverage,
    resolve_t0_receipts_db_path,
    select_unverified_t0_work_queue,
)
from gigalean.t0_pools import resolve_t0_pool_gcs_uri
from gigalean.t3_audit import resolve_t3_db_path

DEFAULT_PROJECT = "yoloneer"
DEFAULT_REGION = "us-east4"
DEFAULT_ZONES = ("us-east4-a", "us-east4-b", "us-east4-c")
DEFAULT_NETWORK = "default"
DEFAULT_MACHINE_TYPE = "c3d-standard-60-lssd"
DEFAULT_API_URL = "https://api.gigalean.org"
DEFAULT_SECRET_NAME = "gigalean-t0-worker-key"
DEFAULT_IMAGE_FAMILY = "ubuntu-2404-lts-amd64"
DEFAULT_IMAGE_PROJECT = "ubuntu-os-cloud"
DEFAULT_STARTUP_SCRIPT = REPO_ROOT / "deploy" / "gcp-spot" / "worker_startup.sh"
DEFAULT_TURBO_LEAN_SHA256 = "64c3908fc480513947acd624f5db41afcfe869fbeca8866d7fd7537bc6470aec"

# Realistic GCP us-east4 Spot machine specs & hourly USD estimates (AMD Genoa C3D / Intel C3 / N2D).
SPOT_MACHINE_CATALOG: dict[str, dict[str, Any]] = {
    "c3d-standard-60-lssd": {
        "vcpus": 60,
        "memory_gb": 240,
        "local_ssd_gb": 375,
        "lssd_builtin": True,
        "spot_usd_per_hr": 0.68,
        "default_concurrency": 10,
        "max_memory_mb": 12288,
    },
    "c3d-standard-30-lssd": {
        "vcpus": 30,
        "memory_gb": 120,
        "local_ssd_gb": 375,
        "lssd_builtin": True,
        "spot_usd_per_hr": 0.34,
        "default_concurrency": 5,
        "max_memory_mb": 10240,
    },
    "c3-standard-44-lssd": {
        "vcpus": 44,
        "memory_gb": 176,
        "local_ssd_gb": 750,
        "lssd_builtin": True,
        "spot_usd_per_hr": 0.58,
        "default_concurrency": 8,
        "max_memory_mb": 10240,
    },
    "c3-standard-88-lssd": {
        "vcpus": 88,
        "memory_gb": 352,
        "local_ssd_gb": 1500,
        "lssd_builtin": True,
        "spot_usd_per_hr": 1.16,
        "default_concurrency": 14,
        "max_memory_mb": 12288,
    },
    "n2d-standard-64": {
        "vcpus": 64,
        "memory_gb": 256,
        "local_ssd_gb": 1500,
        "local_ssd_count": 4,
        "lssd_builtin": False,
        "spot_usd_per_hr": 0.67,
        "default_concurrency": 10,
        "max_memory_mb": 12288,
    },
    "n2-standard-64": {
        "vcpus": 64,
        "memory_gb": 256,
        "local_ssd_gb": 3000,
        "local_ssd_count": 8,
        "lssd_builtin": False,
        "spot_usd_per_hr": 0.78,
        "default_concurrency": 10,
        "max_memory_mb": 12288,
    },
    "c2d-standard-56": {
        "vcpus": 56,
        "memory_gb": 224,
        "local_ssd_gb": 3000,
        "local_ssd_count": 8,
        "lssd_builtin": False,
        "spot_usd_per_hr": 0.72,
        "default_concurrency": 8,
        "max_memory_mb": 12288,
    },
    "c2-standard-60": {
        "vcpus": 60,
        "memory_gb": 240,
        "local_ssd_gb": 3000,
        "local_ssd_count": 8,
        "lssd_builtin": False,
        "spot_usd_per_hr": 0.75,
        "default_concurrency": 10,
        "max_memory_mb": 12288,
    },
    "n2-standard-128": {
        "vcpus": 128,
        "memory_gb": 512,
        "local_ssd_gb": 3000,
        "local_ssd_count": 8,
        "lssd_builtin": False,
        "spot_usd_per_hr": 1.56,
        "default_concurrency": 1,
        "max_memory_mb": 16384,
    },
    "n2d-standard-128": {
        "vcpus": 128,
        "memory_gb": 512,
        "local_ssd_gb": 3000,
        "local_ssd_count": 8,
        "lssd_builtin": False,
        "spot_usd_per_hr": 1.34,
        "default_concurrency": 1,
        "max_memory_mb": 16384,
    },
    "t2d-standard-60": {
        "vcpus": 60,
        "memory_gb": 240,
        "local_ssd_gb": 0,
        "local_ssd_count": 0,
        "lssd_builtin": False,
        "spot_usd_per_hr": 0.62,
        "default_concurrency": 8,
        "max_memory_mb": 12288,
    },
}


def auto_select_fleet_size(
    unverified_cones: int,
    *,
    min_cones_for_spot: int = 2000,
    cones_per_vm_target: int = 120000,
    max_vms: int = 8,
) -> dict[str, Any]:
    """Choose the cost-optimal number of Spot VMs based on current unverified cone backlog.

    Tier policy:
      - `< 2,000` unverified cones: `0` Spot VMs (handled free by gigalean-api-host systemd timer).
      - `2,000 – 25,000` cones (typical daily incremental delta): `1` Spot VM (~0.5–1.5 hrs, ~$0.50–$1.50).
      - `25,001 – 120,000` cones (Mathlib/toolchain bump wave): `2–4` Spot VMs.
      - `> 120,000` cones (initial corpus backfill): `5–max_vms` Spot VMs.
    """
    cones = max(0, int(unverified_cones))
    cap = max(1, int(max_vms))
    if cones < max(1, int(min_cones_for_spot)):
        return {
            "recommended_vms": 0,
            "tier": "host_timer_only",
            "reason": f"{cones:,} unverified cones is below Spot threshold ({min_cones_for_spot:,}); gigalean-api-host handles it at $0 extra.",
        }
    if cones <= 25_000:
        return {
            "recommended_vms": 1,
            "tier": "daily_incremental_burst",
            "reason": f"{cones:,} unverified cones fits cleanly in a single 1-VM Spot burst (~0.5–1.5 hrs).",
        }
    if cones <= 120_000:
        n = min(cap, max(2, math.ceil(cones / 35_000)))
        return {
            "recommended_vms": n,
            "tier": "toolchain_bump_wave",
            "reason": f"{cones:,} unverified cones (Mathlib/toolchain wave) best cleared with {n} Spot VMs.",
        }
    n = min(cap, max(5, math.ceil(cones / max(1, int(cones_per_vm_target)))))
    return {
        "recommended_vms": n,
        "tier": "corpus_backfill",
        "reason": f"{cones:,} unverified cones (full/major backfill) assigned across {n} parallel Spot VMs.",
    }


def estimate_fleet_plan(
    queue: list[dict[str, Any]],
    *,
    vm_count: int,
    machine_type: str = DEFAULT_MACHINE_TYPE,
    avg_cpu_sec_per_cone: float = 2.0,
    pool_warm_overhead_min: float = 3.5,
    utilization: float = 0.72,
) -> dict[str, Any]:
    """Compute deterministic pool-affine shard plan, per-VM load, wall-clock hours, and Spot USD cost."""
    spec = SPOT_MACHINE_CATALOG.get(machine_type, SPOT_MACHINE_CATALOG[DEFAULT_MACHINE_TYPE])
    n = max(1, int(vm_count))
    shards = assign_queue_shards(queue, n)
    vcpus = int(spec["vcpus"])
    rate_hr = float(spec["spot_usd_per_hr"])
    eff_cores = max(1.0, vcpus * max(0.1, min(1.0, utilization)))

    shard_summaries: list[dict[str, Any]] = []
    total_cones = 0
    total_files = 0
    total_vm_hours = 0.0
    max_wall_hours = 0.0

    for idx, sh in enumerate(shards):
        sh_cones = sum(int(it.get("unverified_unique_cones") or it.get("unverified_files") or 0) for it in sh)
        sh_files = sum(int(it.get("unverified_files") or 0) for it in sh)
        mathlib_pools = sorted({str(it.get("pool_key") or "") for it in sh if it.get("mathlib_rev")})
        compute_sec = sh_cones * avg_cpu_sec_per_cone / eff_cores
        warm_sec = len(mathlib_pools) * pool_warm_overhead_min * 60.0
        wall_hrs = round((compute_sec + warm_sec) / 3600.0, 2) if sh else 0.0
        total_cones += sh_cones
        total_files += sh_files
        total_vm_hours += wall_hrs
        max_wall_hours = max(max_wall_hours, wall_hrs)
        shard_summaries.append(
            {
                "shard_index": idx,
                "projects": len(sh),
                "unverified_files": sh_files,
                "unverified_unique_cones": sh_cones,
                "distinct_mathlib_pools": len(mathlib_pools),
                "estimated_wall_hours": wall_hrs,
                "estimated_usd": round(wall_hrs * rate_hr, 2),
            }
        )

    return {
        "machine_type": machine_type,
        "vcpus_per_vm": vcpus,
        "memory_gb_per_vm": int(spec["memory_gb"]),
        "local_ssd_gb_per_vm": int(spec["local_ssd_gb"]),
        "spot_usd_per_vm_hr": rate_hr,
        "vm_count": n,
        "total_vcpus": n * vcpus,
        "total_projects": len(queue),
        "total_unverified_files": total_files,
        "total_unverified_unique_cones": total_cones,
        "estimated_max_wall_hours": round(max_wall_hours, 2),
        "estimated_total_vm_hours": round(total_vm_hours, 2),
        "estimated_total_usd": round(total_vm_hours * rate_hr, 2),
        "shards": shard_summaries,
    }


def build_spot_create_command(
    *,
    instance_name: str,
    project: str,
    zone: str,
    machine_type: str,
    network: str,
    startup_script_path: Path,
    fleet_id: str,
    shard_index: int,
    shard_count: int,
    api_url: str,
    secret_name: str,
    git_ref: str,
    turbo_lean_gcs: str = "",
    turbo_lean_url: str = "",
    turbo_lean_sha256: str = DEFAULT_TURBO_LEAN_SHA256,
    pool_gcs_uri: str = "",
    max_priority_lane: int | None = None,
    min_project_files: int | None = None,
    max_project_files: int | None = None,
    timeout_s: float | None = None,
    build_chunk_size: int | None = None,
    use_claim_leases: bool = False,
    lease_sec: int | None = None,
    only_repo: str = "",
    only_project_root: str | None = None,
    module_shard_index: int | None = None,
    module_shard_count: int = 1,
    project_cache_gcs: str = "",
    max_run_hours: int = 16,
    concurrency: int | None = None,
    toolchain_filter: str = "",
    auto_delete: bool = True,
    service_account: str = "",
    boot_disk_gb: int = 50,
    image_family: str = DEFAULT_IMAGE_FAMILY,
    image_project: str = DEFAULT_IMAGE_PROJECT,
) -> list[str]:
    """Construct an exact, cost-guarded `gcloud compute instances create` command for one Spot worker."""
    spec = SPOT_MACHINE_CATALOG.get(machine_type, SPOT_MACHINE_CATALOG[DEFAULT_MACHINE_TYPE])
    eff_conc = int(concurrency or spec["default_concurrency"])
    max_run_h = max(1, min(int(max_run_hours), 48))
    soft_runtime_min = max(30, max_run_h * 60 - 20)
    lssd_builtin = bool(spec.get("lssd_builtin", True))
    lssd_cnt = max(0, int(spec.get("local_ssd_count", 0 if lssd_builtin else 1)))
    eff_boot_disk_gb = int(boot_disk_gb)
    if not lssd_builtin and lssd_cnt == 0:
        eff_boot_disk_gb = max(eff_boot_disk_gb, 300)

    metadata_pairs = [
        f"GIGALEAN_API_URL={api_url}",
        f"GIGALEAN_API_KEY_SECRET={secret_name}",
        f"GIGALEAN_SHARD_INDEX={int(shard_index)}",
        f"GIGALEAN_SHARD_COUNT={int(shard_count)}",
        f"GIGALEAN_CONCURRENCY={eff_conc}",
        f"GIGALEAN_MAX_RUNTIME_MIN={soft_runtime_min}",
        f"GIGALEAN_MAX_MEMORY_MB={int(spec['max_memory_mb'])}",
        f"GIGALEAN_GIT_REF={git_ref}",
        f"GIGALEAN_AUTO_DELETE={'1' if auto_delete else '0'}",
    ]
    if turbo_lean_gcs:
        metadata_pairs.append(f"GIGALEAN_TURBO_LEAN_GCS={turbo_lean_gcs}")
    if turbo_lean_url:
        metadata_pairs.append(f"GIGALEAN_TURBO_LEAN_URL={turbo_lean_url}")
    if turbo_lean_sha256:
        metadata_pairs.append(f"GIGALEAN_TURBO_LEAN_SHA256={turbo_lean_sha256}")
    if pool_gcs_uri:
        norm_pool_gcs = resolve_t0_pool_gcs_uri(pool_gcs_uri)
        if norm_pool_gcs:
            metadata_pairs.append(f"GIGALEAN_POOL_GCS_URI={norm_pool_gcs}")
    if max_priority_lane is not None:
        metadata_pairs.append(f"GIGALEAN_MAX_PRIORITY_LANE={int(max_priority_lane)}")
    if min_project_files is not None and int(min_project_files) > 0:
        metadata_pairs.append(f"GIGALEAN_MIN_PROJECT_FILES={int(min_project_files)}")
    if max_project_files is not None and int(max_project_files) > 0:
        metadata_pairs.append(f"GIGALEAN_MAX_PROJECT_FILES={int(max_project_files)}")
    if timeout_s is not None and float(timeout_s) > 0:
        metadata_pairs.append(f"GIGALEAN_TIMEOUT_S={int(round(float(timeout_s)))}")
    if build_chunk_size is not None and int(build_chunk_size) > 0:
        metadata_pairs.append(f"GIGALEAN_BUILD_CHUNK_SIZE={int(build_chunk_size)}")
    if use_claim_leases:
        metadata_pairs.append("GIGALEAN_USE_CLAIM_LEASES=1")
    if lease_sec is not None and int(lease_sec) > 0:
        metadata_pairs.append(f"GIGALEAN_LEASE_SEC={int(lease_sec)}")
    if only_repo:
        metadata_pairs.append(f"GIGALEAN_ONLY_REPO={only_repo.strip()}")
    if only_project_root is not None:
        metadata_pairs.append(f"GIGALEAN_ONLY_PROJECT_ROOT={only_project_root.strip()}")
    if int(module_shard_count or 1) > 1:
        metadata_pairs.append(f"GIGALEAN_MODULE_SHARD_COUNT={int(module_shard_count)}")
        if module_shard_index is not None:
            metadata_pairs.append(f"GIGALEAN_MODULE_SHARD_INDEX={int(module_shard_index)}")
    if project_cache_gcs:
        norm_proj_gcs = resolve_t0_pool_gcs_uri(project_cache_gcs)
        if norm_proj_gcs:
            metadata_pairs.append(f"GIGALEAN_PROJECT_CACHE_GCS={norm_proj_gcs}")
    if toolchain_filter:
        metadata_pairs.append(f"GIGALEAN_TOOLCHAIN={toolchain_filter}")

    cmd = [
        "gcloud",
        "compute",
        "instances",
        "create",
        instance_name,
        f"--project={project}",
        f"--zone={zone}",
        f"--machine-type={machine_type}",
        "--provisioning-model=SPOT",
        "--instance-termination-action=DELETE",
        f"--max-run-duration={max_run_h}h",
        f"--network={network}",
        f"--image-family={image_family}",
        f"--image-project={image_project}",
        "--boot-disk-type=pd-balanced",
        f"--boot-disk-size={eff_boot_disk_gb}GB",
        f"--labels=app=gigalean,role=t0-spot-worker,fleet-id={fleet_id},shard={shard_index}-of-{shard_count}",
        "--scopes=cloud-platform",
        f"--metadata={','.join(metadata_pairs)}",
        f"--metadata-from-file=startup-script={str(startup_script_path)}",
    ]
    if service_account:
        cmd.append(f"--service-account={service_account}")
    if not lssd_builtin and lssd_cnt > 0:
        for _ in range(lssd_cnt):
            cmd.append("--local-ssd=interface=NVME")
    return cmd


def _default_http_timeout_s() -> float:
    raw = (os.environ.get("GIGALEAN_FLEET_HTTP_TIMEOUT_S") or "").strip()
    if raw:
        try:
            return max(5.0, float(raw))
        except ValueError:
            pass
    return 60.0


def _fetch_json(url: str, *, timeout_s: float | None = None) -> dict[str, Any]:
    eff_timeout = _default_http_timeout_s() if timeout_s is None else float(timeout_s)
    req = urllib.request.Request(url, headers={"User-Agent": "gigalean-gcp-spot-fleet/1.0"})
    with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_zone_capacity_error(err_text: str) -> bool:
    low = (err_text or "").lower()
    return (
        "zone_resource_pool_exhausted" in low
        or "resource_pool_exhausted" in low
        or "does not have enough resources" in low
        or "stockout" in low
        or "quota" in low
    )


def _rewrite_cmd_zone(cmd: list[str], new_zone: str) -> list[str]:
    return [f"--zone={new_zone}" if arg.startswith("--zone=") else arg for arg in cmd]


def launch_spot_commands_with_zone_fallback(
    commands: list[dict[str, Any]],
    *,
    zones: list[str],
    env: dict[str, str],
    runner=subprocess.run,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Launch Spot VMs, retrying in alternate configured zones on stockout/quota exhaustion."""
    launched: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    unique_zones = list(dict.fromkeys(z for z in zones if z))

    for entry in commands:
        primary_zone = str(entry["zone"])
        candidate_zones = [primary_zone] + [z for z in unique_zones if z != primary_zone]
        last_err = ""
        used_zone = primary_zone
        ok_launched = False

        for z_idx, cand_zone in enumerate(candidate_zones):
            used_zone = cand_zone
            cmd = entry["command"] if z_idx == 0 else _rewrite_cmd_zone(entry["command"], cand_zone)
            proc = runner(cmd, capture_output=True, text=True, timeout=120, env=env)
            if proc.returncode == 0:
                launched.append(
                    {
                        "instance_name": entry["instance_name"],
                        "zone": cand_zone,
                        "shard_index": entry["shard_index"],
                        **({"fallback_from_zone": primary_zone} if cand_zone != primary_zone else {}),
                    }
                )
                ok_launched = True
                break
            last_err = (proc.stderr or proc.stdout or "").strip()[-400:]
            if not _is_zone_capacity_error(last_err):
                break

        if not ok_launched:
            errors.append(
                {
                    "instance_name": entry["instance_name"],
                    "zone": used_zone,
                    "error": last_err,
                }
            )
    return launched, errors


def _load_queue_and_coverage(
    args: argparse.Namespace,
    *,
    include_coverage: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    max_pl = getattr(args, "max_priority_lane", None)
    min_pf = getattr(args, "min_project_files", None)
    max_pf = getattr(args, "max_project_files", None)
    if getattr(args, "t3_db", None) is not None or not getattr(args, "api_url", None):
        repo_root = Path(args.root).resolve()
        t3_db = resolve_t3_db_path(repo_root, explicit=getattr(args, "t3_db", None))
        t0_db = resolve_t0_receipts_db_path(repo_root, t3_db_path=t3_db, explicit=getattr(args, "t0_db", None))
        cov = query_t0_coverage(t3_db, t0_db) if include_coverage else {}
        queue = select_unverified_t0_work_queue(
            t3_db,
            t0_db,
            limit=5000,
            toolchain=getattr(args, "toolchain", None) or None,
            max_priority_lane=max_pl,
            min_project_files=min_pf,
            max_project_files=max_pf,
        )
        return queue, cov

    base = str(args.api_url).rstrip("/")
    cov = _fetch_json(f"{base}/api/v1/t0/coverage") if include_coverage else {}
    params = {"limit": "1000"}
    if getattr(args, "toolchain", None):
        params["toolchain"] = str(args.toolchain)
    if max_pl is not None:
        params["max_priority_lane"] = str(int(max_pl))
    if min_pf is not None and int(min_pf) > 0:
        params["min_project_files"] = str(int(min_pf))
    if max_pf is not None and int(max_pf) > 0:
        params["max_project_files"] = str(int(max_pf))
    qdoc = _fetch_json(f"{base}/api/v1/t0/queue?{urllib.parse.urlencode(params)}")
    return list(qdoc.get("queue") or []), cov


def _list_active_spot_vms(
    project: str,
    *,
    fleet_id: str = "",
    running_only: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """Query GCP for GigaLean T0 Spot worker instances."""
    flt = "labels.app=gigalean AND labels.role=t0-spot-worker"
    if fleet_id:
        flt += f" AND labels.fleet-id={fleet_id.strip().lower()}"
    if running_only:
        flt += " AND status:(PROVISIONING,STAGING,RUNNING)"
    proc = subprocess.run(
        [
            "gcloud",
            "compute",
            "instances",
            "list",
            f"--project={project}",
            f"--filter={flt}",
            "--format=json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"},
    )
    if proc.returncode != 0:
        return [], (proc.stderr or proc.stdout).strip()[:300]
    raw = json.loads(proc.stdout or "[]")
    vms: list[dict[str, Any]] = []
    for inst in raw:
        vms.append(
            {
                "name": inst.get("name"),
                "zone": str(inst.get("zone", "")).rsplit("/", 1)[-1],
                "machine_type": str(inst.get("machineType", "")).rsplit("/", 1)[-1],
                "status": inst.get("status"),
                "labels": inst.get("labels", {}),
                "creation_timestamp": inst.get("creationTimestamp"),
            }
        )
    return vms, ""


def _check_gcloud_auth(project: str) -> tuple[bool, str]:
    env = {**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"}
    try:
        proc = subprocess.run(
            ["gcloud", "auth", "print-access-token", f"--project={project}"],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )
    except FileNotFoundError:
        return False, "gcloud CLI not found on PATH"
    except subprocess.TimeoutExpired:
        return False, "gcloud auth check timed out"
    if proc.returncode != 0 or not proc.stdout.strip():
        msg = (proc.stderr or proc.stdout).strip()
        return False, msg or "gcloud authentication required — run `gcloud auth login` first"
    return True, ""


def _cadence_report() -> dict[str, Any]:
    return {
        "measured_corpus_churn": {
            "total_repos": 7444,
            "repos_with_lakefile": 6726,
            "repos_pushed_daily": 1100,
            "repos_pushed_weekly": 2556,
            "repos_pushed_monthly": 4685,
            "note": (
                "Although ~1,100 repos push daily, Merkle cone_sha256 caching skips ~95-99% of "
                "unchanged modules per push, leaving ~5,000-20,000 net new cones/day unless a "
                "major Lean/Mathlib release bumps toolchains corpus-wide."
            ),
        },
        "recommended_operating_tiers": [
            {
                "name": "Recommended: Daily Auto-Scaled Spot Burst + Always-On Host Trickler",
                "frequency": "Every 24 hours (e.g. 04:00 UTC) + gigalean-t0-corpus-worker.timer every 30 min on gigalean-api-host",
                "freshness_sla": "< 30 min for installed-toolchain small repos; < 24 hours corpus-wide",
                "spot_shape": "Auto-scaled via `gcp_t0_spot_fleet.py launch --auto-scale` (0 VMs if <2k cones, 1x c3d-standard-60-lssd for ~45-90m on normal days, 2-4 VMs on Mathlib toolchain bump days)",
                "estimated_monthly_usd": "$25-$55/mo",
            },
            {
                "name": "Budget: Twice-Weekly Spot Sweep (Wed & Sun)",
                "frequency": "Twice weekly (Wed & Sun 04:00 UTC)",
                "freshness_sla": "< 3.5 days corpus-wide",
                "spot_shape": "1-2x c3d-standard-60-lssd for ~1.5-2.5 hrs per sweep, auto-deleted",
                "estimated_monthly_usd": "$18-$30/mo",
            },
            {
                "name": "Ultra-Low-Cost: Weekly Sunday Spot Sweep",
                "frequency": "Once weekly (Sun 04:00 UTC)",
                "freshness_sla": "< 7 days corpus-wide",
                "spot_shape": "1-2x c3d-standard-60-lssd for ~3-5 hrs, auto-deleted",
                "estimated_monthly_usd": "$12-$22/mo",
            },
        ],
        "initial_one_time_backfill": {
            "spot_shape": "6-8x c3d-standard-60-lssd (360-480 vCPUs, 2.25-3.0 TB Local NVMe) in us-east4",
            "estimated_wall_hours": "6-12 hours",
            "estimated_one_time_usd": "$35-$85",
            "auto_teardown": True,
        },
        "example_daily_cron": (
            "0 4 * * * python3 /opt/gigalean/scripts/gcp_t0_spot_fleet.py launch "
            "--auto-scale --max-vms 6 --project yoloneer --api-url https://api.gigalean.org "
            "--turbo-lean-gcs gs://<bucket>/bin/turbo-lean"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GigaLean Milestone 3: Ephemeral GCP Spot Fleet Orchestrator for T0 Corpus Verification."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--root", type=Path, default=REPO_ROOT, help="GigaLean repo root.")
        p.add_argument("--project", type=str, default=DEFAULT_PROJECT, help="GCP project ID.")
        p.add_argument("--api-url", type=str, default=DEFAULT_API_URL, help="GigaLean API base URL.")
        p.add_argument("--t3-db", type=Path, default=None, help="Optional local gigalean_t3_audit.db (overrides --api-url).")
        p.add_argument("--t0-db", type=Path, default=None, help="Optional local gigalean_t0_receipts.db.")
        p.add_argument("--toolchain", type=str, default="", help="Optional Lean toolchain filter.")
        p.add_argument("--max-priority-lane", type=int, default=None, choices=(0, 1, 2, 3), help="Optional upper priority lane bound (e.g. 2 drains Lanes 0-2 first).")
        p.add_argument("--min-project-files", type=int, default=None, help="Optional lower bound on t0_eligible_files per single Lake project (e.g. 2001 for Wave 2 giant repos).")
        p.add_argument("--max-project-files", type=int, default=None, help="Optional upper bound on t0_eligible_files per single Lake project (e.g. 2000).")

    # plan
    p_plan = sub.add_parser("plan", help="Compute pool-affine shard plan, runtime, and Spot USD estimate.")
    _add_common(p_plan)
    p_plan.add_argument("--count", type=int, default=6, help="Number of Spot VMs (ignored if --auto-scale is set).")
    p_plan.add_argument("--auto-scale", action="store_true", help="Choose VM count automatically from unverified cone backlog.")
    p_plan.add_argument("--max-vms", type=int, default=8, help="Upper bound on VMs when --auto-scale is used.")
    p_plan.add_argument("--machine-type", type=str, default=DEFAULT_MACHINE_TYPE, choices=sorted(SPOT_MACHINE_CATALOG.keys()))
    p_plan.add_argument("--avg-cpu-sec-per-cone", type=float, default=2.0)

    # cadence
    sub.add_parser("cadence", help="Print measured churn cadence & ongoing Spot burst schedule recommendations.")

    # launch
    p_launch = sub.add_parser("launch", help="Launch ephemeral GCP Spot workers with pool-affine sharding.")
    _add_common(p_launch)
    p_launch.add_argument("--count", type=int, default=6, help="Number of Spot VMs (1-16).")
    p_launch.add_argument("--auto-scale", action="store_true", help="Automatically choose 0..--max-vms from current backlog.")
    p_launch.add_argument("--max-vms", type=int, default=8, help="Maximum Spot VMs when --auto-scale is set.")
    p_launch.add_argument("--machine-type", type=str, default=DEFAULT_MACHINE_TYPE, choices=sorted(SPOT_MACHINE_CATALOG.keys()))
    p_launch.add_argument("--zones", type=str, default=",".join(DEFAULT_ZONES), help="Comma-separated GCP zones for capacity spread.")
    p_launch.add_argument("--network", type=str, default=DEFAULT_NETWORK, help="VPC network name (same VPC as gigalean-api-host).")
    p_launch.add_argument("--secret-name", type=str, default=DEFAULT_SECRET_NAME, help="GCP Secret Manager secret holding worker API key.")
    p_launch.add_argument("--git-ref", type=str, default="main", help="Git branch/tag to check out on Spot VMs.")
    p_launch.add_argument("--turbo-lean-gcs", type=str, default="", help="GCS URI for verified Linux x86_64 turbo-lean binary.")
    p_launch.add_argument("--turbo-lean-url", type=str, default="", help="HTTPS URL for verified Linux x86_64 turbo-lean binary.")
    p_launch.add_argument("--turbo-lean-sha256", type=str, default=DEFAULT_TURBO_LEAN_SHA256, help="Expected SHA-256 of turbo-lean binary.")
    p_launch.add_argument(
        "--pool-gcs-uri",
        type=str,
        default="",
        help="Optional GCS bucket/prefix URI for shared Mathlib .olean base pool caching (e.g. gs://yoloneer-gigalean-t0-pools).",
    )
    p_launch.add_argument("--max-run-hours", type=int, default=16, help="Hard GCP --max-run-duration safety cap (hours).")
    p_launch.add_argument("--concurrency", type=int, default=0, help="Override per-VM worker concurrency (0 = machine default).")
    p_launch.add_argument("--timeout-s", type=float, default=None, help="Override per-project T0 timeout in seconds (e.g. 28800 for giant Wave 2 repos).")
    p_launch.add_argument("--build-chunk-size", type=int, default=None, help="Override Lane 2 topological build chunk size (default: 128).")
    p_launch.add_argument("--use-claim-leases", action="store_true", help="Claim projects dynamically via POST /api/v1/t0/claim (zero shard collisions or idle tail).")
    p_launch.add_argument("--lease-sec", type=int, default=None, help="Optional lease TTL in seconds when --use-claim-leases is enabled.")
    p_launch.add_argument("--only-repo", type=str, default="", help="Optional exact owner/repo filter for targeted mega-repo runs.")
    p_launch.add_argument("--only-project-root", type=str, default=None, help="Optional exact project_root filter alongside --only-repo (use '.' for repo root).")
    p_launch.add_argument("--wave-fanout", action="store_true", help="Coordinate all --count VMs via GCS DAG wave fan-out on the targeted mega-repo (--module-shard-count=--count).")
    p_launch.add_argument("--project-cache-gcs", type=str, default="", help="Optional GCS bucket/prefix for multi-VM wave .olean/.trace sync (defaults to --pool-gcs-uri).")
    p_launch.add_argument("--service-account", type=str, default="", help="Optional GCP service account email for Spot VMs.")
    p_launch.add_argument("--no-auto-delete", action="store_true", help="Keep VMs stopped instead of self-deleting on completion.")
    p_launch.add_argument("--fleet-id", type=str, default="", help="Optional custom fleet label ID.")
    p_launch.add_argument("--force", action="store_true", help="Launch even if other T0 Spot worker VMs are currently active.")
    p_launch.add_argument("--dry-run", action="store_true", help="Print exact gcloud commands & cost plan without creating VMs.")

    # status
    p_status = sub.add_parser("status", help="Show active Spot workers and live T0 coverage.")
    _add_common(p_status)

    # teardown
    p_tear = sub.add_parser("teardown", help="Delete all active GigaLean T0 Spot workers.")
    p_tear.add_argument("--project", type=str, default=DEFAULT_PROJECT)
    p_tear.add_argument("--fleet-id", type=str, default="", help="Optional fleet-id label filter.")
    p_tear.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "cadence":
        print(json.dumps(_cadence_report(), indent=2))
        return 0

    if args.command == "plan":
        queue, cov = _load_queue_and_coverage(args)
        unv_cones = sum(int(x.get("unverified_unique_cones") or x.get("unverified_files") or 0) for x in queue)
        scale_info = auto_select_fleet_size(unv_cones, max_vms=args.max_vms)
        vm_count = scale_info["recommended_vms"] if args.auto_scale else max(1, int(args.count))
        plan = (
            estimate_fleet_plan(
                queue,
                vm_count=vm_count,
                machine_type=args.machine_type,
                avg_cpu_sec_per_cone=args.avg_cpu_sec_per_cone,
            )
            if vm_count > 0
            else {"vm_count": 0, "estimated_total_usd": 0.0, "shards": []}
        )
        print(
            json.dumps(
                {
                    "coverage_snapshot": {
                        "total_audited_files": cov.get("total_audited_files", 0),
                        "t0_eligible_files": cov.get("t0_eligible_files", 0),
                        "t0_verified_files": cov.get("t0_verified_files", 0),
                        "t0_verified_pct_of_eligible": cov.get("t0_verified_pct_of_eligible", 0.0),
                    },
                    "auto_scale_recommendation": scale_info,
                    "plan": plan,
                },
                indent=2,
            )
        )
        return 0

    if args.command == "launch":
        zones = [z.strip() for z in str(args.zones).split(",") if z.strip()]
        if not zones:
            parser.error("--zones must specify at least one GCP zone")
        if not args.turbo_lean_gcs and not args.turbo_lean_url:
            parser.error("Provide --turbo-lean-gcs or --turbo-lean-url so Spot VMs can install turbo-lean")
        try:
            norm_pool_gcs_uri = resolve_t0_pool_gcs_uri(args.pool_gcs_uri) or ""
        except ValueError as exc:
            parser.error(str(exc))

        if not args.dry_run:
            auth_ok, auth_err = _check_gcloud_auth(args.project)
            if not auth_ok:
                print(f"ERROR: gcloud not authenticated for project '{args.project}': {auth_err}", file=sys.stderr)
                print("Run `gcloud auth login` and re-run this command.", file=sys.stderr)
                return 2

            if not args.force:
                active_vms, active_err = _list_active_spot_vms(args.project, running_only=True)
                if active_err:
                    print(f"ERROR: failed to check active Spot VMs: {active_err}", file=sys.stderr)
                    return 1
                if active_vms:
                    print(
                        json.dumps(
                            {
                                "launched": 0,
                                "skipped_reason": "active_fleet_running",
                                "active_spot_vms": active_vms,
                            },
                            indent=2,
                        )
                    )
                    return 0

        vm_count = max(1, min(int(args.count), 16))
        scale_info: dict[str, Any] | None = None
        plan: dict[str, Any] | None = None
        if args.auto_scale:
            queue, _cov = _load_queue_and_coverage(args, include_coverage=False)
            unv_cones = sum(int(x.get("unverified_unique_cones") or x.get("unverified_files") or 0) for x in queue)
            scale_info = auto_select_fleet_size(unv_cones, max_vms=args.max_vms)
            vm_count = int(scale_info["recommended_vms"])
            if vm_count == 0:
                print(json.dumps({"launched": 0, "auto_scale": scale_info}, indent=2))
                return 0
            plan = estimate_fleet_plan(queue, vm_count=vm_count, machine_type=args.machine_type)

        fleet_id = (args.fleet_id.strip().lower() or datetime.now(timezone.utc).strftime("f%Y%m%d%H%M"))
        norm_proj_cache_gcs = ""
        if args.project_cache_gcs:
            try:
                norm_proj_cache_gcs = resolve_t0_pool_gcs_uri(args.project_cache_gcs)
            except ValueError as exc:
                print(f"ERROR: invalid --project-cache-gcs: {exc}", file=sys.stderr)
                return 2
        wave_fanout = bool(args.wave_fanout and vm_count > 1)
        use_claim_leases = bool(args.use_claim_leases and not wave_fanout)
        commands: list[dict[str, Any]] = []
        for idx in range(vm_count):
            zone = zones[idx % len(zones)]
            inst_name = f"gigalean-t0-spot-{fleet_id}-s{idx:02d}"
            eff_sh_idx = 0 if (wave_fanout or use_claim_leases) else idx
            eff_sh_cnt = 1 if (wave_fanout or use_claim_leases) else vm_count
            cmd = build_spot_create_command(
                instance_name=inst_name,
                project=args.project,
                zone=zone,
                machine_type=args.machine_type,
                network=args.network,
                startup_script_path=DEFAULT_STARTUP_SCRIPT,
                fleet_id=fleet_id,
                shard_index=eff_sh_idx,
                shard_count=eff_sh_cnt,
                api_url=args.api_url,
                secret_name=args.secret_name,
                git_ref=args.git_ref,
                turbo_lean_gcs=args.turbo_lean_gcs,
                turbo_lean_url=args.turbo_lean_url,
                turbo_lean_sha256=args.turbo_lean_sha256,
                pool_gcs_uri=norm_pool_gcs_uri,
                max_priority_lane=args.max_priority_lane,
                min_project_files=args.min_project_files,
                max_project_files=args.max_project_files,
                timeout_s=args.timeout_s,
                build_chunk_size=args.build_chunk_size,
                use_claim_leases=use_claim_leases,
                lease_sec=args.lease_sec,
                only_repo=args.only_repo,
                only_project_root=args.only_project_root,
                module_shard_index=(idx if wave_fanout else None),
                module_shard_count=(vm_count if wave_fanout else 1),
                project_cache_gcs=norm_proj_cache_gcs,
                max_run_hours=args.max_run_hours,
                concurrency=args.concurrency if args.concurrency > 0 else None,
                toolchain_filter=args.toolchain,
                auto_delete=not args.no_auto_delete,
                service_account=args.service_account,
            )
            commands.append({"instance_name": inst_name, "zone": zone, "shard_index": idx, "command": cmd})

        if args.dry_run:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "fleet_id": fleet_id,
                        "vm_count": vm_count,
                        "machine_type": args.machine_type,
                        "max_run_hours": args.max_run_hours,
                        "auto_scale": scale_info,
                        "plan": plan,
                        "instances": commands,
                    },
                    indent=2,
                )
            )
            return 0

        env = {**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"}
        launched, errors = launch_spot_commands_with_zone_fallback(commands, zones=zones, env=env)
        print(
            json.dumps(
                {
                    "fleet_id": fleet_id,
                    "launched": launched,
                    "errors": errors,
                    "teardown_command": f"python3 scripts/gcp_t0_spot_fleet.py teardown --project {args.project} --fleet-id {fleet_id}",
                },
                indent=2,
            )
        )
        return 0 if not errors else 1

    if args.command == "status":
        auth_ok, auth_err = _check_gcloud_auth(args.project)
        vms: list[dict[str, Any]] = []
        vm_error = ""
        if auth_ok:
            proc = subprocess.run(
                [
                    "gcloud",
                    "compute",
                    "instances",
                    "list",
                    f"--project={args.project}",
                    "--filter=labels.app=gigalean AND labels.role=t0-spot-worker",
                    "--format=json",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                env={**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"},
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout)
                for inst in raw:
                    vms.append(
                        {
                            "name": inst.get("name"),
                            "zone": str(inst.get("zone", "")).rsplit("/", 1)[-1],
                            "machine_type": str(inst.get("machineType", "")).rsplit("/", 1)[-1],
                            "status": inst.get("status"),
                            "labels": inst.get("labels", {}),
                            "creation_timestamp": inst.get("creationTimestamp"),
                        }
                    )
            else:
                vm_error = (proc.stderr or proc.stdout).strip()[:300]
        else:
            vm_error = auth_err

        cov: dict[str, Any] = {}
        try:
            cov = _fetch_json(f"{args.api_url.rstrip('/')}/api/v1/t0/coverage")
        except Exception as exc:
            cov = {"error": str(exc)}

        print(json.dumps({"active_spot_vms": vms, "vm_query_error": vm_error, "coverage": cov}, indent=2))
        return 0

    if args.command == "teardown":
        auth_ok, auth_err = _check_gcloud_auth(args.project)
        if not auth_ok:
            print(f"ERROR: gcloud not authenticated: {auth_err}", file=sys.stderr)
            return 2
        flt = "labels.app=gigalean AND labels.role=t0-spot-worker"
        if args.fleet_id:
            flt += f" AND labels.fleet-id={args.fleet_id.strip().lower()}"
        env = {**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"}
        proc = subprocess.run(
            [
                "gcloud",
                "compute",
                "instances",
                "list",
                f"--project={args.project}",
                f"--filter={flt}",
                "--format=json(name,zone)",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        if proc.returncode != 0:
            print(proc.stderr or proc.stdout, file=sys.stderr)
            return 1
        targets = json.loads(proc.stdout or "[]")
        deleted: list[dict[str, Any]] = []
        if args.dry_run:
            for t in targets:
                name = str(t.get("name") or "")
                zone = str(t.get("zone") or "").rsplit("/", 1)[-1]
                if not name or not zone:
                    continue
                cmd = ["gcloud", "compute", "instances", "delete", name, f"--project={args.project}", f"--zone={zone}", "--quiet"]
                deleted.append({"name": name, "zone": zone, "command": cmd})
        else:
            from concurrent.futures import ThreadPoolExecutor

            by_zone: dict[str, list[str]] = {}
            for t in targets:
                name = str(t.get("name") or "")
                zone = str(t.get("zone") or "").rsplit("/", 1)[-1]
                if name and zone:
                    by_zone.setdefault(zone, []).append(name)

            def _del_zone(item: tuple[str, list[str]]) -> list[dict[str, Any]]:
                z, names = item
                cmd = ["gcloud", "compute", "instances", "delete", *names, f"--project={args.project}", f"--zone={z}", "--quiet"]
                dproc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=env)
                err_s = dproc.stderr.strip()[:200]
                return [{"name": nm, "zone": z, "ok": dproc.returncode == 0, "stderr": err_s} for nm in names]

            if by_zone:
                with ThreadPoolExecutor(max_workers=min(12, len(by_zone))) as ex:
                    for batch in ex.map(_del_zone, sorted(by_zone.items())):
                        deleted.extend(batch)
        print(json.dumps({"dry_run": args.dry_run, "targets": deleted}, indent=2))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
