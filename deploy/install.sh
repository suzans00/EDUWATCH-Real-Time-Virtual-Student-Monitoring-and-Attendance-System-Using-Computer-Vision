#!/usr/bin/env bash
# =====================================================================
#  EDUWatch server installer — gives EDUWatch ONE permanent address,
#  like teams.microsoft.com, e.g.  https://eduwatch.yourname.com.np
#
#  For a college server or a VPS running Ubuntu 22.04 / 24.04 or Debian 12.
#  Installs: Python, MariaDB, nginx (HTTPS + WebSockets), a free
#  Let's Encrypt certificate, and a system service that starts EDUWatch
#  automatically after every reboot.
#
#  Usage (from the unzipped eduwatch folder, as root):
#     sudo bash deploy/install.sh --domain eduwatch.yourname.com.np --email you@example.com
#  Without a domain yet (uses the server's IP and a self-made certificate):
#     sudo bash deploy/install.sh
#  Add --turn to also install a TURN server (coturn) on this machine, so more students on strict
#  networks get direct video (otherwise their video goes through the EDUWatch relay, which also works).
#  Running it again is safe: your database, uploads and face data are kept.
# =====================================================================
set -euo pipefail

DOMAIN=""; EMAIL=""; APP_DIR="/opt/eduwatch"; APP_USER="eduwatch"; PORT=5000; TURN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --email)  EMAIL="${2:-}"; shift 2 ;;
    --dir)    APP_DIR="${2:-}"; shift 2 ;;
    --turn)   TURN=1; shift ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done
TEST_MODE="${EDUWATCH_TEST:-0}"          # 1 = no systemd/ufw/certbot (used by the automated tests)

say()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33m!!  %s\033[0m\n' "$*"; }
die()  { printf '\n\033[1;31mxx  %s\033[0m\n' "$*"; exit 1; }

[[ $EUID -eq 0 ]] || die "Run as root:  sudo bash deploy/install.sh ..."
SRC="$(cd "$(dirname "$0")/.." && pwd)"
[[ -f "$SRC/run.py" && -f "$SRC/database/eduwatch.sql" ]] || die "Run this from the unzipped eduwatch folder."
command -v apt-get >/dev/null || die "This installer supports Ubuntu/Debian (apt). See README §10 for other systems."

# ------------------------------------------------------------------ 1. packages
say "Installing system packages (Python, database, nginx, certificate tool)…"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
PKGS="python3 python3-venv python3-pip nginx openssl curl libgl1 libglib2.0-0 rsync"
if ! command -v mysql >/dev/null && ! command -v mariadb >/dev/null; then PKGS="$PKGS mariadb-server"; fi
[[ -n "$DOMAIN" ]] && PKGS="$PKGS certbot python3-certbot-nginx"
[[ "$TEST_MODE" != "1" ]] && PKGS="$PKGS ufw"
[[ "$TURN" == "1" ]] && PKGS="$PKGS coturn"
apt-get install -y $PKGS

PY="${EDUWATCH_PYTHON:-python3}"          # e.g. EDUWATCH_PYTHON=python3.12 on newer systems
PYV=$($PY -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
case "$PYV" in
  3.9|3.10|3.11|3.12) ;;
  *) die "Python $PYV is not supported by MediaPipe. Use Ubuntu 22.04/24.04 or Debian 12, or install Python 3.12 and run:
     sudo EDUWATCH_PYTHON=python3.12 bash deploy/install.sh ..." ;;
esac

# ------------------------------------------------------------------ 2. app files
say "Copying EDUWatch to $APP_DIR…"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "/var/lib/$APP_USER" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR"
rsync -a --delete \
  --exclude venv --exclude .env --exclude dataset --exclude uploads --exclude reports --exclude certs --exclude tools \
  --exclude recordings --exclude logs --exclude backups \
  --exclude 'models/trainer.yml' --exclude __pycache__ --exclude .pytest_cache \
  "$SRC/" "$APP_DIR/"
mkdir -p "$APP_DIR"/{dataset,uploads,reports,models,recordings,logs,backups}

say "Installing Python packages (5–10 minutes the first time)…"
[[ -d "$APP_DIR/venv" ]] || $PY -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip >/dev/null
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"

