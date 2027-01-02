"""Lock-free immutable SQLite read pools and atomic blue/green SnapshotHandle manager.

Eliminates SQLite file-lock contention under high concurrency (>=64 workers):
- Serving DB connections open with `file:<path>?mode=ro&immutable=1` whenever no
  live `-wal` sidecar exists, taking ZERO POSIX/WAL locks across threads/workers.
- Per-worker LIFO connection pools avoid per-request connection setup & WAL-index
  re-mapping overhead.
- Blue/green snapshot swaps (`snapshots/current` symlink or atomic manifest)
  bind `/api/v1/stats`, `/api/v1/search`, `/api/v1/typesearch`, `/api/v1/decls`,
  `/api/v1/decl`, `/api/v1/decls/batch`, `/api/v1/shards/*`, and `/mcp/v1` to
  one authoritative `snapshot_id` and `repo -> commit_sha` table.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import queue
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .common import read_json, utcnow_iso

_ASCII_OPS: tuple[tuple[str, str], ...] = (
    ("<->", "↔"),
    ("->", "→"),
    ("<-", "←"),
    ("<=", "≤"),
    (">=", "≥"),
    ("!=", "≠"),
    ("/\\", "∧"),
    ("\\/", "∨"),
)

_REL_OPS: tuple[tuple[str, str], ...] = (
    ("↔", "iff"),
    ("=", "eq"),
    ("≠", "ne"),
    ("≤", "le"),
    ("≥", "ge"),
    ("<", "lt"),
    (">", "gt"),
    ("∈", "mem"),
    ("⊆", "sub"),
)

_ARITH_OPS: tuple[tuple[str, str], ...] = (
    ("∑", "sum"),
    ("∏", "prod"),
    ("∫", "int"),
    ("+", "+"),
    ("*", "*"),
    ("^", "^"),
    ("/", "/"),
    ("-", "-"),
)

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_'.]*")
_STOP_IDENTS = frozenset({
    "Prop", "Type", "Sort", "Nat", "Int", "Bool", "String", "Unit", "True", "False",
    "fun", "let", "in", "by", "if", "then", "else", "match", "with", "forall", "exists",
})


def normalize_lean_version(raw: str | None) -> str:
    """Extract normalized version core from toolchains like 'leanprover/lean4:v4.36.0' -> '4.36.0'."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.search(r"(\d+\.\d+(?:\.\d+)?(?:-[A-Za-z0-9.]+)?)", s)
    return m.group(1).lower() if m else s.lower()


def lean_version_matches(toolchain: str | None, requested: str | None) -> bool:
    """Flexible version match: '4.36.0' matches 'leanprover/lean4:v4.36.0' and '4.36' matches '4.36.0'."""
    req = normalize_lean_version(requested)
    if not req:
        return True
    tc = normalize_lean_version(toolchain)
    if not tc:
        return False
    return tc == req or tc.startswith(req + ".") or tc.startswith(req + "-")


def _split_top_level_rel(expr: str) -> tuple[str, str, str] | None:
    """Find the outermost binary relation operator (`=`, `≤`, `↔`, ...) at bracket depth 0."""
    depth = 0
    for op_ch, op_name in _REL_OPS:
        depth = 0
        for i, ch in enumerate(expr):
            if ch in "([{⦃⟨":
                depth += 1
            elif ch in ")]}⦄⟩" and depth > 0:
                depth -= 1
            elif depth == 0 and ch == op_ch:
                # Avoid `:=` or `=>`
                nxt = expr[i + 1 : i + 2]
                prv = expr[i - 1 : i]
                if op_ch == "=" and (nxt in ("=", ">") or prv in (":", "!", "<", ">")):
                    continue
                if op_ch in ("<", ">") and nxt in ("=", "-"):
                    continue
                return op_name, expr[:i].strip(), expr[i + 1 :].strip()
    return None


