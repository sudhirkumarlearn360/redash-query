# Deploy Simple Dash on AWS EC2 (behind an Application Load Balancer)

Follow the steps in order. Every command is copy-paste. Time: about 1 hour the first time.

```
 people ──HTTPS──▶ ALB (ACM certificate) ──HTTP:80──▶ EC2: nginx ─▶ gunicorn (Simple Dash) ─▶ MySQL (app data, on the EC2)
                                                                        │                 └▶ Redis (cache, on the EC2)
                                                                        └──────────────▶ your MySQL (the data people query)
                                                      EC2: scheduler service (scheduled refresh + alerts)
```

**What runs where:**
- **The EC2 instance** runs:
  - Simple Dash (gunicorn behind nginx);
  - a **scheduler** service for scheduled refresh and alerts;
  - **MySQL 8**, which holds Simple Dash's own data (people, queries, dashboards, logs);
  - **Redis** for the cache.
- **The ALB** handles HTTPS with an ACM certificate.
- **The data people query** stays on your existing MySQL servers (the "data sources").

---

## 0. Before you start
- **AWS access:** you can create an EC2 instance, security groups, a target group, an ALB and an
  ACM certificate.
- **A domain name** for Simple Dash, e.g. `dash.careers360.com`, and access to its DNS.
- **The Google OAuth client** from [docs/GOOGLE_SIGN_IN_SETUP.md](../../docs/GOOGLE_SIGN_IN_SETUP.md)
  (Client ID + secret).
- **A SELECT-only MySQL login** for the database people will query (step 9 shows how).

## 1. Launch the EC2 instance
- **AMI:** Ubuntu Server 24.04 LTS (x86_64 or arm64).
- **Type:** `t3.medium` (2 vCPU, 4 GB) is comfortable; `t3.small` works for a handful of users.
- **Disk:** 30 GB gp3 (MySQL data, backups and downloads being built).
- **Network:** the same VPC as the ALB, and able to reach your data-source MySQL.
- **IAM role (optional):** S3 write access if you want backups copied to S3.
- **Key pair:** yours, for SSH.

## 2. Security groups
| Group | Inbound | Why |
|---|---|---|
| `sd-alb-sg` (on the ALB) | 443 and 80 from `0.0.0.0/0`, or your office/VPN ranges | people reach the ALB |
| `sd-ec2-sg` (on the EC2) | **80 from `sd-alb-sg` only**; 22 from your IP | only the ALB reaches the app |
| your data-source MySQL's group | 3306 from `sd-ec2-sg` | Simple Dash can query it |

MySQL (3306) and Redis (6379) on the EC2 listen on localhost only. Never open them in a security group.

Keep the ALB's **X-Forwarded-For header** setting at its default, **Append**, and `TRUSTED_PROXY_HOPS=1`.
The app takes the visitor's IP (audit log, sign-in events) from the last entry the ALB adds. That's
also why port 80 must accept only the ALB: anyone else could send a fake header.

## 3. Certificate (ACM)
**Certificate Manager → Request → Public certificate:**
1. Enter `dash.careers360.com`.
2. Choose DNS validation.
3. Add the CNAME record it shows to your DNS.
4. Wait until the status is **Issued**.

## 4. Target group
**EC2 → Target groups → Create:**
- **Target type** Instances, **protocol** HTTP, **port** 80, your VPC.
- **Health check:**
  - path `/healthz`;
  - success codes `200`;
  - healthy threshold 2, interval 15 s.
- **Register** your EC2 instance on port 80.

`/healthz` answers even when the request uses the instance IP as its host. It returns `503` if
the app database or Redis is down.

## 5. Load balancer (ALB)
**EC2 → Load balancers → Create → Application Load Balancer:**
- **Basics:** internet-facing (or internal for VPN-only use), at least two subnets, security
  group `sd-alb-sg`.
- **Listener HTTPS:443:** forwards to the target group, certificate from step 3, security policy
  `ELBSecurityPolicy-TLS13-1-2-2021-06`.
- **Listener HTTP:80:** redirects to HTTPS 443 (status 301).
- **After creating it:**
  1. Go to **Attributes → Idle timeout → 400 seconds**.
  2. **Don't skip this.** The default of 60 s cuts off long queries and big downloads.

## 6. DNS
- **What:** point `dash.careers360.com` at the ALB.
- **How:** in Route 53, an **A alias** to the ALB. Elsewhere, a **CNAME** to the ALB's DNS name.

