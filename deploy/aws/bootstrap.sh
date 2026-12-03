#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 EC2 instance for Simple Dash. Run as a sudo user:
#   curl -fsSL <raw url of this file> -o bootstrap.sh   (or copy it)   then:
#   sudo REPO_URL=git@github.com:you/repo.git BRANCH=master DOMAIN=dash.example.com bash bootstrap.sh
# Safe to run again: it skips what already exists. Next step after it: edit the .env it prints,
# then run  sudo /opt/simpledash/app/deploy/aws/upgrade.sh
#
# Who owns what: the code, the Python environment and .env belong to root, so the running app (user
# simpledash) can read them but never change them. The app writes only to /var/lib/simpledash.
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

echo "==> Redis password (the cache holds pickled data: only the app may write to it)"
if [ ! -f /root/.simpledash-redis-password ]; then
  python3 -c "import secrets;print(secrets.token_urlsafe(32))" > /root/.simpledash-redis-password
  chmod 600 /root/.simpledash-redis-password
fi
REDIS_PASS=$(cat /root/.simpledash-redis-password)
sed -i '/^requirepass /d' /etc/redis/redis.conf
echo "requirepass $REDIS_PASS" >> /etc/redis/redis.conf
systemctl restart redis-server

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
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$APP_USER"
usermod --home "$DATA" --shell /usr/sbin/nologin "$APP_USER"
# An install made by an older bootstrap belonged to the app user, so none of it can be trusted (code,
# venv, git hooks/config, deploy key, symlinks). Move it aside and start clean: fresh clone, venv and
# deploy key. Only the .env settings are carried over, read from a plain file (never via a symlink).
if [ -e "$BASE" ] && [ -n "$(find "$BASE" ! -user root -print -quit)" ]; then
  systemctl stop simpledash simpledash-scheduler 2>/dev/null || true
  OLD="$BASE.untrusted-$(date +%Y%m%d%H%M%S)-$$"
  [ ! -e "$OLD" ] || { echo "$OLD already exists"; exit 1; }
  mv -T "$BASE" "$OLD" && chown root:root "$OLD" && chmod 700 "$OLD"
  for f in "$OLD/app/simple-dash/.env" "$OLD/app/.env"; do
    if [ -f "$f" ] && [ "$(realpath -e "$f")" = "$f" ]; then
      install -m 600 /dev/null /root/simpledash.env.migrated && cat -- "$f" > /root/simpledash.env.migrated
      break
    fi
  done
  echo "    The older install was moved to $OLD (check it, then delete it)."
  echo "    A NEW deploy key is made below: replace the old one in GitHub (repo > Settings > Deploy keys)."
  echo "    Review the carried-over .env afterwards: sudo nano <app>/.env"
fi
install -d -o root -g root -m 755 "$BASE"
install -d -o "$APP_USER" -g "$APP_USER" -m 750 "$DATA" "$DATA/tmp" "$DATA/static"
install -d -o "$APP_USER" -g "$APP_USER" -m 700 "$DATA/backups"
install -d -m 750 -o root -g "$APP_USER" /etc/simpledash

echo "==> Deploy key (read-only access to a private GitHub repo; root only)"
KEY=/etc/simpledash/deploy_key
if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -N "" -C "simpledash@$(hostname)" -f "$KEY" >/dev/null
fi
chown root:root "$KEY" "$KEY.pub" && chmod 600 "$KEY"
# GitHub's SSH host keys from its API over verified HTTPS (not ssh-keyscan, which trusts whatever answers).
curl -fsSL https://api.github.com/meta | python3 -c \
  "import json,sys;print('\n'.join('github.com '+k for k in json.load(sys.stdin)['ssh_keys']))" > /etc/simpledash/known_hosts
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o UserKnownHostsFile=/etc/simpledash/known_hosts -o StrictHostKeyChecking=yes"

echo "==> Code"
if [ ! -d "$APP/.git" ]; then
  if ! git clone --branch "$BRANCH" "$REPO_URL" "$APP"; then
    echo
    echo "Clone failed. If the repository is private, add this public key in GitHub:"
    echo "  repo > Settings > Deploy keys > Add deploy key (read-only)"
    echo
    cat "$KEY.pub"
    echo
    echo "Then run this script again."
    exit 1
  fi
fi
git -C "$APP" config core.sshCommand "$GIT_SSH_COMMAND"
# Everything under /opt/simpledash belongs to root: the app can read it but never change it.
chown -R root:root "$BASE" && chmod -R go-w "$BASE"
# the app lives in the repo's simple-dash/ folder when the repo holds more than the app
if [ -f "$APP/simple-dash/manage.py" ]; then SRC="$APP/simple-dash"; else SRC="$APP"; fi
echo "$SRC" > "$BASE/.src"

echo "==> Python environment"
[ -d "$BASE/venv" ] || python3 -m venv "$BASE/venv"
chown -R root:root "$BASE/venv"
"$BASE/venv/bin/pip" install --upgrade pip wheel >/dev/null
"$BASE/venv/bin/pip" install -r "$SRC/requirements.txt"

echo "==> .env (production)"
if [ ! -f "$SRC/.env" ] && [ -f /root/simpledash.env.migrated ]; then
  install -m 600 /root/simpledash.env.migrated "$SRC/.env" && rm -f /root/simpledash.env.migrated
fi
if [ ! -f "$SRC/.env" ]; then
  SECRET=$(python3 -c "import secrets;print(secrets.token_urlsafe(50))")
  DSKEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
  cp "$SRC/.env.example" "$SRC/.env"
  python3 - "$SRC/.env" <<PY
import re, sys
path = sys.argv[1]
values = {"ENVIRONMENT": "production", "SECRET_KEY": "$SECRET", "DEBUG": "0", "ALLOWED_HOSTS": "$DOMAIN",
          "APP_DB_HOST": "127.0.0.1", "APP_DB_PORT": "3306", "APP_DB_NAME": "$DB_NAME", "APP_DB_USER": "$DB_USER",
          "APP_DB_PASSWORD": "$DB_PASS", "DATA_SOURCE_KEY": "$DSKEY",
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
fi
# Redis URL with the password (also fixes an older .env), then: root owns .env, the app may only read it.
python3 - "$SRC/.env" "redis://:$REDIS_PASS@127.0.0.1:6379/0" <<'PY'
import re, sys
path, url = sys.argv[1], sys.argv[2]
text = open(path).read()
if re.search(r"^REDIS_URL=", text, flags=re.M):
    text = re.sub(r"^REDIS_URL=.*$", lambda m: "REDIS_URL=" + url, text, flags=re.M)
else:
    text += "\nREDIS_URL=" + url + "\n"
open(path, "w").write(text)
PY
chown root:"$APP_USER" "$SRC/.env" && chmod 640 "$SRC/.env"

echo "==> Backup login for mysqldump"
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
# upgrade.sh runs as root now: the app user needs no sudo rights at all
rm -f /etc/sudoers.d/simpledash
systemctl daemon-reload
systemctl enable simpledash simpledash-scheduler simpledash-backup.timer

cat <<NEXT

Done. Next steps (see deploy/aws/README.md):
  1. sudo nano $SRC/.env
       - GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / SSO_ALLOWED_DOMAINS
       - MYSQL_HOST / MYSQL_USER / MYSQL_PASSWORD  (the MySQL you query; a SELECT-only user)
       - EMAIL_* for alerts (optional)
  2. sudo $SRC/deploy/aws/upgrade.sh                        # migrate, collectstatic, start, check
  3. cd $SRC && sudo -u $APP_USER $BASE/venv/bin/python manage.py sso_set_owner you@company.com
NEXT