def extract_conclusion_head(conclusion: str) -> str:
    """Compute a compact, B-tree-indexable conclusion head key matching pure-SQL `build_lookup_sidecar`.

    Examples:
      `a + b = b + a`            -> `eq:+`
      `_ * _ = _ * _`            -> `eq:*`
      `0 ≤ x ^ 2`                -> `le:^`
      `a ↔ b`                    -> `iff`
      `ContinuousOn f s`         -> `ContinuousOn`
    """
    s = (conclusion or "").strip()
    if not s:
        return ""
    for a, u in _ASCII_OPS:
        s = s.replace(a, u)
    s = re.sub(r"\s+", " ", s).strip()
    while s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if "↔" in s:
        return "iff"
    if "=" in s and ":=" not in s:
        for sym, tag in _ARITH_OPS:
            if sym in s:
                return f"eq:{tag}"
        return "eq"
    if "≠" in s:
        return "ne"
    if "≤" in s:
        for sym, tag in (("+", "+"), ("*", "*"), ("^", "^")):
            if sym in s:
                return f"le:{tag}"
        return "le"
    if "≥" in s:
        return "ge"
    if "<" in s:
        return "lt"
    if ">" in s:
        return "gt"
    if "∈" in s:
        return "mem"
    if "⊆" in s:
        return "sub"
    tok = s.split(" ", 1)[0][:32]
    return tok


def _can_open_immutable(db_path: Path) -> bool:
    """Return True when opening with `immutable=1` is safe (no active non-empty WAL and unaliased inode)."""
    wal = Path(f"{db_path}-wal")
    try:
        st = db_path.stat()
        # A hard-linked SQLite file (st_nlink > 1) may be mutated via another path whose
        # `-wal` sidecar lives in a different directory, which would corrupt `immutable=1` readers.
        if st.st_nlink > 1:
            return False
        if wal.is_file() and wal.stat().st_size > 0:
            return False
    except OSError:
        return False
    return True


def _can_open_compiled_immutable(db_path: Path) -> bool:
    """Return True when a compiled-types sidecar is read-only and safe for `immutable=1`."""
    if not _can_open_immutable(db_path):
        return False
    try:
        return (db_path.stat().st_mode & 0o222) == 0
    except OSError:
        return False


def open_readonly_sqlite(
    db_path: Path,
    *,
    immutable: bool | None = None,
    mmap_bytes: int | None = None,
    cache_kib: int = 32768,
    timeout_sec: float = 5.0,
    register_fns: Callable[[sqlite3.Connection], None] | None = None,
) -> sqlite3.Connection:
    """Open a read-only SQLite connection tuned for zero-lock high-concurrency reads."""
    use_immutable = _can_open_immutable(db_path) if immutable is None else bool(immutable)
    uri = db_path.resolve().as_uri() + ("?mode=ro&immutable=1" if use_immutable else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True, timeout=timeout_sec, check_same_thread=False)
    conn.execute("PRAGMA query_only = ON;")
    if not use_immutable:
        conn.execute(f"PRAGMA busy_timeout = {int(timeout_sec * 1000)};")
    mmap_sz = (
        mmap_bytes
        if mmap_bytes is not None
        else int(os.environ.get("GIGALEAN_SQLITE_MMAP_BYTES", str(268435456)) or "268435456")
    )
    if mmap_sz > 0:
        conn.execute(f"PRAGMA mmap_size = {mmap_sz};")
    if cache_kib > 0:
        conn.execute(f"PRAGMA cache_size = -{int(cache_kib)};")
    conn.execute("PRAGMA temp_store = MEMORY;")
    if register_fns is not None:
        register_fns(conn)
    return conn


