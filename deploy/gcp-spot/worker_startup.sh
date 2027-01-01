#!/usr/bin/env bash
# Ephemeral GCP Spot VM startup script for GigaLean T0 Corpus Verification.
#
# Designed for Local-NVMe Spot machines (c3d-standard-60-lssd, c3-standard-44-lssd,
# n2d-standard-64 + local-ssd) in the same VPC/region as gigalean-api-host (us-east4).
#
# Lifecycle:
#   1. Formats & mounts all GCP Local NVMe SSDs as ext4 (RAID-0 if >=2) at /scratch.
#   2. Installs bubblewrap, elan, and SHA-256-verified turbo-lean binary.
#   3. Reads the worker API bearer key from GCP Secret Manager (never logged).
#   4. Runs scripts/run_t0_corpus_worker.py in --drain mode for its assigned
#      pool-affine shard (GIGALEAN_SHARD_INDEX / GIGALEAN_SHARD_COUNT) with
#      graceful SIGTERM handling for GCP's 30-second Spot preemption notice.
#   5. Auto-deletes the Spot VM on completion so idle instances never burn budget.
set -euo pipefail

LOG_FILE="/var/log/gigalean-t0-spot-worker.log"
exec > >(tee -a "$LOG_FILE") 2>&1

meta_attr() {
  local key="$1"
  local default_val="${2:-}"
  local val
  val="$(curl -sf -H "Metadata-Flavor: Google" \
    "http://metadata.google.internal/computeMetadata/v1/instance/attributes/${key}" || true)"
  if [ -n "$val" ]; then
    printf '%s' "$val"
  else
    printf '%s' "$default_val"
  fi
}

INSTANCE_NAME="$(curl -sf -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/instance/name || hostname)"
ZONE_FULL="$(curl -sf -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/instance/zone || true)"
ZONE="${ZONE_FULL##*/}"
PROJECT_ID="$(curl -sf -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/project/project-id || true)"

API_URL="$(meta_attr GIGALEAN_API_URL "https://api.gigalean.org")"
API_KEY_SECRET="$(meta_attr GIGALEAN_API_KEY_SECRET "gigalean-t0-worker-key")"
SHARD_INDEX="$(meta_attr GIGALEAN_SHARD_INDEX "0")"
SHARD_COUNT="$(meta_attr GIGALEAN_SHARD_COUNT "1")"
CONCURRENCY="$(meta_attr GIGALEAN_CONCURRENCY "10")"
MAX_PROJECTS="$(meta_attr GIGALEAN_MAX_PROJECTS "250")"
MAX_RUNTIME_MIN="$(meta_attr GIGALEAN_MAX_RUNTIME_MIN "900")"
MAX_MEMORY_MB="$(meta_attr GIGALEAN_MAX_MEMORY_MB "8192")"
TIMEOUT_S="$(meta_attr GIGALEAN_TIMEOUT_S "420")"
GIT_REPO="$(meta_attr GIGALEAN_GIT_REPO "https://github.com/ricfulop/mit-cba-gigalean.git")"
GIT_REF="$(meta_attr GIGALEAN_GIT_REF "main")"
TURBO_LEAN_GCS="$(meta_attr GIGALEAN_TURBO_LEAN_GCS "")"
TURBO_LEAN_URL="$(meta_attr GIGALEAN_TURBO_LEAN_URL "")"
TURBO_LEAN_SHA256="$(meta_attr GIGALEAN_TURBO_LEAN_SHA256 "")"
POOL_GCS_URI="$(meta_attr GIGALEAN_POOL_GCS_URI "")"
MAX_PRIORITY_LANE="$(meta_attr GIGALEAN_MAX_PRIORITY_LANE "")"
MIN_PROJECT_FILES="$(meta_attr GIGALEAN_MIN_PROJECT_FILES "")"
MAX_PROJECT_FILES="$(meta_attr GIGALEAN_MAX_PROJECT_FILES "")"
BUILD_CHUNK_SIZE="$(meta_attr GIGALEAN_BUILD_CHUNK_SIZE "")"
AUTO_DELETE="$(meta_attr GIGALEAN_AUTO_DELETE "1")"
TOOLCHAIN_FILTER="$(meta_attr GIGALEAN_TOOLCHAIN "")"
PRUNE_POOLS_GB="$(meta_attr GIGALEAN_PRUNE_POOLS_GB "240")"

echo "[spot-worker] Booting ${INSTANCE_NAME} (${ZONE}) shard=${SHARD_INDEX}/${SHARD_COUNT} concurrency=${CONCURRENCY} timeout_s=${TIMEOUT_S} pool_gcs=${POOL_GCS_URI:-none} max_lane=${MAX_PRIORITY_LANE:-all} files=${MIN_PROJECT_FILES:-0}..${MAX_PROJECT_FILES:-all}"

retry_cmd() {
  local attempts="$1"
  local delay="$2"
  shift 2
  local i=1
  while true; do
    if "$@"; then
      return 0
    fi
    local rc=$?
    if [ "$i" -ge "$attempts" ]; then
      return "$rc"
    fi
    echo "[spot-worker] Command failed (attempt ${i}/${attempts}, rc=${rc}); retrying in ${delay}s: $*" >&2
    sleep "$delay"
    delay=$((delay * 2))
    i=$((i + 1))
  done
}