## 7. Install on the EC2
SSH in, then:
```bash
curl -fsSLO https://raw.githubusercontent.com/<you>/<repo>/<branch>/simple-dash/deploy/aws/bootstrap.sh
# (or scp the file up from your laptop)
sudo REPO_URL=git@github.com:<you>/<repo>.git BRANCH=<branch> DOMAIN=dash.careers360.com bash bootstrap.sh
```

**What `bootstrap.sh` sets up:**
- **Packages:** Python, MySQL, Redis and nginx.
- **App database:** the `simpledash` database and user, with a random password.
- **Service user** `simpledash` (no login shell), folders under `/opt/simpledash` and
  `/var/lib/simpledash`, and a Python venv.
- **Who owns what:** the code, the venv and `.env` belong to **root**. The app can read them but never
  change them; it writes only to `/var/lib/simpledash`. So upgrades run with `sudo`.
- **Redis** with a random password (it's in `REDIS_URL`).
- **`.env`** with production values, plus newly generated `SECRET_KEY` and `DATA_SOURCE_KEY`.
- **Services:** systemd units, the nginx site and the nightly backup timer.

**If the repository is private,** the first run stops and prints a public key:
1. Add it in GitHub: **repo → Settings → Deploy keys → Add deploy key**, read-only. (The key is
   `/etc/simpledash/deploy_key`, readable by root only.)
2. Run the same command again.

## 8. Fill in `.env`
```bash
sudo nano $(cat /opt/simpledash/.src)/.env
```

**Set these:**
| Key | Value |
|---|---|
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | from Google Cloud |
| `SSO_ALLOWED_DOMAINS` | `careers360.com,careers360.in,entrance360.com,entrance360.in,academia360.in` |
| `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD` | the MySQL people query (step 9). It becomes the **Default** data source; add more later in Admin → Data sources. |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_FROM` | optional, for alert emails (AWS SES SMTP works) |
| `EMBED_ALLOWED_ORIGINS` | optional, e.g. `https://intranet.careers360.com` |

**Already filled in for you** (leave them unless you know why):
- `ENVIRONMENT=production`, `DEBUG=0`;
- `SECRET_KEY` and `DATA_SOURCE_KEY`. **Back these two up somewhere safe**, e.g. a password
  manager. Without `DATA_SOURCE_KEY`, saved data-source passwords can't be read.
- the `APP_DB_*` keys and `REDIS_URL`;
- `SITE_URL=https://dash.careers360.com`, `ALLOWED_HOSTS`;
- `BEHIND_TLS_PROXY=1`, `DOWNLOAD_TMP_DIR` and `STATIC_ROOT`.

## 9. A SELECT-only login on the MySQL people query
Run this on that MySQL server (as an admin). Repeat the GRANT line for each database people may
query:
```sql
CREATE USER 'simpledash_ro'@'%' IDENTIFIED BY '<strong password>';
GRANT SELECT, SHOW VIEW ON `counselqueue`.* TO 'simpledash_ro'@'%';
FLUSH PRIVILEGES;
```

`root` is refused in production. `manage.py doctor` warns if the login can change data.

**These GRANTs are the real access limit.** A data source's *Allowed databases* field (in Admin) only
trims the database picker and table search: SQL can still name `otherdb.table`. Grant this login only
the databases people should read. Keep `SHOW VIEW`: without it a view can't be estimated, so queries on
it always need approval.

## 10. Google redirect URI
In Google Cloud → Google Auth Platform → Clients → your client → **Authorized redirect URIs**,
add `https://dash.careers360.com/login/google/callback/`.

## 11. Start it
```bash
sudo $(cat /opt/simpledash/.src)/deploy/aws/upgrade.sh
```

**What it does, in order:**
1. Backs up the app database.
2. Installs the Python packages.
3. Runs `migrate`, `collectstatic` and `check --deploy`.
4. Restarts the web and scheduler services.
5. Waits for `/healthz`.
6. Runs `doctor`.

Every line of `doctor` should be ✓, apart from a `!` for anything optional you skipped (e.g.
email).

## 12. Make yourself the Owner
```bash
cd $(cat /opt/simpledash/.src) && sudo -u simpledash /opt/simpledash/venv/bin/python manage.py sso_set_owner you@careers360.com
```

Then open `https://dash.careers360.com` and **Sign in with Google**. Add people in
**Admin → Users**. Roles are explained in the main README.

## 13. Smoke test (from your laptop)
```bash
simple-dash/deploy/smoke_test.sh https://dash.careers360.com
```

**It checks:**
- `/healthz`;
- the sign-in page;
- the security headers (HSTS, CSP, X-Frame-Options and others);
- the http → https redirect;
- static files;
- that the API requires sign-in.

The target group in the AWS console should show the instance as **healthy**.

---

## Moving your local data to the server (optional)
Your laptop has queries, dashboards and people you want to keep.

**1. On the laptop** (inside `simple-dash/`):
```bash
.venv/bin/python manage.py dumpdata --natural-foreign --natural-primary \
  -e contenttypes -e auth.permission -e sessions -e admin.logentry --indent 2 > simpledash-data.json
scp simpledash-data.json ubuntu@<ec2>:/tmp/
```

**2. On the server,** after step 11 and **before** step 12:
```bash
cd $(cat /opt/simpledash/.src) && sudo -u simpledash /opt/simpledash/venv/bin/python manage.py loaddata /tmp/simpledash-data.json
```

Then delete the JSON file. It contains your data.

## Updating to a new version
```bash
sudo $(cat /opt/simpledash/.src)/deploy/aws/upgrade.sh            # same branch
sudo $(cat /opt/simpledash/.src)/deploy/aws/upgrade.sh <branch>   # switch branch
```

It always takes a backup before migrating.

## Backups
- **Nightly:** a `mysqldump` of the app database at 02:30, kept for 14 days in
  `/var/lib/simpledash/backups` (readable by the app user only). Sign-in sessions are left out, so
  a restore signs everyone out.
  - Check it: `systemctl list-timers simpledash-backup.timer`.
  - Run one now: `sudo systemctl start simpledash-backup`.
- **Copy to S3:**
  1. Put `S3_BACKUP_URI=s3://your-bucket/simpledash/` in `/etc/simpledash/backup.env`.
  2. Give the instance role `s3:PutObject` on that bucket, plus `kms:GenerateDataKey` (copies are
     encrypted with KMS). Block public access on the bucket.
  3. Install the AWS CLI (`sudo snap install aws-cli --classic`).
- **Whole-disk snapshots:** also turn on **AWS Backup** daily EBS snapshots for the instance.

## Rolling back
- **Code only:** in the app folder run `sudo git log --oneline` and `sudo git checkout <previous-commit>`,
  then `sudo systemctl restart simpledash simpledash-scheduler`.
- **Data too:** `sudo $(cat /opt/simpledash/.src)/deploy/aws/restore.sh /var/lib/simpledash/backups/<file>.sql.gz`.

## Logs
```bash
journalctl -u simpledash -f              # web requests and errors
journalctl -u simpledash-scheduler -f    # scheduled refresh and alerts
sudo tail -f /var/log/nginx/error.log
```

One-time sign-in links never appear in these logs: nginx and gunicorn replace the token with `…`.
If you turn on ALB access logs, those do contain it; links expire after 10 minutes and work once.

In the app itself:
- **Admin → Audit log:** who changed what.
- **Login events:** sign-ins and refusals.
- **History:** query runs and downloads.

## Troubleshooting
| Symptom | Fix |
|---|---|
| Target group **unhealthy** | `curl -s localhost/healthz` on the EC2. `503` means MySQL or Redis is down (`systemctl status mysql redis-server`). No answer means `journalctl -u simpledash -n 50`. Check that `sd-ec2-sg` allows port 80 from `sd-alb-sg`. |
| Service won't start: `ImproperlyConfigured: Settings (production): …` | The message names the missing `.env` value. Fix it, then run `upgrade.sh`. |
| Google says **redirect_uri_mismatch** | Step 10: the URI must be exactly `https://<domain>/login/google/callback/`, and `SITE_URL` must be `https://<domain>`. |
| Every form says "Please reload the page" | `SITE_URL` doesn't match the address in the browser, or `BEHIND_TLS_PROXY=1` is missing. |
| Long queries or downloads stop after about 60 s | The ALB idle timeout is still 60 s (step 5). |
| Download fails for big files | `DOWNLOAD_TMP_DIR` needs free disk space (`df -h /var/lib/simpledash`). |
| `doctor`: source warns "can change data" | Recreate the login with SELECT only (step 9). |
| Scheduler "not running" in `doctor` | `systemctl status simpledash-scheduler`, then `journalctl -u simpledash-scheduler -n 50`. |
| Locked out (Google down or misconfigured) | `cd $(cat /opt/simpledash/.src) && sudo -u simpledash /opt/simpledash/venv/bin/python manage.py sso_login_link you@careers360.com`. Open the printed link within 10 minutes. |
