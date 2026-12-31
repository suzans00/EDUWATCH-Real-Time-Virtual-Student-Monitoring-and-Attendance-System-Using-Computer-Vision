#!/usr/bin/env bash
# Backup EDUWatch: database + uploaded files + face data + settings → /var/backups/eduwatch/
set -euo pipefail
APP_DIR="${APP_DIR:-/opt/eduwatch}"
OUT=/var/backups/eduwatch
STAMP=$(date +%Y%m%d-%H%M%S)
[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }
mkdir -p "$OUT"
MYSQLDUMP=mysqldump; command -v mysqldump >/dev/null || MYSQLDUMP=mariadb-dump
$MYSQLDUMP --single-transaction --routines eduwatch | gzip > "$OUT/eduwatch-db-$STAMP.sql.gz"
tar -czf "$OUT/eduwatch-files-$STAMP.tar.gz" -C "$APP_DIR" .env dataset uploads reports recordings models/trainer.yml 2>/dev/null || true
find "$OUT" -type f -mtime +30 -delete
echo "Backup written to $OUT (kept 30 days):"
ls -lh "$OUT" | tail -2