# ------------------------------------------------------------------ 3. database
say "Setting up the database…"
if [[ "$TEST_MODE" != "1" ]]; then systemctl enable --now mariadb 2>/dev/null || systemctl enable --now mysql 2>/dev/null || true; fi
MYSQL="mysql"
command -v mysql >/dev/null || MYSQL="mariadb"
ENV_FILE="$APP_DIR/.env"
if [[ -f "$ENV_FILE" ]] && grep -q '^DB_PASSWORD=.' "$ENV_FILE"; then
  DB_PASS=$(grep '^DB_PASSWORD=' "$ENV_FILE" | cut -d= -f2-)
else
  DB_PASS=$(openssl rand -hex 16)
fi
if ! $MYSQL -e "USE eduwatch" 2>/dev/null; then
  $MYSQL < "$APP_DIR/database/eduwatch.sql"
  echo "   created database 'eduwatch'"
else
  echo "   database 'eduwatch' already exists — kept (EDUWatch upgrades it automatically)"
fi
$MYSQL -e "CREATE USER IF NOT EXISTS 'eduwatch'@'localhost' IDENTIFIED BY '$DB_PASS';
           ALTER USER 'eduwatch'@'localhost' IDENTIFIED BY '$DB_PASS';
           GRANT ALL PRIVILEGES ON eduwatch.* TO 'eduwatch'@'localhost'; FLUSH PRIVILEGES;"

