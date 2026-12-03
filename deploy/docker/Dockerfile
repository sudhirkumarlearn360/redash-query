# Simple Dash image. Build from the simple-dash/ folder:
#   docker build -f deploy/docker/Dockerfile -t simpledash .
FROM python:3.12-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential pkg-config default-libmysqlclient-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir --upgrade pip wheel \
    && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libmariadb3 curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --home-dir /data --shell /usr/sbin/nologin simpledash \
    && mkdir -p /data/static /data/tmp && chown -R simpledash:simpledash /data && chmod 750 /data
COPY --from=build /venv /venv
# Code and packages belong to root: the app can read them but never change them (only /data is writable).
COPY . /app
WORKDIR /app
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    STATIC_ROOT=/data/static DOWNLOAD_TMP_DIR=/data/tmp TMPDIR=/data/tmp GUNICORN_BIND=0.0.0.0:8000
# Forwarded headers (X-Forwarded-Proto/For) are trusted by Django only when BEHIND_TLS_PROXY=1, and the
# port must be reachable only from the ALB (security group). gunicorn itself trusts no forwarders.
USER simpledash
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s CMD curl -fs http://127.0.0.1:8000/healthz || exit 1
ENTRYPOINT ["/app/deploy/docker/entrypoint.sh"]
CMD ["web"]
