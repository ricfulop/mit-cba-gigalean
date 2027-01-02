"""Tests for GCS Mathlib `.olean` base pool caching (`gigalean/t0_pools.py` + Spot fleet wiring)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.header_snapshots import POOL_SNAPSHOTS_DIRNAME
from gigalean.t0_corpus import init_t0_receipts_db, make_pool_key
from gigalean.t0_pools import (
    find_ready_pool_dir,
    pool_dir_for_key,
    pool_gcs_object_uri,
    resolve_t0_pool_gcs_uri,
    restore_mathlib_pool_from_gcs,
    upload_mathlib_pool_to_gcs,
    warm_mathlib_pool,
)
import scripts.gcp_t0_spot_fleet as spot_fleet


def _install_fake_gcloud(bin_dir: Path, gcs_store: Path) -> Path:
    """Install a deterministic local fake `gcloud` CLI implementing `gcloud storage cp`."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    gcs_store.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "gcloud"
    script.write_text(
        f"""#!{sys.executable}
import os
from pathlib import Path
import shutil
import sys

STORE = Path({str(gcs_store)!r})
args = sys.argv[1:]
if len(args) < 4 or args[0] != "storage" or args[1] != "cp":
    sys.stderr.write(f"unsupported fake gcloud args: {{args}}\\n")
    sys.exit(2)

if_gen_zero = False
rest = []
for a in args[2:]:
    if a == "--if-generation-match=0":
        if_gen_zero = True
    else:
        rest.append(a)

if len(rest) != 2:
    sys.stderr.write(f"expected src dst, got {{rest}}\\n")
    sys.exit(2)

src, dst = rest

def _gcs_path(uri: str) -> Path:
    rel = uri.removeprefix("gs://")
    return STORE / rel

if dst.startswith("gs://"):
    p_dst = _gcs_path(dst)
    if if_gen_zero and p_dst.exists():
        sys.stderr.write("ERROR: (gcloud.storage.cp) HTTPError 412: At least one of the pre-conditions you specified did not hold. (PreconditionFailed)\\n")
        sys.exit(1)
    p_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, p_dst)
    sys.exit(0)
elif src.startswith("gs://"):
    p_src = _gcs_path(src)
    if not p_src.is_file():
        sys.stderr.write(f"ERROR: The following URLs matched no objects or files: {{src}}\\n")
        sys.exit(1)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p_src, dst)
    sys.exit(0)
else:
    sys.stderr.write("neither src nor dst is gs://\\n")
    sys.exit(2)
""",
        encoding="utf-8",
    )
    os.chmod(script, 0o755)
    return script