# ------------------------------------------------------------------ 4. settings
PRIVATE_IP=$(hostname -I 2>/dev/null | awk '{print $1}')
# Cloud servers (Oracle, AWS, …) only see their private address; ask the internet for the public one.
PUBLIC_IP=$(curl -s --max-time 6 https://api.ipify.org 2>/dev/null || true)
[[ "$PUBLIC_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || PUBLIC_IP="$PRIVATE_IP"
HOSTNAME_PUBLIC="${DOMAIN:-$PUBLIC_IP}"
say "Writing settings ($ENV_FILE)…"
if [[ ! -f "$ENV_FILE" ]]; then
  cp "$APP_DIR/.env.example" "$ENV_FILE"
  sed -i "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 32)/" "$ENV_FILE"
fi
setkey() { if grep -q "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi; }
setkey DB_HOST 127.0.0.1
setkey DB_USER eduwatch
setkey DB_PASSWORD "$DB_PASS"
setkey DB_NAME eduwatch
setkey HOST 127.0.0.1
setkey PORT "$PORT"
setkey HTTPS_ENABLED false            # nginx handles HTTPS on 443
setkey PUBLIC_URL "https://$HOSTNAME_PUBLIC"
setkey COOKIE_SECURE true
setkey ANALYSIS_WORKERS "$(nproc)"
if [[ "$TURN" == "1" ]]; then
  TURN_SECRET_VAL=$(grep '^TURN_SECRET=' "$ENV_FILE" | cut -d= -f2-)
  [[ -z "$TURN_SECRET_VAL" ]] && TURN_SECRET_VAL=$(openssl rand -hex 32)
  setkey TURN_SECRET "$TURN_SECRET_VAL"
  setkey TURN_URL "turn:$HOSTNAME_PUBLIC:3478?transport=udp,turn:$HOSTNAME_PUBLIC:3478?transport=tcp"
fi
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 600 "$ENV_FILE"

# ------------------------------------------------------------------ 5. nginx + certificate
say "Configuring nginx (HTTPS + WebSockets)…"
SSL_DIR=/etc/eduwatch/ssl
mkdir -p "$SSL_DIR"
if [[ ! -f "$SSL_DIR/selfsigned.crt" ]]; then
  openssl req -x509 -nodes -newkey rsa:2048 -days 825 -subj "/CN=$HOSTNAME_PUBLIC" \
    -addext "subjectAltName=$( [[ -n "$DOMAIN" ]] && echo "DNS:$DOMAIN," )IP:${PUBLIC_IP:-127.0.0.1}" \
    -keyout "$SSL_DIR/selfsigned.key" -out "$SSL_DIR/selfsigned.crt" 2>/dev/null
fi
sed -e "s|__SERVER_NAME__|${DOMAIN:-_}|g" -e "s|__PORT__|$PORT|g" \
    -e "s|__CERT__|$SSL_DIR/selfsigned.crt|g" -e "s|__KEY__|$SSL_DIR/selfsigned.key|g" \
    "$APP_DIR/deploy/nginx-eduwatch.conf" > /etc/nginx/sites-available/eduwatch.conf
if [[ ! -s /proc/net/if_inet6 ]]; then            # server without IPv6: drop the [::] listeners
  sed -i '/listen \[::\]/d' /etc/nginx/sites-available/eduwatch.conf
fi
ln -sf /etc/nginx/sites-available/eduwatch.conf /etc/nginx/sites-enabled/eduwatch.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t

# ------------------------------------------------------------------ 5b. TURN server (optional)
if [[ "$TURN" == "1" ]]; then
  say "Configuring the TURN server (coturn)…"
  cat > /etc/turnserver.conf <<TURNCONF
# Written by the EDUWatch installer. Browsers get short-lived passwords from EDUWatch (use-auth-secret).
listening-port=3478
fingerprint
use-auth-secret
static-auth-secret=$TURN_SECRET_VAL
realm=$HOSTNAME_PUBLIC
external-ip=$PUBLIC_IP$( [[ -n "$PRIVATE_IP" && "$PRIVATE_IP" != "$PUBLIC_IP" ]] && echo "/$PRIVATE_IP" )
min-port=49160
max-port=49200
no-multicast-peers
no-cli
no-tlsv1
no-tlsv1_1
denied-peer-ip=10.0.0.0-10.255.255.255
denied-peer-ip=172.16.0.0-172.31.255.255
denied-peer-ip=192.168.0.0-192.168.255.255
denied-peer-ip=127.0.0.0-127.255.255.255
TURNCONF
  [[ -f /etc/default/coturn ]] && sed -i 's/^#\?TURNSERVER_ENABLED=.*/TURNSERVER_ENABLED=1/' /etc/default/coturn
fi

# ------------------------------------------------------------------ 6. service
if [[ "$TEST_MODE" == "1" ]]; then
  say "Test mode: skipping systemd, firewall and Let's Encrypt."
  exit 0
fi
say "Installing the EDUWatch service (starts automatically after reboot)…"
sed -e "s|__DIR__|$APP_DIR|g" -e "s|__USER__|$APP_USER|g" "$APP_DIR/deploy/eduwatch.service" > /etc/systemd/system/eduwatch.service
systemctl daemon-reload
systemctl enable --now eduwatch
systemctl reload nginx || systemctl restart nginx
if [[ "$TURN" == "1" ]]; then systemctl enable coturn >/dev/null 2>&1 || true; systemctl restart coturn; fi

if command -v ufw >/dev/null; then
  ufw allow OpenSSH >/dev/null || true
  ufw allow 'Nginx Full' >/dev/null || true
  if [[ "$TURN" == "1" ]]; then ufw allow 3478 >/dev/null || true; ufw allow 49160:49200/udp >/dev/null || true; fi
  ufw --force enable >/dev/null || true
fi

if [[ -n "$DOMAIN" ]]; then
  say "Requesting a free Let's Encrypt certificate for $DOMAIN…"
  if [[ -n "$EMAIL" ]]; then MAILARG=(-m "$EMAIL"); else MAILARG=(--register-unsafely-without-email); fi
  if certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos "${MAILARG[@]}" --redirect; then
    echo "   certificate installed; it renews automatically."
  else
    warn "Could not get a certificate yet. Make sure $DOMAIN points to this server's public IP (DNS A record) and ports 80/443 are open,"
    warn "then run:  sudo certbot --nginx -d $DOMAIN --redirect      (EDUWatch keeps working with its own certificate meanwhile)"
  fi
fi

sleep 3
if curl -sk -o /dev/null -w '%{http_code}' "https://127.0.0.1/health" -H "Host: ${DOMAIN:-localhost}" | grep -q 200; then
  say "EDUWatch is running!"
else
  warn "EDUWatch did not answer yet. Check:  sudo journalctl -u eduwatch -n 50"
fi
cat <<MSG

   Your permanent EDUWatch address:   https://$HOSTNAME_PUBLIC
   Share this with every student and teacher. It works from any house, phone or laptop.
$( [[ "$TURN" == "1" ]] && echo "   TURN server: port 3478 (UDP/TCP) and 49160-49200/UDP — open these in your cloud provider's firewall too." )

   Useful commands:
     sudo systemctl status eduwatch        # is it running?
     sudo journalctl -u eduwatch -f        # live log
     sudo bash $APP_DIR/deploy/update.sh   # after unzipping a newer EDUWatch version (keeps data)
     sudo bash $APP_DIR/deploy/backup.sh   # backup database + uploads + face data

MSG
