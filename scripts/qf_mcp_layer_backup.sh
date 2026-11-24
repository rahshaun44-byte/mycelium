#!/usr/bin/env bash
# Back up the gitignored mcp_layer/ (private code with no git history) and PROVE the copy restores.
#
#   1. tar mcp_layer/ (no __pycache__) to a dated archive
#   2. keep it locally in ~/qf-private/mcp_layer-snapshots/ and copy it to g6pro over SSH
#   3. verify the sha256 on g6pro matches
#   4. restore-test: extract the local archive into a temp dir and diff it against the live tree
#   5. prune: keep the newest $KEEP archives in both places
#
# Exit non-zero on any failure, so a systemd timer marks the run failed.
# Restore by hand:  tar -xzf mcp_layer-<ts>.tar.gz -C ~/mycelium   (after moving the damaged tree aside)
set -euo pipefail

REPO="${QF_REPO:-$HOME/mycelium}"
LOCAL_DIR="$HOME/qf-private/mcp_layer-snapshots"
REMOTE_HOST="${QF_BACKUP_HOST:-g6pro}"
REMOTE_DIR="qf-backups/mycelium-mcp_layer"
KEEP="${QF_BACKUP_KEEP:-8}"

ts="$(date -u +%Y%m%dT%H%M%SZ)"
name="mcp_layer-$ts.tar.gz"
mkdir -p "$LOCAL_DIR" && chmod 700 "$HOME/qf-private" "$LOCAL_DIR"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT

tar --exclude='__pycache__' -czf "$work/$name" -C "$REPO" mcp_layer
sum="$(sha256sum "$work/$name" | cut -d' ' -f1)"

ssh -o BatchMode=yes -o ConnectTimeout=15 "$REMOTE_HOST" "mkdir -p ~/$REMOTE_DIR && chmod 700 ~/qf-backups ~/$REMOTE_DIR"
scp -q -o BatchMode=yes "$work/$name" "$REMOTE_HOST:$REMOTE_DIR/"
remote_sum="$(ssh -o BatchMode=yes "$REMOTE_HOST" "chmod 600 ~/$REMOTE_DIR/$name && sha256sum ~/$REMOTE_DIR/$name" | cut -d' ' -f1)"
[ "$sum" = "$remote_sum" ] || { echo "FAIL: remote checksum $remote_sum != $sum" >&2; exit 1; }

mkdir -p "$work/restore"
tar -xzf "$work/$name" -C "$work/restore"
if ! diff -rq --exclude=__pycache__ "$work/restore/mcp_layer" "$REPO/mcp_layer" >/dev/null; then
  echo "FAIL: restore-test differs from the live tree (it changed during the run? rerun)" >&2; exit 1
fi

install -m 600 "$work/$name" "$LOCAL_DIR/$name"
echo "$sum  $name" >> "$LOCAL_DIR/SHA256SUMS"

# prune, newest $KEEP kept
ls -1t "$LOCAL_DIR"/mcp_layer-*.tar.gz | tail -n +$((KEEP + 1)) | xargs -r rm -f
ssh -o BatchMode=yes "$REMOTE_HOST" "ls -1t ~/$REMOTE_DIR/mcp_layer-*.tar.gz | tail -n +$((KEEP + 1)) | xargs -r rm -f"

echo "OK $name sha256=$sum files=$(find "$work/restore/mcp_layer" -type f | wc -l) local+$REMOTE_HOST verified, restore-test identical"
