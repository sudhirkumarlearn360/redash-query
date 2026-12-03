# Simple Dash with Docker Compose

The same app as `deploy/aws`, as containers:
- **`web`**: gunicorn;
- **`scheduler`**: scheduled refresh and alerts;
- **`mysql`**: Simple Dash's own data;
- **`redis`**: the cache.

The MySQL people query (the data sources) is outside the stack. Run all commands from the
`simple-dash/` folder.

## Try it on your laptop (production-like)
```bash
cp deploy/docker/.env.docker.example deploy/docker/.env.docker
# edit deploy/docker/.env.docker: SECRET_KEY, DATA_SOURCE_KEY, APP_DB_PASSWORD, MYSQL_ROOT_PASSWORD,
# MYSQL_USER / MYSQL_PASSWORD for the MySQL you query (host.docker.internal = your laptop)
docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker up -d --build
docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker exec web python manage.py doctor
docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker exec web python manage.py sso_set_owner you@careers360.com
```

Open http://localhost:8080.
- **Google sign-in** works if your Google client also has
  `http://localhost:8080/login/google/callback/` as a redirect URI.
- **Without Google:**
  `docker compose … exec web python manage.py sso_login_link you@careers360.com`.

The example file runs `ENVIRONMENT=development` with `DEBUG=1`, so plain http works locally. The
database, cache, web server and scheduler are still the production ones.

## Production on EC2 (behind the ALB)
1. **AWS setup:** do steps 1–6 and 9–10 of [deploy/aws/README.md](../aws/README.md): security
   groups, ACM, target group with `/healthz`, ALB **idle timeout 400 s**, DNS, Google redirect URI.
2. **Install Docker** on the instance:
   `sudo apt-get install -y docker.io docker-compose-v2 && sudo usermod -aG docker ubuntu`.
3. **Get the code:** clone the repository.
4. **`.env.docker`:** use the production block in the example (`ENVIRONMENT=production`,
   `DEBUG=0`, https `SITE_URL`, `ALLOWED_HOSTS`, `BEHIND_TLS_PROXY=1`, `WEB_BIND=0.0.0.0`, `WEB_PORT=80`).
   The ALB target group then points at port 80. **The instance's security group must allow port 80
   from the ALB only.** Otherwise anyone could send forged `X-Forwarded-*` headers straight to the
   app.
5. **Start it:** `docker compose … up -d --build`, then `exec web python manage.py doctor`, then
   `sso_set_owner`.
6. **Check it:** from your laptop, `deploy/smoke_test.sh https://dash.careers360.com`.

**Updating:** `git pull`, then `docker compose … up -d --build`. The web container runs migrations
on start.

**Backups:**
```bash
docker compose … exec mysql sh -c 'exec mysqldump --single-transaction -usimpledash -p"$MYSQL_PASSWORD" simpledash' | gzip > simpledash-$(date +%F).sql.gz
```
Keep the `mysqldata` volume on an EBS disk that has AWS Backup snapshots.

**Logs:** `docker compose … logs -f web scheduler`.
