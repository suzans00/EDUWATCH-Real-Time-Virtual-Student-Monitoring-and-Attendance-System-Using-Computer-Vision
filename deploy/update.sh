#!/usr/bin/env bash
# Update an installed EDUWatch to the version in the folder this script is in.
# Keeps the database, .env, uploads, reports and face data.
#   sudo bash deploy/update.sh          (run from the NEW unzipped eduwatch folder)
set -euo pipefail
APP_DIR="${APP_DIR:-/opt/eduwatch}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }
[[ -f "$APP_DIR/.env" ]] || { echo "EDUWatch is not installed in $APP_DIR — run deploy/install.sh first."; exit 1; }
if [[ "$SRC" != "$APP_DIR" ]]; then
  rsync -a --delete --exclude venv --exclude .env --exclude dataset --exclude uploads --exclude reports --exclude certs \
    --exclude tools --exclude recordings --exclude logs --exclude backups --exclude 'models/trainer.yml' --exclude __pycache__ "$SRC/" "$APP_DIR/"
fi
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"
chown -R eduwatch:eduwatch "$APP_DIR"
systemctl restart eduwatch
echo "EDUWatch updated and restarted (the database is upgraded automatically)."
