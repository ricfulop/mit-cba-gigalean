#!/usr/bin/env bash
# Zero-downtime setup & data migration helper for moving gigalean-api from Fly.io (500 GB cap)
# to a dedicated 64+ GB RAM / 2+ TB NVMe Linux host.
#
# Usage (on the new Linux NVMe host):
#   sudo bash deploy/nvme-host/setup_nvme_host.sh /mnt/gigalean-data
set -euo pipefail

DATA_DIR="${1:-/mnt/gigalean-data}"
mkdir -p "$DATA_DIR/snapshots" "$DATA_DIR/staging" "$DATA_DIR/submissions/pending" "$DATA_DIR/shards" "$DATA_DIR/tmp" "$DATA_DIR/profile-backups"

# Tune kernel VM for read-heavy SQLite page-cache residency
cat > /etc/sysctl.d/99-gigalean.conf <<'SYSCTL'
vm.swappiness = 1
vm.vfs_cache_pressure = 20
net.core.somaxconn = 4096
SYSCTL
sysctl --system >/dev/null || true

echo "Prepared $DATA_DIR on $(hostname)."
echo "Next steps:"
echo "  1. Copy /data/snapshots/current/{decls.db,lookup.db,snapshot.json} + /data/{gigalean_profiles.db,vbm_store.db,submissions,shards} into $DATA_DIR"
echo "  2. Create symlink: ln -sfn $DATA_DIR/snapshots/current/decls.db $DATA_DIR/gigalean_decls.db"
echo "  3. Start service:  cd deploy/nvme-host && docker compose up -d --build"
echo "  4. Verify local:   curl -sf http://127.0.0.1:8420/api/v1/health && curl -sf 'http://127.0.0.1:8420/api/v1/typesearch?q=\"Nat.add_comm\"&limit=3'"
echo "  5. Point Cloudflare DNS A record for api.gigalean.org -> this host's public IP (zero downtime)."