class ReadOnlySQLitePool:
    """Thread-safe LIFO pool of immutable/read-only SQLite connections.

    Each thread checks out a dedicated connection so concurrent workers never
    contend on a single SQLite mutex or pay per-request open/mmap overhead.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        max_size: int = 32,
        immutable: bool | None = None,
        mmap_bytes: int | None = None,
        cache_kib: int = 16384,
        register_fns: Callable[[sqlite3.Connection], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.max_size = max(2, int(max_size))
        self.immutable = _can_open_immutable(self.db_path) if immutable is None else bool(immutable)
        self.mmap_bytes = mmap_bytes
        self.cache_kib = cache_kib
        self.register_fns = register_fns
        self._pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(maxsize=self.max_size)
        self._closed = False
        self._lock = threading.Lock()

    def _new_conn(self) -> sqlite3.Connection:
        try:
            return open_readonly_sqlite(
                self.db_path,
                immutable=self.immutable,
                mmap_bytes=self.mmap_bytes,
                cache_kib=self.cache_kib,
                register_fns=self.register_fns,
            )
        except sqlite3.DatabaseError:
            if not self.immutable:
                raise
            # Defensive fallback: if an external writer mutated the file or left a WAL,
            # downgrade this pool to standard `?mode=ro` instead of surfacing SQLITE_CORRUPT.
            self._downgrade_to_mutable_ro()
            return open_readonly_sqlite(
                self.db_path,
                immutable=False,
                mmap_bytes=self.mmap_bytes,
                cache_kib=self.cache_kib,
                register_fns=self.register_fns,
            )

    def _downgrade_to_mutable_ro(self) -> None:
        with self._lock:
            self.immutable = False
        while True:
            try:
                stale = self._pool.get_nowait()
            except queue.Empty:
                break
            with contextlib.suppress(Exception):
                stale.close()

    @contextlib.contextmanager
    def acquire(self) -> Iterator[sqlite3.Connection]:
        conn: sqlite3.Connection | None = None
        try:
            conn = self._pool.get_nowait()
        except queue.Empty:
            conn = self._new_conn()
        broken = False
        try:
            yield conn
        except sqlite3.DatabaseError:
            broken = True
            if self.immutable:
                self._downgrade_to_mutable_ro()
            raise
        except sqlite3.Error:
            broken = True
            raise
        finally:
            if broken or self._closed:
                with contextlib.suppress(Exception):
                    conn.close()
            else:
                try:
                    self._pool.put_nowait(conn)
                except queue.Full:
                    with contextlib.suppress(Exception):
                        conn.close()

    def close_all(self) -> None:
        with self._lock:
            self._closed = True
        while True:
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                break
            with contextlib.suppress(Exception):
                conn.close()


class SnapshotHandle:
    """Atomic, immutable view of GigaLean's serving DBs + authoritative commit map."""

    def __init__(
        self,
        *,
        snapshot_id: str,
        built_at_utc: str | None,
        decls_db_path: Path | None,
        lookup_db_path: Path | None,
        files_db_path: Path | None,
        compiled_types_db_path: Path | None = None,
        repo_commits: dict[str, str],
        indexed_repo_commits: dict[str, str],
        repo_toolchains: dict[str, str],
        repo_meta: dict[str, dict[str, Any]],
        decl_count: int,
        repo_count: int,
        compiled_decl_count: int = 0,
        compiled_repo_count: int = 0,
        compiled_built_at_utc: str | None = None,
        compiled_repos: list[str] | None = None,
        compiled_toolchains: list[str] | None = None,
        has_decls_index: bool,
        has_is_private: bool,
        decls_immutable: bool,
        has_sorry_free_col: bool = False,
        has_sorry_files: bool = False,
        has_repo_sorry_stats: bool = False,
        files_has_sorry_free: bool = False,
        repo_id_by_name: dict[str, int] | None = None,
        register_decls_fns: Callable[[sqlite3.Connection], None] | None = None,
        pool_size: int = 32,
    ) -> None:
        self.snapshot_id = snapshot_id
        self.built_at_utc = built_at_utc
        self.decls_db_path = decls_db_path
        self.lookup_db_path = lookup_db_path
        self.files_db_path = files_db_path
        self.compiled_types_db_path = compiled_types_db_path
        self.repo_commits = repo_commits
        self.indexed_repo_commits = indexed_repo_commits
        self.repo_toolchains = repo_toolchains
        self.repo_meta = repo_meta
        self.decl_count = decl_count
        self.repo_count = repo_count
        self.compiled_decl_count = compiled_decl_count
        self.compiled_repo_count = compiled_repo_count
        self.compiled_built_at_utc = compiled_built_at_utc
        self.compiled_repos: list[str] = list(compiled_repos or [])
        self.compiled_toolchains: list[str] = list(compiled_toolchains or [])
        self.has_decls_index = has_decls_index
        self.has_is_private = has_is_private
        self.has_sorry_free_col = has_sorry_free_col
        self.has_sorry_files = has_sorry_files
        self.has_repo_sorry_stats = has_repo_sorry_stats
        self.files_has_sorry_free = files_has_sorry_free
        self.decls_immutable = decls_immutable
        self.repo_id_by_name: dict[str, int] = dict(repo_id_by_name or {})

        self.decls_pool: ReadOnlySQLitePool | None = (
            ReadOnlySQLitePool(
                decls_db_path,
                max_size=pool_size,
                immutable=decls_immutable,
                cache_kib=16384,
                register_fns=register_decls_fns,
            )
            if decls_db_path and decls_db_path.is_file()
            else None
        )
        if lookup_db_path and lookup_db_path.is_file():
            if decls_db_path and lookup_db_path.resolve() == decls_db_path.resolve():
                self.lookup_pool = self.decls_pool
            else:
                self.lookup_pool = ReadOnlySQLitePool(
                    lookup_db_path,
                    max_size=pool_size,
                    immutable=_can_open_immutable(lookup_db_path),
                    cache_kib=32768,
                )
        else:
            self.lookup_pool = None

        self.files_pool: ReadOnlySQLitePool | None = (
            ReadOnlySQLitePool(
                files_db_path,
                max_size=pool_size,
                immutable=_can_open_immutable(files_db_path),
                cache_kib=16384,
            )
            if files_db_path and files_db_path.is_file()
            else None
        )
        self.compiled_types_pool: ReadOnlySQLitePool | None = (
            ReadOnlySQLitePool(
                compiled_types_db_path,
                max_size=min(16, pool_size),
                immutable=_can_open_compiled_immutable(compiled_types_db_path),
                cache_kib=16384,
            )
            if compiled_types_db_path and compiled_types_db_path.is_file()
            else None
        )

        self._ref_lock = threading.Lock()
        self._in_flight = 0
        self._retired = False

    def inc_ref(self) -> None:
        with self._ref_lock:
            self._in_flight += 1

    def dec_ref(self) -> None:
        should_close = False
        with self._ref_lock:
            self._in_flight = max(0, self._in_flight - 1)
            if self._retired and self._in_flight == 0:
                should_close = True
        if should_close:
            self._close_pools()

    def retire(self) -> None:
        should_close = False
        with self._ref_lock:
            self._retired = True
            if self._in_flight == 0:
                should_close = True
        if should_close:
            self._close_pools()

    def _close_pools(self) -> None:
        seen: set[int] = set()
        for pool in (self.decls_pool, self.lookup_pool, self.files_pool, self.compiled_types_pool):
            if pool is not None and id(pool) not in seen:
                seen.add(id(pool))
                pool.close_all()

    def commit_sha_for(self, repo: str) -> str | None:
        """Authoritative commit SHA for a repo across all endpoints (prefers indexed repo_state when pinned)."""
        if repo in self.indexed_repo_commits and self.indexed_repo_commits[repo]:
            return self.indexed_repo_commits[repo]
        sha = self.repo_commits.get(repo)
        if sha:
            return sha
        rm = self.repo_meta.get(repo)
        return (rm or {}).get("head_sha") or None

    def indexed_commit_sha_for(self, repo: str) -> str | None:
        """Exact commit SHA stored in decls DB `repo_state` (never falls back to api/repos.json)."""
        if repo in self.indexed_repo_commits:
            return self.indexed_repo_commits[repo] or None
        return None

    def repo_id_for(self, repo: str) -> int | None:
        """Return integer repo_id for normalized `decls_index` B-tree lookups."""
        return self.repo_id_by_name.get(repo)

    def toolchain_for(self, repo: str) -> str | None:
        tc = self.repo_toolchains.get(repo)
        if tc:
            return tc
        rm = self.repo_meta.get(repo)
        return (rm or {}).get("lean_toolchain") or None

    def repos_matching_lean_version(self, lean_version: str) -> set[str]:
        out: set[str] = set()
        all_repos = set(self.repo_commits.keys()) | set(self.repo_meta.keys())
        for r in all_repos:
            if lean_version_matches(self.toolchain_for(r), lean_version):
                out.add(r)
        return out


