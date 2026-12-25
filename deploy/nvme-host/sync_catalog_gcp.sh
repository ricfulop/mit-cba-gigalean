#!/usr/bin/env bash
# Non-disruptive catalog & code sync for GCP gigalean-api-host.
#
# Runs on a systemd timer (every 30 min):
#   1. Fetches origin/main in /opt/gigalean (exits immediately if unchanged).
#   2. Checks /mnt/gigalean-data/.decl_autosync.lock with non-blocking flock:
#      if a declaration indexing wave is currently running, defers cleanly so an
#      in-flight wave is NEVER interrupted!
#   3. When idle and new commits exist: fast-forwards /opt/gigalean, rebuilds
#      the gigalean-api Docker image in the background while live traffic keeps
#      serving, then swaps only the gigalean-api container (~2s) so new repos
#      begin indexing automatically.
set -euo pipefail

REPO_DIR="${GIGALEAN_REPO_DIR:-/opt/gigalean}"
DATA_DIR="${GIGALEAN_DATA_DIR:-/mnt/gigalean-data}"
LOCK_FILE="${DATA_DIR}/.decl_autosync.lock"

cd "$REPO_DIR"
git fetch -q origin main
LOCAL_SHA=$(git rev-parse HEAD)
REMOTE_SHA=$(git rev-parse origin/main)
if [ "$LOCAL_SHA" = "$REMOTE_SHA" ]; then
  exit 0
fi

# Never interrupt an active declaration indexing wave!
if [ -f "$LOCK_FILE" ]; then
  if ! flock -n "$LOCK_FILE" true 2>/dev/null; then
    echo "[catalog-sync] Active decl_autosync wave holds $LOCK_FILE; deferring update ($LOCAL_SHA -> $REMOTE_SHA) to next tick."
    exit 0
  fi
fi

echo "[catalog-sync] Updating $REPO_DIR ($LOCAL_SHA -> $REMOTE_SHA)..."
git pull --ff-only origin main

cd "$REPO_DIR/deploy/nvme-host"
docker compose build gigalean-api
docker compose up -d --no-deps gigalean-api
echo "[catalog-sync] Swapped gigalean-api to $(git -C "$REPO_DIR" rev-parse --short HEAD) cleanly."
