#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 EC2 instance for Simple Dash. Run as a sudo user:
#   curl -fsSL <raw url of this file> -o bootstrap.sh   (or copy it)   then:
#   sudo REPO_URL=git@github.com:you/repo.git BRANCH=master DOMAIN=dash.example.com bash bootstrap.sh
# Safe to run again: it skips what already exists. Next step after it: edit /opt/simpledash/app/.env,
# then run  sudo -u simpledash /opt/simpledash/app/deploy/aws/upgrade.sh
set -euo pipefail

REPO_URL="${REPO_URL:?set REPO_URL (the git repository)}"
BRANCH="${BRANCH:-master}"
DOMAIN="${DOMAIN:?set DOMAIN (e.g. dash.careers360.com)}"
APP_USER=simpledash
BASE=/opt/simpledash
APP="$BASE/app"
DATA=/var/lib/simpledash
DB_NAME=simpledash
DB_USER=simpledash

echo "==> Packages"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3 python3-venv python3-dev build-essential pkg-config default-libmysqlclient-dev \
  mysql-server redis-server nginx git curl
systemctl enable --now mysql redis-server nginx

echo "==> MySQL time zones (for date filters in the admin) and the app database"
mysql_tzinfo_to_sql /usr/share/zoneinfo 2>/dev/null | mysql -u root mysql || true
if ! mysql -u root -e "USE \`$DB_NAME\`" 2>/dev/null; then
  DB_PASS=$(python3 -c "import secrets;print(secrets.token_urlsafe(24))")
  mysql -u root <<SQL
CREATE DATABASE \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASS';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL
  echo "$DB_PASS" > /root/.simpledash-db-password && chmod 600 /root/.simpledash-db-password
fi
DB_PASS=$(cat /root/.simpledash-db-password)

echo "==> User and folders"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$BASE" --shell /bin/bash "$APP_USER"
install -d -o "$APP_USER" -g "$APP_USER" -m 750 "$BASE" "$DATA" "$DATA/tmp" "$DATA/static" "$DATA/backups"

echo "==> Deploy key (read-only access to a private GitHub repo)"
if [ ! -f "$BASE/.ssh/id_ed25519" ]; then
  sudo -u "$APP_USER" mkdir -p "$BASE/.ssh" && chmod 700 "$BASE/.ssh"
  sudo -u "$APP_USER" ssh-keygen -t ed25519 -N "" -C "simpledash@$(hostname)" -f "$BASE/.ssh/id_ed25519" >/dev/null
fi
sudo -u "$APP_USER" sh -c "ssh-keyscan -t ed25519 github.com >> $BASE/.ssh/known_hosts 2>/dev/null; sort -u -o $BASE/.ssh/known_hosts $BASE/.ssh/known_hosts"

echo "==> Code"
if [ ! -d "$APP/.git" ]; then
  if ! sudo -u "$APP_USER" git clone --branch "$BRANCH" "$REPO_URL" "$APP"; then
    echo
    echo "Clone failed. If the repository is private, add this public key in GitHub:"
    echo "  repo > Settings > Deploy keys > Add deploy key (read-only)"
    echo
    cat "$BASE/.ssh/id_ed25519.pub"
    echo
    echo "Then run this script again."
    exit 1
  fi
fi
# the app lives in the repo's simple-dash/ folder when the repo holds more than the app
if [ -f "$APP/simple-dash/manage.py" ]; then SRC="$APP/simple-dash"; else SRC="$APP"; fi
echo "$SRC" > "$BASE/.src"

echo "==> Python environment"
[ -d "$BASE/venv" ] || sudo -u "$APP_USER" python3 -m venv "$BASE/venv"
sudo -u "$APP_USER" "$BASE/venv/bin/pip" install --upgrade pip wheel >/dev/null
sudo -u "$APP_USER" "$BASE/venv/bin/pip" install -r "$SRC/requirements.txt"

echo "==> .env (production)"
if [ ! -f "$SRC/.env" ]; then
  SECRET=$(python3 -c "import secrets;print(secrets.token_urlsafe(50))")
  DSKEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
  sudo -u "$APP_USER" cp "$SRC/.env.example" "$SRC/.env"
  sudo -u "$APP_USER" python3 - "$SRC/.env" <<PY
import re, sys
path = sys.argv[1]
values = {"ENVIRONMENT": "production", "SECRET_KEY": "$SECRET", "DEBUG": "0", "ALLOWED_HOSTS": "$DOMAIN",
          "APP_DB_HOST": "127.0.0.1", "APP_DB_PORT": "3306", "APP_DB_NAME": "$DB_NAME", "APP_DB_USER": "$DB_USER",
          "APP_DB_PASSWORD": "$DB_PASS", "REDIS_URL": "redis://127.0.0.1:6379/0", "DATA_SOURCE_KEY": "$DSKEY",
          "SITE_URL": "https://$DOMAIN", "BEHIND_TLS_PROXY": "1", "DOWNLOAD_TMP_DIR": "$DATA/tmp",
          "STATIC_ROOT": "$DATA/static"}
text = open(path).read()
for k, v in values.items():
    if re.search(rf"^{k}=", text, flags=re.M):
        text = re.sub(rf"^{k}=.*$", f"{k}={v}", text, flags=re.M)
    else:
        text += f"\n{k}={v}\n"
open(path, "w").write(text)
PY
  chmod 600 "$SRC/.env"
fi

echo "==> Backup login for mysqldump"
install -d -m 750 -o root -g "$APP_USER" /etc/simpledash
cat > /etc/simpledash/backup.cnf <<CNF
[client]
user=$DB_USER
password=$DB_PASS
host=127.0.0.1
CNF
chown root:"$APP_USER" /etc/simpledash/backup.cnf && chmod 640 /etc/simpledash/backup.cnf

echo "==> systemd services and nginx"
for unit in simpledash.service simpledash-scheduler.service simpledash-backup.service simpledash-backup.timer; do
  sed "s#__SRC__#$SRC#g" "$SRC/deploy/aws/$unit" > "/etc/systemd/system/$unit"
done
cp "$SRC/deploy/aws/nginx-simpledash.conf" /etc/nginx/sites-available/simpledash
ln -sf /etc/nginx/sites-available/simpledash /etc/nginx/sites-enabled/simpledash
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
# the app user may restart only its own services (used by upgrade.sh)
cat > /etc/sudoers.d/simpledash <<SUDO
$APP_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart simpledash simpledash-scheduler, /usr/bin/systemctl restart simpledash, /usr/bin/systemctl restart simpledash-scheduler
SUDO
chmod 440 /etc/sudoers.d/simpledash && visudo -cf /etc/sudoers.d/simpledash
systemctl daemon-reload
systemctl enable simpledash simpledash-scheduler simpledash-backup.timer

cat <<NEXT

Done. Next steps (see deploy/aws/README.md):
  1. sudo -u $APP_USER nano $SRC/.env
       - GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / SSO_ALLOWED_DOMAINS
       - MYSQL_HOST / MYSQL_USER / MYSQL_PASSWORD  (the MySQL you query; a SELECT-only user)
       - EMAIL_* for alerts (optional)
  2. sudo -u $APP_USER $SRC/deploy/aws/upgrade.sh          # migrate, collectstatic, start, check
  3. sudo -u $APP_USER $BASE/venv/bin/python $SRC/manage.py sso_set_owner you@company.com
NEXT