WORKER_PID=""
forward_preemption() {
  echo "[spot-worker] Caught SIGTERM (Spot preemption / shutdown) — forwarding to worker PID ${WORKER_PID}..."
  if [ -n "$WORKER_PID" ] && kill -0 "$WORKER_PID" 2>/dev/null; then
    kill -TERM "$WORKER_PID" || true
    wait "$WORKER_PID" || true
  fi
}
trap forward_preemption TERM INT

cleanup_and_self_delete() {
  local rc=$?
  echo "[spot-worker] Exiting with code ${rc} (auto_delete=${AUTO_DELETE})."
  if [ "$AUTO_DELETE" = "1" ] && [ -n "$ZONE" ] && [ -n "$INSTANCE_NAME" ]; then
    echo "[spot-worker] Requesting self-deletion of ${INSTANCE_NAME} in ${ZONE}..."
    gcloud compute instances delete "$INSTANCE_NAME" ${PROJECT_ID:+--project="$PROJECT_ID"} --zone="$ZONE" --quiet || true
  fi
}
trap cleanup_and_self_delete EXIT

# 1. Mount GCP Local NVMe SSD(s) at /scratch
SCRATCH_DIR="/scratch"
mkdir -p "$SCRATCH_DIR"
mapfile -t NVME_DEVS < <(ls -1 /dev/disk/by-id/google-local-nvme-ssd-* 2>/dev/null | grep -v -- '-part' || true)
if [ "${#NVME_DEVS[@]}" -ge 2 ]; then
  echo "[spot-worker] Creating RAID-0 across ${#NVME_DEVS[@]} Local NVMe SSDs..."
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq mdadm >/dev/null
  if [ ! -b /dev/md0 ]; then
    mdadm --create --verbose /dev/md0 --level=0 --raid-devices="${#NVME_DEVS[@]}" "${NVME_DEVS[@]}" --force
  fi
  mkfs.ext4 -F -E lazy_itable_init=0,lazy_journal_init=0,discard /dev/md0 >/dev/null
  mount -o defaults,noatime,discard /dev/md0 "$SCRATCH_DIR"
elif [ "${#NVME_DEVS[@]}" -eq 1 ]; then
  echo "[spot-worker] Formatting single Local NVMe SSD ${NVME_DEVS[0]}..."
  mkfs.ext4 -F -E lazy_itable_init=0,lazy_journal_init=0,discard "${NVME_DEVS[0]}" >/dev/null
  mount -o defaults,noatime,discard "${NVME_DEVS[0]}" "$SCRATCH_DIR"
else
  echo "[spot-worker] No Local NVMe SSD detected; falling back to /var/tmp/gigalean-scratch"
  SCRATCH_DIR="/var/tmp/gigalean-scratch"
  mkdir -p "$SCRATCH_DIR"
fi

mkdir -p "$SCRATCH_DIR"/{bin,elan,turbo-lean-cache,t0-pools,t0-state,pkg-cache,tmp}
chmod 1777 "$SCRATCH_DIR/tmp"

export ELAN_HOME="$SCRATCH_DIR/elan"
export TURBO_LEAN_HOME="$SCRATCH_DIR/turbo-lean-cache"
export GIGALEAN_T0_PKG_CACHE_DIR="$SCRATCH_DIR/pkg-cache"
export GIGALEAN_ALLOW_OFFICIAL_NIGHTLIES="${GIGALEAN_ALLOW_OFFICIAL_NIGHTLIES:-1}"
export TMPDIR="$SCRATCH_DIR/tmp"
export PATH="$SCRATCH_DIR/bin:$ELAN_HOME/bin:/snap/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"
export PYTHONUNBUFFERED=1

# 2. Install base OS dependencies (bubblewrap is mandatory for --require-sandbox;
#    upgrade git >= 2.46 via ppa:git-core/ppa for turbo-lean trusted-git checks).
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq bubblewrap git curl zstd ca-certificates python3 python3-venv software-properties-common gcc libc6-dev >/dev/null
if add-apt-repository -y ppa:git-core/ppa >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq git >/dev/null || true
fi
git --version

# 3. Install elan (no default toolchain; worker auto-installs official pinned toolchains on demand)
if [ ! -x "$ELAN_HOME/bin/elan" ]; then
  echo "[spot-worker] Installing elan into ${ELAN_HOME}..."
  retry_cmd 4 5 bash -c 'curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh -s -- -y --no-modify-path --default-toolchain none'
fi