def compute_snapshot_id(
    decls_db: Path | None,
    lookup_db: Path | None,
    meta: dict[str, Any],
    repo_commits: dict[str, str],
) -> str:
    """Produce a short, deterministic snapshot_id identifying the exact serving state."""
    explicit = str(meta.get("snapshot_id") or "").strip()
    if explicit:
        return explicit
    h = hashlib.sha256()
    if decls_db and decls_db.is_file():
        st = decls_db.stat()
        h.update(f"decls:{decls_db.name}:{st.st_size}:{int(st.st_mtime)}:".encode("utf-8"))
    if lookup_db and lookup_db.is_file():
        st = lookup_db.stat()
        h.update(f"lookup:{lookup_db.name}:{st.st_size}:{int(st.st_mtime)}:".encode("utf-8"))
    h.update(f"count:{meta.get('decl_count', 0)}:{meta.get('built_at_utc', '')}:".encode("utf-8"))
    # Include sorted sample/full repo commit map so any commit change changes snapshot_id
    for k in sorted(repo_commits):
        h.update(f"{k}={repo_commits[k]}\n".encode("utf-8"))
    return f"snap-{h.hexdigest()[:16]}"


def activate_snapshot_symlink(snapshots_root: Path, snapshot_dir: Path) -> Path:
    """Atomically switch `<snapshots_root>/current` symlink to `snapshot_dir`."""
    snapshots_root.mkdir(parents=True, exist_ok=True)
    target = snapshot_dir.resolve()
    link_path = snapshots_root / "current"
    tmp_link = snapshots_root / f".current.tmp.{os.getpid()}.{time.time_ns()}"
    if tmp_link.exists() or tmp_link.is_symlink():
        tmp_link.unlink()
    os.symlink(str(target), str(tmp_link))
    os.replace(str(tmp_link), str(link_path))
    return link_path


