"""Tests for monorepo efficiency (sparse repo cache, scoped T3 audit, repo-affine sharding,
SHA-keyed failure cooldown, circuit breaker) and writable `.lake/config` symlink shims."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys
import urllib.error

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gigalean.asgi_app import create_asgi_app
from gigalean.t0_corpus import (
    T0_VERIFIER_STRATEGY_VERSION,
    assign_queue_shards,
    init_t0_receipts_db,
    record_project_run,
    record_project_runs_batch,
    select_unverified_t0_work_queue,
)
from gigalean.t0_pools import seed_workspace_from_cslib_pool, seed_workspace_from_pool
from gigalean.t3_audit import audit_repo_directory, init_t3_audit_db, upsert_repo_t3_audit
import scripts.run_t0_corpus_worker as worker_mod


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def _run_asgi(
    app,
    method: str,
    path: str,
    *,
    query: str = "",
    body: dict | None = None,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict]:
    sent: list[dict] = []
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""

    async def receive():
        return {"type": "http.request", "body": raw_body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode("ascii"),
        "headers": headers or [],
    }
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(payload.decode("utf-8"))


def test_symlink_pool_seeding_provides_writable_lake_config_shims(tmp_path: Path) -> None:
    """Mathlib & CSLib symlink overlays keep `.lake/build` zero-copy while making `.lake/config` writable."""
    pool = tmp_path / "mathlib_pool"
    _write(pool, ".lake/build/lib/lean/Mathlib.olean", "big-olean")
    _write(pool, ".lake/config/mathlib", "pool-cfg")
    _write(pool, ".lake/lakefile.olean.trace", "trace-1")
    _write(pool, ".git/config", "[remote \"origin\"]\n\turl = https://example.com/mathlib4\n")
    _write(pool, ".lake/packages/aesop/.lake/build/lib/lean/Aesop.olean", "aesop-olean")
    _write(pool, ".lake/packages/aesop/.lake/config/aesop", "aesop-cfg")

    proj = tmp_path / "proj"
    proj.mkdir()
    seed_workspace_from_pool(pool, proj, mode="symlink")

    m_dir = proj / ".lake" / "packages" / "mathlib"
    assert (m_dir / ".lake").is_dir() and not (m_dir / ".lake").is_symlink()
    assert (m_dir / ".lake" / "build").is_symlink()
    assert (m_dir / ".lake" / "config").is_dir() and not (m_dir / ".lake" / "config").is_symlink()
    assert (m_dir / ".lake" / "lakefile.olean.trace").is_file() and not (m_dir / ".lake" / "lakefile.olean.trace").is_symlink()

    # Mutating `.lake/config/mathlib` and trace inside workspace must NOT mutate the pool
    (m_dir / ".lake" / "config" / "mathlib").write_text("rewritten-in-ws", encoding="utf-8")
    (m_dir / ".lake" / "lakefile.olean.trace").write_text("trace-ws", encoding="utf-8")
    assert (pool / ".lake" / "config" / "mathlib").read_text(encoding="utf-8") == "pool-cfg"
    assert (pool / ".lake" / "lakefile.olean.trace").read_text(encoding="utf-8") == "trace-1"

    # Transitive packages (aesop) also get writable `.lake/config`
    aesop_cfg = proj / ".lake" / "packages" / "aesop" / ".lake" / "config" / "aesop"
    assert aesop_cfg.is_file() and not aesop_cfg.is_symlink()
    aesop_cfg.write_text("aesop-ws", encoding="utf-8")
    assert (pool / ".lake" / "packages" / "aesop" / ".lake" / "config" / "aesop").read_text(encoding="utf-8") == "aesop-cfg"

    # CSLib pool seeding uses the same writable `.lake/config` shim
    cslib_pool = tmp_path / "cslib_pool"
    _write(cslib_pool, ".lake/build/lib/lean/Cslib.olean", "cslib-olean")
    _write(cslib_pool, ".lake/config/cslib", "cslib-cfg")
    proj2 = tmp_path / "proj2"
    proj2.mkdir()
    seed_workspace_from_cslib_pool(cslib_pool, proj2, mode="symlink")
    c_cfg = proj2 / ".lake" / "packages" / "cslib" / ".lake" / "config" / "cslib"
    assert c_cfg.is_file() and not c_cfg.is_symlink()
    c_cfg.write_text("cslib-ws", encoding="utf-8")
    assert (cslib_pool / ".lake" / "config" / "cslib").read_text(encoding="utf-8") == "cslib-cfg"


def test_scoped_audit_repo_directory_matches_full_audit_bit_for_bit(tmp_path: Path) -> None:
    """`audit_repo_directory(..., project_root=...)` matches full-repo `cone_sha256` and metadata exactly."""
    repo = tmp_path / "mono"
    _write(repo, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(
        repo,
        "lake-manifest.json",
        json.dumps(
            {
                "version": "1.1.0",
                "packages": [
                    {"name": "mathlib", "type": "git", "rev": "1111222233334444555566667777888899990000"}
                ],
            }
        ),
    )
    # Root Lake project
    _write(repo, "lakefile.toml", 'name = "rootpkg"\n[[lean_lib]]\nname = "RootPkg"\n')
    _write(repo, "RootPkg.lean", "theorem root_ok : 1 = 1 := rfl\n")

    # Sibling subproject p1 (inherits root lean-toolchain & lake-manifest.json) with nested child
    _write(repo, "receipts/p1/project/lakefile.toml", 'name = "p1"\n[[lean_lib]]\nname = "P1"\n')
    _write(repo, "receipts/p1/project/P1/Base.lean", "theorem base_ok : True := trivial\n")
    _write(repo, "receipts/p1/project/P1/Main.lean", "import P1.Base\ntheorem main_ok : True := base_ok\n")
    _write(repo, "receipts/p1/project/nested/lakefile.toml", 'name = "nested"\n[[lean_lib]]\nname = "Nested"\n')
    _write(repo, "receipts/p1/project/nested/Nested.lean", "theorem nested_sorry : False := by sorry\n")

    # Sibling subproject p2 (overrides toolchain, contains sorry)
    _write(repo, "receipts/p2/project/lean-toolchain", "leanprover/lean4:v4.36.0\n")
    _write(repo, "receipts/p2/project/lakefile.toml", 'name = "p2"\n[[lean_lib]]\nname = "P2"\n')
    _write(repo, "receipts/p2/project/P2.lean", "theorem p2_sorry : False := by sorry\n")

    full = audit_repo_directory(repo, full_name="demo/mono", head_sha="a" * 40)
    scoped_p1 = audit_repo_directory(
        repo, full_name="demo/mono", head_sha="a" * 40, project_root="receipts/p1/project"
    )
    scoped_root = audit_repo_directory(
        repo, full_name="demo/mono", head_sha="a" * 40, project_root=""
    )

    full_p1_files = [f for f in full["files"] if f["project_root"] == "receipts/p1/project"]
    full_p1_proj = next(p for p in full["projects"] if p["project_root"] == "receipts/p1/project")
    assert scoped_p1["files"] == full_p1_files
    assert scoped_p1["projects"] == [full_p1_proj]
    assert len(scoped_p1["files"]) == 2
    assert scoped_p1["projects"][0]["lean_toolchain"] == "leanprover/lean4:v4.37.1"
    assert scoped_p1["projects"][0]["mathlib_rev"] == "1111222233334444555566667777888899990000"

    full_root_files = [f for f in full["files"] if f["project_root"] == ""]
    full_root_proj = next(p for p in full["projects"] if p["project_root"] == "")
    assert scoped_root["files"] == full_root_files
    assert scoped_root["projects"] == [full_root_proj]


def test_assign_queue_shards_preserves_monorepo_affinity_within_mega_pool() -> None:
    """When splitting a mega-pool across shards, sibling subprojects of a monorepo stay on 1 shard."""
    pk = "leanprover/lean4:v4.37.1|megarev"
    items: list[dict] = []
    for m_idx in range(4):
        for s_idx in range(5):
            items.append(
                {
                    "repo": f"org/monorepo_{m_idx}",
                    "project_root": f"sub/p{s_idx}",
                    "head_sha": f"{m_idx:040x}",
                    "pool_key": pk,
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "mathlib_rev": "megarev",
                    "unverified_files": 10,
                    "unverified_unique_cones": 10,
                }
            )

    shards = assign_queue_shards(items, 4)
    assert sum(len(s) for s in shards) == 20
    # Each of the 4 monorepos must land atomically on a single shard (5 subprojects per shard).
    for m_idx in range(4):
        owning_shards = {
            s_i for s_i, sh in enumerate(shards) if any(x["repo"] == f"org/monorepo_{m_idx}" for x in sh)
        }
        assert len(owning_shards) == 1
    assert [len(sh) for sh in shards] == [5, 5, 5, 5]


def test_repo_checkout_cache_sparse_incremental_and_relative_deps(tmp_path: Path) -> None:
    """`RepoCheckoutCache` clones once, expands sparse-checkout for siblings & `../` deps, and skips `.lake`."""
    origin = tmp_path / "origin_monorepo"
    origin.mkdir()
    _write(origin, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
    _write(origin, "shared/lakefile.toml", 'name = "shared"\n[[lean_lib]]\nname = "Shared"\n')
    _write(origin, "shared/Shared.lean", "theorem shared_ok : True := trivial\n")
    _write(origin, "sub/proj_a/lakefile.toml", 'name = "proja"\n[[lean_lib]]\nname = "ProjA"\n')
    _write(
        origin,
        "sub/proj_a/lake-manifest.json",
        json.dumps(
            {
                "version": "1.1.0",
                "packages": [{"name": "shared", "type": "path", "dir": "../../shared"}],
            }
        ),
    )
    _write(origin, "sub/proj_a/ProjA.lean", "theorem a_ok : True := trivial\n")
    # Committed .lake artifact must never be materialized into the isolated temp workdir
    _write(origin, "sub/proj_a/.lake/packages/PaperLib/Huge.lean", "-- committed bloat\n")
    _write(origin, "sub/proj_b/lakefile.toml", 'name = "projb"\n[[lean_lib]]\nname = "ProjB"\n')
    _write(origin, "sub/proj_b/ProjB.lean", "theorem b_ok : True := trivial\n")
    _write(origin, "unrelated/Giant.lean", "-- should stay unmaterialized\n")

    git_env = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "--quiet"], cwd=origin, check=True)
    subprocess.run(["git", "add", "."], cwd=origin, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "init"], cwd=origin, check=True, env={**git_env, "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=origin, text=True).strip()

    cache = worker_mod.RepoCheckoutCache(tmp_path / "repo_cache", max_repos=4, enable_sparse=True)
    try:
        wd_a = tmp_path / "wd_a"
        err_a = cache.prepare_workdir(
            "demo/mono",
            head_sha,
            "sub/proj_a",
            wd_a,
            git_url=origin.as_uri(),
        )
        assert err_a is None
        assert (wd_a / "lean-toolchain").is_file()
        assert (wd_a / "sub" / "proj_a" / "ProjA.lean").is_file()
        assert (wd_a / "shared" / "Shared.lean").is_file()
        assert not (wd_a / "sub" / "proj_a" / ".lake").exists()
        assert not (wd_a / "sub" / "proj_b").exists()
        assert not (wd_a / "unrelated").exists()

        wd_b = tmp_path / "wd_b"
        err_b = cache.prepare_workdir(
            "demo/mono",
            head_sha,
            "sub/proj_b",
            wd_b,
            git_url=origin.as_uri(),
        )
        assert err_b is None
        assert (wd_b / "lean-toolchain").is_file()
        assert (wd_b / "sub" / "proj_b" / "ProjB.lean").is_file()
        assert not (wd_b / "sub" / "proj_a").exists()
        assert not (wd_b / "unrelated").exists()

        assert cache.stats["clones"] == 1
        assert cache.stats["cache_hits"] == 1
        assert cache.stats["sparse_adds"] >= 2
    finally:
        cache.close()
    assert not (tmp_path / "repo_cache").exists()


def test_project_runs_api_cooldown_and_verifier_version_invalidation(tmp_path: Path, monkeypatch) -> None:
    """`POST /api/v1/t0/project-runs` puts failed SHAs on cooldown while respecting new SHAs & verifier upgrades."""
    t3_db = tmp_path / "gigalean_t3_audit.db"
    t0_db = tmp_path / "gigalean_t0_receipts.db"
    init_t3_audit_db(t3_db)
    init_t0_receipts_db(t0_db)

    for name, sha in (("repo_a", "a" * 40), ("repo_b", "b" * 40)):
        rdir = tmp_path / name
        _write(rdir, "lean-toolchain", "leanprover/lean4:v4.37.1\n")
        _write(rdir, "lakefile.toml", f'name = "{name}"\n[[lean_lib]]\nname = "{name.title()}"\n')
        _write(rdir, f"{name.title()}.lean", "theorem ok : 1 = 1 := rfl\n")
        rep = audit_repo_directory(rdir, full_name=f"demo/{name}", head_sha=sha)
        upsert_repo_t3_audit(t3_db, rep)

    monkeypatch.setenv("GIGALEAN_T3_DB", str(t3_db))
    monkeypatch.setenv("GIGALEAN_T0_RECEIPTS_DB", str(t0_db))
    monkeypatch.setenv("GIGALEAN_T0_WORKER_KEYS", "runs-test-key")
    monkeypatch.setenv("GIGALEAN_RATE_LIMIT_ENABLED", "0")

    app = create_asgi_app(REPO_ROOT)

    # Unauthenticated POST must fail closed (401)
    st_unauth, _ = _run_asgi(
        app,
        "POST",
        "/api/v1/t0/project-runs",
        body={"runs": [{"repo": "demo/repo_a", "project_root": "", "head_sha": "a" * 40, "status": "t0_build_error"}]},
    )
    assert st_unauth == 401

    # Authenticated POST records failure for demo/repo_a at sha_a under current verifier version
    st_ok, d_ok = _run_asgi(
        app,
        "POST",
        "/api/v1/t0/project-runs",
        body={
            "runs": [
                {
                    "repo": "demo/repo_a",
                    "project_root": "",
                    "head_sha": "a" * 40,
                    "lean_toolchain": "leanprover/lean4:v4.37.1",
                    "status": "t0_build_error",
                    "files_verified": 0,
                    "error_summary": "broken build",
                }
            ]
        },
        headers=[(b"content-type", b"application/json"), (b"x-gigalean-key", b"runs-test-key")],
    )
    assert st_ok == 200
    assert d_ok["ok"] is True
    assert d_ok["accepted"] == 1

    # Default GET /api/v1/t0/queue skips failed demo/repo_a@sha_a; include_failed=1 shows both
    st_q1, d_q1 = _run_asgi(app, "GET", "/api/v1/t0/queue")
    assert st_q1 == 200
    assert [x["repo"] for x in d_q1["queue"]] == ["demo/repo_b"]

    st_q2, d_q2 = _run_asgi(app, "GET", "/api/v1/t0/queue", query="include_failed=1")
    assert st_q2 == 200
    assert {x["repo"] for x in d_q2["queue"]} == {"demo/repo_a", "demo/repo_b"}

    # Older verifier_version failures automatically re-enter the queue
    record_project_run(
        t0_db,
        {
            "repo": "demo/repo_a",
            "project_root": "",
            "head_sha": "a" * 40,
            "status": "t0_build_error",
            "files_verified": 0,
            "verifier_version": "v1-old-buggy",
        },
    )
    q_after_upgrade = select_unverified_t0_work_queue(t3_db, t0_db)
    assert {x["repo"] for x in q_after_upgrade} == {"demo/repo_a", "demo/repo_b"}

    # Monotonic guard: an existing t0_verified run cannot be downgraded to t0_build_error
    record_project_run(
        t0_db,
        {
            "repo": "demo/repo_b",
            "project_root": "",
            "head_sha": "b" * 40,
            "status": "t0_verified",
            "files_verified": 1,
            "verifier_version": T0_VERIFIER_STRATEGY_VERSION,
        },
    )
    res_mono = record_project_runs_batch(
        t0_db,
        [
            {
                "repo": "demo/repo_b",
                "project_root": "",
                "head_sha": "b" * 40,
                "status": "t0_build_error",
                "files_verified": 0,
            }
        ],
    )
    assert res_mono["preserved_verified"] == 1
    assert res_mono["accepted"] == 0


def test_push_project_runs_remote_handles_404_gracefully(monkeypatch) -> None:
    """Workers stay backwards-compatible when pushing project runs to an older API server returning 404."""

    def _raise_404(req, timeout=60):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs=None, fp=None)

    monkeypatch.setattr(worker_mod.urllib.request, "urlopen", _raise_404)
    res = worker_mod._push_project_runs_remote(
        "https://api.gigalean.org",
        api_key="k",
        runs=[{"repo": "demo/a", "project_root": "", "head_sha": "a" * 40, "status": "t0_build_error"}],
    )
    assert res["ok"] is False
    assert res["unsupported"] is True