# 4. Install turbo-lean binary with mandatory SHA-256 verification when configured
if [ ! -x "$SCRATCH_DIR/bin/turbo-lean" ]; then
  if [ -n "$TURBO_LEAN_GCS" ]; then
    echo "[spot-worker] Fetching turbo-lean from ${TURBO_LEAN_GCS}..."
    retry_cmd 4 5 gcloud storage cp "$TURBO_LEAN_GCS" "$SCRATCH_DIR/bin/turbo-lean"
  elif [ -n "$TURBO_LEAN_URL" ]; then
    echo "[spot-worker] Fetching turbo-lean from ${TURBO_LEAN_URL}..."
    retry_cmd 4 5 curl -fsSL "$TURBO_LEAN_URL" -o "$SCRATCH_DIR/bin/turbo-lean"
  else
    echo "[spot-worker] ERROR: Neither GIGALEAN_TURBO_LEAN_GCS nor GIGALEAN_TURBO_LEAN_URL was set." >&2
    exit 1
  fi
  if [ -n "$TURBO_LEAN_SHA256" ]; then
    echo "${TURBO_LEAN_SHA256}  ${SCRATCH_DIR}/bin/turbo-lean" | sha256sum -c -
  fi
  chmod 0755 "$SCRATCH_DIR/bin/turbo-lean"
fi
"$SCRATCH_DIR/bin/turbo-lean" --version
bwrap --version

# 5. Fetch API bearer key from GCP Secret Manager (kept in env only, never echoed)
GIGALEAN_API_KEY=""
if [ -n "$API_KEY_SECRET" ] && [ -n "$PROJECT_ID" ]; then
  for _sec_try in 1 2 3 4; do
    GIGALEAN_API_KEY="$(gcloud secrets versions access latest --secret="$API_KEY_SECRET" --project="$PROJECT_ID" 2>/dev/null || true)"
    [ -n "$GIGALEAN_API_KEY" ] && break
    sleep $((_sec_try * 3))
  done
fi
if [ -z "$GIGALEAN_API_KEY" ]; then
  echo "[spot-worker] ERROR: Failed to read worker API key from Secret Manager secret '${API_KEY_SECRET}'." >&2
  exit 1
fi
export GIGALEAN_API_KEY

# 6. Shallow-clone GigaLean worker code
CODE_DIR="$SCRATCH_DIR/gigalean"
clone_worker_repo() {
  rm -rf "$CODE_DIR"
  git clone --depth=1 --branch "$GIT_REF" "$GIT_REPO" "$CODE_DIR"
}
retry_cmd 4 5 clone_worker_repo

# 7. Run distributed pool-affine T0 corpus worker in drain mode
cd "$CODE_DIR"
EXTRA_ARGS=()
if [ -n "$TOOLCHAIN_FILTER" ]; then
  EXTRA_ARGS+=(--toolchain "$TOOLCHAIN_FILTER")
fi
if [ -n "$POOL_GCS_URI" ]; then
  export GIGALEAN_T0_POOL_GCS_URI="$POOL_GCS_URI"
  EXTRA_ARGS+=(--pool-gcs-uri "$POOL_GCS_URI")
fi
if [ -n "$MAX_PRIORITY_LANE" ]; then
  EXTRA_ARGS+=(--max-priority-lane "$MAX_PRIORITY_LANE")
fi
if [ -n "$MIN_PROJECT_FILES" ]; then
  EXTRA_ARGS+=(--min-project-files "$MIN_PROJECT_FILES")
fi
if [ -n "$MAX_PROJECT_FILES" ]; then
  EXTRA_ARGS+=(--max-project-files "$MAX_PROJECT_FILES")
fi
if [ -n "$BUILD_CHUNK_SIZE" ]; then
  EXTRA_ARGS+=(--build-chunk-size "$BUILD_CHUNK_SIZE")
fi

echo "[spot-worker] Starting run_t0_corpus_worker.py (shard ${SHARD_INDEX}/${SHARD_COUNT}, drain=true)..."
python3 -u scripts/run_t0_corpus_worker.py \
  --run-queue \
  --drain \
  --api-url "$API_URL" \
  --max-projects "$MAX_PROJECTS" \
  --shard-index "$SHARD_INDEX" \
  --shard-count "$SHARD_COUNT" \
  --concurrency "$CONCURRENCY" \
  --max-runtime-min "$MAX_RUNTIME_MIN" \
  --max-memory-mb "$MAX_MEMORY_MB" \
  --timeout-s "$TIMEOUT_S" \
  --auto-install-toolchains \
  --auto-warm-pools \
  --require-sandbox \
  --pools-dir "$SCRATCH_DIR/t0-pools" \
  --state-dir "$SCRATCH_DIR/t0-state" \
  --t0-db "$SCRATCH_DIR/t0_local.db" \
  --nice 5 \
  "${EXTRA_ARGS[@]}" &
WORKER_PID=$!
wait "$WORKER_PID"
WORKER_RC=$?
WORKER_PID=""

if [ "${PRUNE_POOLS_GB}" != "0" ]; then
  python3 scripts/run_t0_corpus_worker.py \
    --prune-pools-gb "$PRUNE_POOLS_GB" \
    --pools-dir "$SCRATCH_DIR/t0-pools" \
    --t0-db "$SCRATCH_DIR/t0_local.db" || true
fi

echo "[spot-worker] Completed shard ${SHARD_INDEX}/${SHARD_COUNT} with rc=${WORKER_RC}."
exit "$WORKER_RC"