def _make_sample_pool(pool_dir: Path) -> None:
    (pool_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib").mkdir(parents=True, exist_ok=True)
    (pool_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean").write_bytes(b"OLEAN_MATHLIB_V1")
    (pool_dir / ".lake" / "build" / "lib" / "lean" / "Mathlib" / "Init.olean").write_bytes(b"OLEAN_INIT_V1")
    (pool_dir / ".lake" / "packages" / "aesop" / ".lake" / "build" / "lib" / "lean").mkdir(parents=True, exist_ok=True)
    (pool_dir / ".lake" / "packages" / "aesop" / ".lake" / "build" / "lib" / "lean" / "Aesop.olean").write_bytes(b"OLEAN_AESOP")
    (pool_dir / ".git").mkdir(parents=True, exist_ok=True)
    (pool_dir / ".git" / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
    (pool_dir / "Mathlib.lean").write_text("import Mathlib.Init\n", encoding="utf-8")
    # Valid internal relative symlink (must survive round-trip)
    os.symlink("Mathlib.lean", pool_dir / "MathlibLink.lean")
    # Machine-local header snapshots (must be excluded from GCS archive)
    snap_dir = pool_dir / POOL_SNAPSHOTS_DIRNAME
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / "Mathlib__abcd.snap").write_bytes(b"LOCAL_ONLY_SNAP")
    (snap_dir / "Mathlib__abcd.snap.deps").write_text('[{"olean":"/local/path"}]', encoding="utf-8")


def test_resolve_and_object_uri_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIGALEAN_T0_POOL_GCS_URI", raising=False)
    assert resolve_t0_pool_gcs_uri() is None
    assert resolve_t0_pool_gcs_uri("") is None
    assert resolve_t0_pool_gcs_uri("gs://yoloneer-gigalean-t0-pools/") == "gs://yoloneer-gigalean-t0-pools"
    assert resolve_t0_pool_gcs_uri("gs://my-bucket/pools/prod/") == "gs://my-bucket/pools/prod"

    monkeypatch.setenv("GIGALEAN_T0_POOL_GCS_URI", "gs://env-bucket/prefix/")
    assert resolve_t0_pool_gcs_uri() == "gs://env-bucket/prefix"
    assert resolve_t0_pool_gcs_uri("gs://explicit-bucket") == "gs://explicit-bucket"

    for bad in (
        "https://storage.googleapis.com/bucket",
        "gs://bucket,injected=1",
        "gs://bucket/a/../b",
        "gs://bucket;rm -rf /",
        "gs://UPPERCASE-BUCKET",
        "gs://",
    ):
        with pytest.raises(ValueError):
            resolve_t0_pool_gcs_uri(bad)

    uri = pool_gcs_object_uri(
        "gs://yoloneer-gigalean-t0-pools/",
        "leanprover_lean4_v4.24.0__abcdef012345__1122334455",
        platform_tag="linux-x86_64",
    )
    assert uri == "gs://yoloneer-gigalean-t0-pools/v1/linux-x86_64/leanprover_lean4_v4.24.0__abcdef012345__1122334455.tar.zst"

    for bad_name in ("../escape", "dir/sub", "..", "."):
        with pytest.raises(ValueError):
            pool_gcs_object_uri("gs://yoloneer-gigalean-t0-pools", bad_name, platform_tag="linux-x86_64")


def test_upload_and_restore_roundtrip_zstd_and_gz_and_precondition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bin = tmp_path / "fake_bin"
    gcs_store = tmp_path / "gcs_store"
    _install_fake_gcloud(fake_bin, gcs_store)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    pools_dir = tmp_path / "pools"
    pool_name = "leanprover_lean4_v4.24.0__a1b2c3d4e5f6__0123456789"
    pool_dir = pools_dir / pool_name
    _make_sample_pool(pool_dir)

    # 1. First upload (uses .tar.zst if zstd installed, else .tar.gz)
    ul = upload_mathlib_pool_to_gcs(
        pool_dir,
        gcs_cache_uri="gs://test-t0-pools",
        pool_key="leanprover/lean4:v4.24.0|a1b2c3d4e5f6",
        lean_toolchain="leanprover/lean4:v4.24.0",
        mathlib_rev="a1b2c3d4e5f6",
        olean_count=3,
        platform_tag="linux-x86_64",
    )
    assert ul["ok"] is True
    assert ul["uploaded"] is True
    assert ul["already_exists"] is False
    assert ul["archive_bytes"] > 0
    assert (gcs_store / "test-t0-pools" / "v1" / "linux-x86_64" / f"{pool_name}.meta.json").is_file()

    # 2. Second concurrent upload hits 412 PreconditionFailed -> clean already_exists!
    ul2 = upload_mathlib_pool_to_gcs(
        pool_dir,
        gcs_cache_uri="gs://test-t0-pools",
        platform_tag="linux-x86_64",
    )
    assert ul2["ok"] is True
    assert ul2["uploaded"] is False
    assert ul2["already_exists"] is True

    # 3. Restore into a fresh pools directory (simulating brand-new Spot VM)
    restore_pools = tmp_path / "restored_pools"
    target = restore_pools / pool_name
    res = restore_mathlib_pool_from_gcs(
        target,
        gcs_cache_uri="gs://test-t0-pools",
        platform_tag="linux-x86_64",
    )
    assert res["hit"] is True
    assert res["olean_count"] == 3
    assert (target / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean").read_bytes() == b"OLEAN_MATHLIB_V1"
    assert (target / ".lake" / "packages" / "aesop" / ".lake" / "build" / "lib" / "lean" / "Aesop.olean").is_file()
    assert (target / "MathlibLink.lean").is_symlink()
    assert os.readlink(target / "MathlibLink.lean") == "Mathlib.lean"
    # Machine-local header snapshots must NOT have been packed into GCS archive
    assert not (target / POOL_SNAPSHOTS_DIRNAME).exists()
    # Zero leftover temp files/dirs in parent
    assert [p.name for p in restore_pools.iterdir()] == [pool_name]

    # 4. Also explicitly test .tar.gz fallback when zstd is absent from PATH
    tar_bin = shutil.which("tar")
    assert tar_bin is not None
    no_zstd_bin = tmp_path / "no_zstd_bin"
    no_zstd_bin.mkdir()
    os.symlink(fake_bin / "gcloud", no_zstd_bin / "gcloud")
    os.symlink(tar_bin, no_zstd_bin / "tar")
    # Provide gzip for `tar -czf` / `tar -xzf`
    gzip_bin = shutil.which("gzip")
    if gzip_bin:
        os.symlink(gzip_bin, no_zstd_bin / "gzip")
    monkeypatch.setenv("PATH", str(no_zstd_bin))
    # `_build_env()` intentionally prepends system dirs such as `/usr/local/bin`
    # for production daemons; hide `zstd` explicitly so this fallback test stays
    # deterministic on Linux hosts where `/usr/local/bin/zstd` is installed.
    real_which = shutil.which
    monkeypatch.setattr(
        "gigalean.t0_pools.shutil.which",
        lambda cmd, mode=os.F_OK, path=None: None if cmd == "zstd" else real_which(cmd, mode=mode, path=path),
    )

    gcs_store_gz = tmp_path / "gcs_store_gz"
    _install_fake_gcloud(no_zstd_bin, gcs_store_gz)
    ul_gz = upload_mathlib_pool_to_gcs(
        pool_dir,
        gcs_cache_uri="gs://test-gz-pools",
        platform_tag="linux-x86_64",
    )
    assert ul_gz["ok"] is True
    assert ul_gz["uploaded"] is True
    assert ul_gz["object_uri"].endswith(".tar.gz")

    target_gz = tmp_path / "restored_gz" / pool_name
    res_gz = restore_mathlib_pool_from_gcs(
        target_gz,
        gcs_cache_uri="gs://test-gz-pools",
        platform_tag="linux-x86_64",
    )
    assert res_gz["hit"] is True
    assert res_gz["object_uri"].endswith(".tar.gz")
    assert res_gz["olean_count"] == 3
    assert not (target_gz / POOL_SNAPSHOTS_DIRNAME).exists()


def test_warm_mathlib_pool_write_through_and_gcs_hit_skips_git_and_lake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bin = tmp_path / "fake_bin"
    gcs_store = tmp_path / "gcs_store"
    _install_fake_gcloud(fake_bin, gcs_store)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    tc = "leanprover/lean4:v4.37.1"
    mrev = "a1b2c3d4e5f60000000000000000000000000000"
    real_run = subprocess.run
    git_lake_calls: list[list[str]] = []
    snap_calls: list[Path] = []

    def fake_run(cmd, *args, **kwargs):
        if isinstance(cmd, list) and cmd:
            if cmd[0] == "git":
                git_lake_calls.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "lake" and cmd[1:4] == ["exe", "cache", "get"]:
                git_lake_calls.append(list(cmd))
                cwd = Path(kwargs["cwd"])
                (cwd / ".lake" / "build" / "lib" / "lean").mkdir(parents=True, exist_ok=True)
                (cwd / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean").write_bytes(b"MATHLIB_OLEAN")
                return subprocess.CompletedProcess(cmd, 0, "cache ok", "")
        return real_run(cmd, *args, **kwargs)

    def fake_warm_snaps(pdir: Path, **kwargs):
        snap_calls.append(Path(pdir))
        return {"supported": True, "ready_count": 2, "snapshots": []}

    monkeypatch.setattr("gigalean.t0_pools.subprocess.run", fake_run)
    monkeypatch.setattr("gigalean.t0_pools.warm_pool_header_snapshots", fake_warm_snaps)

    # VM 1: cold miss -> runs git + lake exe cache get -> uploads to GCS
    pools_vm1 = tmp_path / "vm1_pools"
    db_vm1 = tmp_path / "vm1.db"
    init_t0_receipts_db(db_vm1)
    r1 = warm_mathlib_pool(
        pools_vm1,
        db_vm1,
        lean_toolchain=tc,
        mathlib_rev=mrev,
        gcs_cache_uri="gs://shared-pools",
    )
    assert r1["ok"] is True
    assert r1["cached"] is False
    assert r1["gcs_hit"] is False
    assert r1["gcs_upload"]["ok"] is True
    assert r1["gcs_upload"]["uploaded"] is True
    assert len(git_lake_calls) == 5  # 4 git steps + 1 lake exe cache get
    assert len(snap_calls) == 1

    # VM 2: fresh empty disk + fresh SQLite DB -> restores from GCS, ZERO git/lake calls!
    git_lake_calls.clear()
    snap_calls.clear()
    pools_vm2 = tmp_path / "vm2_pools"
    db_vm2 = tmp_path / "vm2.db"
    init_t0_receipts_db(db_vm2)
    r2 = warm_mathlib_pool(
        pools_vm2,
        db_vm2,
        lean_toolchain=tc,
        mathlib_rev=mrev,
        gcs_cache_uri="gs://shared-pools",
    )
    assert r2["ok"] is True
    assert r2["cached"] is True
    assert r2["gcs_hit"] is True
    assert r2["olean_count"] == 1
    assert git_lake_calls == []
    # Local path-exact header snapshots are warmed cleanly after GCS restore
    assert len(snap_calls) == 1
    # Registered as ready in VM 2's SQLite DB
    ready_dir = find_ready_pool_dir(db_vm2, pools_vm2, lean_toolchain=tc, mathlib_rev=mrev)
    assert ready_dir == Path(r2["pool_dir"])


def test_restore_rejects_malicious_symlinks_zero_oleans_and_strips_stray_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bin = tmp_path / "fake_bin"
    gcs_store = tmp_path / "gcs_store"
    _install_fake_gcloud(fake_bin, gcs_store)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    pool_name = "leanprover_lean4_v4.24.0__deadbeef0000__9999999999"
    obj_rel = Path("bad-pools") / "v1" / "linux-x86_64" / f"{pool_name}.tar.gz"
    obj_path = gcs_store / obj_rel
    obj_path.parent.mkdir(parents=True, exist_ok=True)

    def _write_tar_gz(builder) -> None:
        with tarfile.open(obj_path, "w:gz") as tf:
            builder(tf)

    def _add_bytes(tf: tarfile.TarFile, arcname: str, data: bytes) -> None:
        import io

        ti = tarfile.TarInfo(arcname)
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))

    # Case 1: absolute symlink rejected
    def _abs_sym(tf: tarfile.TarFile) -> None:
        _add_bytes(tf, ".lake/build/A.olean", b"ok")
        ti = tarfile.TarInfo("evil_abs")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "/etc/passwd"
        tf.addfile(ti)

    _write_tar_gz(_abs_sym)
    dst1 = tmp_path / "dst1" / pool_name
    r1 = restore_mathlib_pool_from_gcs(dst1, gcs_cache_uri="gs://bad-pools", platform_tag="linux-x86_64")
    assert r1["hit"] is False
    assert "absolute symlink" in r1["error"]
    assert not dst1.exists()
    assert list(dst1.parent.iterdir()) == []

    # Case 2: escaping relative symlink rejected
    def _esc_sym(tf: tarfile.TarFile) -> None:
        _add_bytes(tf, ".lake/build/A.olean", b"ok")
        ti = tarfile.TarInfo(".lake/evil_rel")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "../../../../etc/passwd"
        tf.addfile(ti)

    _write_tar_gz(_esc_sym)
    dst2 = tmp_path / "dst2" / pool_name
    r2 = restore_mathlib_pool_from_gcs(dst2, gcs_cache_uri="gs://bad-pools", platform_tag="linux-x86_64")
    assert r2["hit"] is False
    assert "escaping symlink" in r2["error"]
    assert not dst2.exists()
    assert list(dst2.parent.iterdir()) == []

    # Case 3: zero .olean artifacts rejected
    def _zero_oleans(tf: tarfile.TarFile) -> None:
        _add_bytes(tf, ".lake/build/README.txt", b"no oleans")

    _write_tar_gz(_zero_oleans)
    dst3 = tmp_path / "dst3" / pool_name
    r3 = restore_mathlib_pool_from_gcs(dst3, gcs_cache_uri="gs://bad-pools", platform_tag="linux-x86_64")
    assert r3["hit"] is False
    assert "0 .olean" in r3["error"]
    assert not dst3.exists()

    # Case 4: stray .gigalean-header-snapshots from legacy archive is stripped on restore
    def _stray_snap(tf: tarfile.TarFile) -> None:
        _add_bytes(tf, ".lake/build/A.olean", b"ok")
        _add_bytes(tf, f"{POOL_SNAPSHOTS_DIRNAME}/old.snap", b"stale")

    _write_tar_gz(_stray_snap)
    dst4 = tmp_path / "dst4" / pool_name
    r4 = restore_mathlib_pool_from_gcs(dst4, gcs_cache_uri="gs://bad-pools", platform_tag="linux-x86_64")
    assert r4["hit"] is True
    assert not (dst4 / POOL_SNAPSHOTS_DIRNAME).exists()

    # Case 5: cache miss fails open cleanly
    dst5 = tmp_path / "dst5" / "missing_pool__000000000000__1111111111"
    r5 = restore_mathlib_pool_from_gcs(dst5, gcs_cache_uri="gs://bad-pools", platform_tag="linux-x86_64")
    assert r5["hit"] is False
    assert r5["reason"] == "miss"


def test_spot_fleet_and_startup_script_pool_gcs_uri_wiring() -> None:
    cmd = spot_fleet.build_spot_create_command(
        instance_name="gigalean-t0-spot-test-s00",
        project="yoloneer",
        zone="us-east4-a",
        machine_type="n2d-standard-64",
        network="default",
        startup_script_path=spot_fleet.DEFAULT_STARTUP_SCRIPT,
        fleet_id="test",
        shard_index=0,
        shard_count=4,
        api_url="https://api.gigalean.org",
        secret_name="gigalean-t0-worker-key",
        git_ref="main",
        turbo_lean_gcs="gs://yoloneer-gigalean-t0/bin/turbo-lean",
        pool_gcs_uri="gs://yoloneer-gigalean-t0-pools/",
    )
    meta_arg = next(a for a in cmd if a.startswith("--metadata="))
    assert "GIGALEAN_POOL_GCS_URI=gs://yoloneer-gigalean-t0-pools" in meta_arg

    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "gcp_t0_spot_fleet.py"),
            "launch",
            "--dry-run",
            "--count",
            "2",
            "--turbo-lean-gcs",
            "gs://yoloneer-gigalean-t0/bin/turbo-lean",
            "--pool-gcs-uri",
            "gs://yoloneer-gigalean-t0-pools",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert len(out["instances"]) == 2
    for inst in out["instances"]:
        m = next(a for a in inst["command"] if a.startswith("--metadata="))
        assert "GIGALEAN_POOL_GCS_URI=gs://yoloneer-gigalean-t0-pools" in m

    bad_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "gcp_t0_spot_fleet.py"),
            "launch",
            "--dry-run",
            "--count",
            "1",
            "--turbo-lean-gcs",
            "gs://yoloneer-gigalean-t0/bin/turbo-lean",
            "--pool-gcs-uri",
            "gs://bad,injected=1",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert bad_proc.returncode != 0

    startup_txt = (REPO_ROOT / "deploy" / "gcp-spot" / "worker_startup.sh").read_text(encoding="utf-8")
    assert "GIGALEAN_POOL_GCS_URI" in startup_txt
    assert "GIGALEAN_T0_POOL_GCS_URI" in startup_txt
    assert "--pool-gcs-uri" in startup_txt