class SnapshotManager:
    """Manages the active atomic SnapshotHandle with lock-free hot-path reads and blue/green reload."""

    def __init__(
        self,
        repo_root: Path,
        *,
        decls_db_path: Path | None = None,
        files_db_path: Path | None = None,
        register_decls_fns: Callable[[sqlite3.Connection], None] | None = None,
        pool_size: int = 32,
        reload_interval_sec: float | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._explicit_decls_db = Path(decls_db_path).resolve() if decls_db_path else None
        self._explicit_files_db = Path(files_db_path).resolve() if files_db_path else None
        self._register_decls_fns = register_decls_fns
        self._pool_size = max(4, int(pool_size))
        if reload_interval_sec is None:
            reload_interval_sec = float(os.environ.get("GIGALEAN_SNAPSHOT_RELOAD_SEC", "0.0") or "0.0")
        self._reload_interval_sec = max(0.0, float(reload_interval_sec))

        self._lock = threading.Lock()
        self._active: SnapshotHandle | None = None
        self._active_key: tuple[Any, ...] | None = None
        self._last_check_mono = 0.0

    def _resolve_paths(self) -> tuple[Path | None, Path | None, Path | None, Path | None, dict[str, Any]]:
        """Resolve (decls_db, lookup_db, files_db, compiled_types_db, manifest) supporting snapshots/current."""
        manifest: dict[str, Any] = {}
        decls_db: Path | None = None
        lookup_db: Path | None = None
        compiled_db: Path | None = None

        # 1. Check explicit GIGALEAN_SNAPSHOT_DIR or `<data_dir>/snapshots/current`
        env_snap = os.environ.get("GIGALEAN_SNAPSHOT_DIR", "").strip()
        snap_dir: Path | None = None
        data_root: Path | None = None
        if env_snap:
            p = Path(env_snap)
            if p.is_dir():
                snap_dir = p.resolve()
        if snap_dir is None and self._explicit_decls_db is not None:
            # Handle both `/data/gigalean_decls.db` and symlink-resolved `/data/snapshots/snap-xxx/decls.db`
            base_dir = self._explicit_decls_db.parent
            if base_dir.parent.name == "snapshots":
                base_dir = base_dir.parent.parent
            data_root = base_dir
            cand = base_dir / "snapshots" / "current"
            if cand.is_dir():
                snap_dir = cand.resolve()
        if data_root is None and snap_dir is not None and snap_dir.parent.name == "snapshots":
            data_root = snap_dir.parent.parent

        if snap_dir is not None:
            mpath = snap_dir / "snapshot.json"
            if mpath.is_file():
                manifest = read_json(mpath, {}) or {}
            cand_decls = snap_dir / "decls.db"
            if not cand_decls.is_file() and manifest.get("decls_db"):
                cand_decls = Path(manifest["decls_db"])
            if cand_decls.is_file():
                decls_db = cand_decls.resolve()
            cand_lookup = snap_dir / "lookup.db"
            if not cand_lookup.is_file() and manifest.get("lookup_db"):
                cand_lookup = Path(manifest["lookup_db"])
            if cand_lookup.is_file():
                lookup_db = cand_lookup.resolve()
            cand_compiled = snap_dir / "compiled_types.db"
            if not cand_compiled.is_file() and manifest.get("compiled_types_db"):
                cand_compiled = Path(manifest["compiled_types_db"])
            if cand_compiled.is_file():
                compiled_db = cand_compiled.resolve()

        # 2. Fallback to direct decls_db + optional companion lookup.db & compiled_types.db
        if decls_db is None and self._explicit_decls_db is not None and self._explicit_decls_db.is_file():
            decls_db = self._explicit_decls_db.resolve()

        if lookup_db is None:
            env_lookup = os.environ.get("GIGALEAN_LOOKUP_DB", "").strip()
            if env_lookup and Path(env_lookup).is_file():
                lookup_db = Path(env_lookup).resolve()
            elif decls_db is not None:
                for cand_name in (
                    f"{decls_db.stem}_lookup.db",
                    "gigalean_lookup.db",
                    "lookup.db",
                ):
                    cand = decls_db.parent / cand_name
                    if cand.is_file():
                        lookup_db = cand.resolve()
                        break

        if compiled_db is None:
            env_compiled = os.environ.get("GIGALEAN_COMPILED_TYPES_DB", "").strip()
            if env_compiled and Path(env_compiled).is_file():
                compiled_db = Path(env_compiled).resolve()
            else:
                search_dirs: list[Path] = []
                if decls_db is not None:
                    search_dirs.append(decls_db.parent)
                if data_root is not None and data_root not in search_dirs:
                    search_dirs.append(data_root)
                cache_dir = self.repo_root / ".cache"
                if cache_dir not in search_dirs:
                    search_dirs.append(cache_dir)
                for sdir in search_dirs:
                    for cand_name in (
                        "compiled_types.db",
                        "gigalean_compiled_types.db",
                    ):
                        cand = sdir / cand_name
                        if cand.is_file():
                            compiled_db = cand.resolve()
                            break
                    if compiled_db is not None:
                        break

        files_db = self._explicit_files_db
        if files_db is None:
            cand_files = self.repo_root / ".cache" / "gigalean.db"
            if cand_files.is_file():
                files_db = cand_files.resolve()

        return decls_db, lookup_db, files_db, compiled_db, manifest

    def _version_key(
        self,
        decls_db: Path | None,
        lookup_db: Path | None,
        files_db: Path | None,
        compiled_db: Path | None,
        manifest: dict[str, Any],
    ) -> tuple[Any, ...]:
        def _stat_sig(p: Path | None) -> tuple[str, int, int, int, int, int]:
            if p is None or not p.is_file():
                return ("", 0, 0, 0, 0, 0)
            st = p.stat()
            wal = Path(f"{p}-wal")
            if wal.is_file():
                wst = wal.stat()
                wal_sz, wal_mtime = wst.st_size, wst.st_mtime_ns
            else:
                wal_sz, wal_mtime = 0, 0
            return (str(p), st.st_ino, st.st_size, st.st_mtime_ns, wal_sz, wal_mtime)

        repos_json = self.repo_root / "api" / "repos.json"
        return (
            manifest.get("snapshot_id") or "",
            _stat_sig(decls_db),
            _stat_sig(lookup_db),
            _stat_sig(files_db),
            _stat_sig(compiled_db),
            _stat_sig(repos_json),
        )

    def _build_handle(
        self,
        decls_db: Path | None,
        lookup_db: Path | None,
        files_db: Path | None,
        compiled_db: Path | None,
        manifest: dict[str, Any],
    ) -> SnapshotHandle:
        repos_doc = read_json(self.repo_root / "api" / "repos.json", {}) or {}
        repo_meta: dict[str, dict[str, Any]] = {
            r["full_name"]: r for r in (repos_doc.get("repositories") or []) if isinstance(r, dict) and r.get("full_name")
        }
        repo_commits: dict[str, str] = {
            fn: str(rm.get("head_sha") or "") for fn, rm in repo_meta.items() if rm.get("head_sha")
        }
        indexed_repo_commits: dict[str, str] = {}
        repo_toolchains: dict[str, str] = {
            fn: str(rm.get("lean_toolchain") or "") for fn, rm in repo_meta.items() if rm.get("lean_toolchain")
        }

        meta: dict[str, Any] = dict(manifest)
        decl_count = int(manifest.get("decl_count") or 0)
        repo_count = int(manifest.get("repo_count") or 0)
        has_decls_index = False
        has_is_private = False
        has_sorry_free_col = False
        has_sorry_files = False
        has_repo_sorry_stats = False
        files_has_sorry_free = False
        decls_immutable = _can_open_immutable(decls_db) if decls_db else True
        repo_id_by_name: dict[str, int] = {}

        # Inspect decls_db meta & repo_state (authoritative commit SHAs for indexed declarations!)
        if decls_db and decls_db.is_file():
            try:
                conn = open_readonly_sqlite(decls_db, immutable=decls_immutable, mmap_bytes=0, cache_kib=2048)
                try:
                    db_meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
                    meta.update({k: v for k, v in db_meta.items() if k not in meta or not meta[k]})
                    decl_count = int(db_meta.get("decl_count") or decl_count)
                    repo_count = int(db_meta.get("repo_count") or repo_count)
                    tables = {
                        r[0]
                        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    if "repo_state" in tables:
                        for r_name, r_sha in conn.execute(
                            "SELECT repo, COALESCE(head_sha, '') FROM repo_state"
                        ).fetchall():
                            rn = str(r_name)
                            rs = str(r_sha or "")
                            indexed_repo_commits[rn] = rs
                            if rs:
                                repo_commits[rn] = rs
                    if "decls_index" in tables:
                        has_decls_index = True
                        if lookup_db is None:
                            lookup_db = decls_db
                        cols = {c[1] for c in conn.execute("PRAGMA table_info(decls_index)").fetchall()}
                        has_is_private = "is_private" in cols
                        has_sorry_free_col = "sorry_free" in cols
                    if "sorry_files" in tables:
                        has_sorry_files = True
                    if "repo_sorry_stats" in tables:
                        has_repo_sorry_stats = True
                    if "decls_repos" in tables:
                        for rid, r_name in conn.execute("SELECT repo_id, repo FROM decls_repos").fetchall():
                            repo_id_by_name[str(r_name)] = int(rid)
                finally:
                    conn.close()
            except sqlite3.Error:
                pass

        # Inspect separate lookup_db if present
        if lookup_db and lookup_db.is_file() and (decls_db is None or lookup_db.resolve() != decls_db.resolve()):
            try:
                lconn = open_readonly_sqlite(lookup_db, mmap_bytes=0, cache_kib=2048)
                try:
                    tables = {
                        r[0]
                        for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    if "decls_index" in tables:
                        has_decls_index = True
                        cols = {c[1] for c in lconn.execute("PRAGMA table_info(decls_index)").fetchall()}
                        has_is_private = "is_private" in cols
                        has_sorry_free_col = "sorry_free" in cols
                    has_sorry_files = "sorry_files" in tables
                    has_repo_sorry_stats = "repo_sorry_stats" in tables
                    if "decls_repos" in tables:
                        repo_id_by_name = {
                            str(r_name): int(rid)
                            for rid, r_name in lconn.execute("SELECT repo_id, repo FROM decls_repos").fetchall()
                        }
                    if "repo_state" in tables:
                        for r_name, r_sha in lconn.execute(
                            "SELECT repo, COALESCE(head_sha, '') FROM repo_state"
                        ).fetchall():
                            rn = str(r_name)
                            rs = str(r_sha or "")
                            indexed_repo_commits[rn] = rs
                            if rs:
                                repo_commits[rn] = rs
                    if "meta" in tables:
                        lmeta = dict(lconn.execute("SELECT key, value FROM meta").fetchall())
                        if lmeta.get("snapshot_id"):
                            meta["snapshot_id"] = lmeta["snapshot_id"]
                finally:
                    lconn.close()
            except sqlite3.Error:
                pass

        # Inspect files_db schema for sorry_free column
        if files_db and files_db.is_file():
            try:
                fconn = open_readonly_sqlite(files_db, mmap_bytes=0, cache_kib=1024)
                try:
                    fcols = {c[1] for c in fconn.execute("PRAGMA table_info(files_fts)").fetchall()}
                    files_has_sorry_free = "sorry_free" in fcols
                finally:
                    fconn.close()
            except sqlite3.Error:
                pass

        compiled_decl_count = 0
        compiled_repo_count = 0
        compiled_built_at_utc: str | None = None
        compiled_repos: list[str] = []
        compiled_toolchains: list[str] = []
        if compiled_db and compiled_db.is_file():
            try:
                cconn = open_readonly_sqlite(
                    compiled_db,
                    immutable=_can_open_compiled_immutable(compiled_db),
                    mmap_bytes=0,
                    cache_kib=1024,
                )
                try:
                    cmeta = dict(cconn.execute("SELECT key, value FROM meta").fetchall())
                    compiled_decl_count = int(cmeta.get("decl_count") or 0)
                    compiled_repo_count = int(cmeta.get("repo_count") or 0)
                    compiled_built_at_utc = str(cmeta.get("built_at_utc") or "").strip() or None
                    try:
                        parsed_repos = json.loads(cmeta.get("repos_json") or "[]")
                        if isinstance(parsed_repos, list):
                            compiled_repos = [str(r) for r in parsed_repos if str(r).strip()]
                    except (ValueError, TypeError):
                        compiled_repos = []
                    try:
                        parsed_tcs = json.loads(cmeta.get("toolchains_json") or "[]")
                        if isinstance(parsed_tcs, list):
                            compiled_toolchains = [str(t) for t in parsed_tcs if str(t).strip()]
                    except (ValueError, TypeError):
                        compiled_toolchains = []
                    if compiled_decl_count == 0:
                        compiled_decl_count = int(cconn.execute("SELECT COUNT(*) FROM compiled_decls").fetchone()[0])
                    if compiled_repo_count == 0 and compiled_decl_count > 0:
                        compiled_repo_count = int(
                            cconn.execute("SELECT COUNT(DISTINCT repo) FROM compiled_decls WHERE repo != ''").fetchone()[0]
                        )
                finally:
                    cconn.close()
            except sqlite3.Error:
                pass

        snapshot_id = compute_snapshot_id(decls_db, lookup_db, meta, repo_commits)
        return SnapshotHandle(
            snapshot_id=snapshot_id,
            built_at_utc=meta.get("built_at_utc") or utcnow_iso(),
            decls_db_path=decls_db,
            lookup_db_path=lookup_db,
            files_db_path=files_db,
            compiled_types_db_path=compiled_db,
            repo_commits=repo_commits,
            indexed_repo_commits=indexed_repo_commits,
            repo_toolchains=repo_toolchains,
            repo_meta=repo_meta,
            decl_count=decl_count,
            repo_count=repo_count or len(repo_commits),
            compiled_decl_count=compiled_decl_count,
            compiled_repo_count=compiled_repo_count,
            compiled_built_at_utc=compiled_built_at_utc,
            compiled_repos=compiled_repos,
            compiled_toolchains=compiled_toolchains,
            has_decls_index=has_decls_index,
            has_is_private=has_is_private,
            has_sorry_free_col=has_sorry_free_col,
            has_sorry_files=has_sorry_files,
            has_repo_sorry_stats=has_repo_sorry_stats,
            files_has_sorry_free=files_has_sorry_free,
            decls_immutable=decls_immutable,
            repo_id_by_name=repo_id_by_name,
            register_decls_fns=self._register_decls_fns,
            pool_size=self._pool_size,
        )

    def get_active(self, *, force_reload: bool = False) -> SnapshotHandle:
        now = time.monotonic()
        active = self._active
        if not force_reload and active is not None and self._reload_interval_sec > 0.0 and (now - self._last_check_mono) < self._reload_interval_sec:
            return active

        with self._lock:
            now = time.monotonic()
            if not force_reload and self._active is not None and self._reload_interval_sec > 0.0 and (now - self._last_check_mono) < self._reload_interval_sec:
                return self._active
            self._last_check_mono = now
            decls_db, lookup_db, files_db, compiled_db, manifest = self._resolve_paths()
            key = self._version_key(decls_db, lookup_db, files_db, compiled_db, manifest)
            if not force_reload and self._active is not None and key == self._active_key:
                return self._active
            new_handle = self._build_handle(decls_db, lookup_db, files_db, compiled_db, manifest)
            old_handle = self._active
            self._active = new_handle
            self._active_key = key
            if old_handle is not None:
                old_handle.retire()
            return new_handle

    @contextlib.contextmanager
    def acquire(self) -> Iterator[SnapshotHandle]:
        handle = self.get_active()
        handle.inc_ref()
        try:
            yield handle
        finally:
            handle.dec_ref()

    def close(self) -> None:
        with self._lock:
            if self._active is not None:
                self._active.retire()
                self._active = None
                self._active_key = None
