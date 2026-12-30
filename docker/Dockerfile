# syntax=docker/dockerfile:1
# Build from the repo root:  docker build -f docker/Dockerfile .          (prod, the last stage)
#                            docker build -f docker/Dockerfile --target dev .
#                            docker build -f docker/Dockerfile --target backup .
# Stages: base-build -> dev | build -> prod; backup is independent.

# ---------------------------------------------------------------------------
# base-build: uv + system Python 3.13; the venv lives outside /app so a dev
# bind mount of the source tree never hides it.
# ---------------------------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim AS base-build
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app

# ---------------------------------------------------------------------------
# dev: all dependency groups, runs as root (bind-mounted source), runserver.
# ---------------------------------------------------------------------------
FROM base-build AS dev
ENV PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
# Native libraries of the report PDFs (WeasyPrint, plan-025).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fontconfig fonts-dejavu-core \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-install-project
EXPOSE 8000
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]

# ---------------------------------------------------------------------------
# build: prod dependencies, translations, static files (dummy env, no DB).
# ---------------------------------------------------------------------------
FROM base-build AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gettext \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-project
COPY . /app
RUN DJANGO_SETTINGS_MODULE=config.settings.prod \
    DJANGO_READ_DOTENV=0 \
    SECRET_KEY=build-only-dummy-key \
    DATABASE_URL=postgres://build:build@localhost:5432/build \
    ALLOWED_HOSTS=localhost \
    IP_HASH_SALT=build-only-dummy-salt \
    OWNER_ALERT_EMAIL=build@example.invalid \
    SITE_URL=https://build.invalid \
    PICKUP_PIN_KEY=build-only-dummy-pin-key-0000 \
    /opt/venv/bin/python manage.py compilemessages \
    && DJANGO_SETTINGS_MODULE=config.settings.prod \
    DJANGO_READ_DOTENV=0 \
    SECRET_KEY=build-only-dummy-key \
    DATABASE_URL=postgres://build:build@localhost:5432/build \
    ALLOWED_HOSTS=localhost \
    IP_HASH_SALT=build-only-dummy-salt \
    OWNER_ALERT_EMAIL=build@example.invalid \
    SITE_URL=https://build.invalid \
    PICKUP_PIN_KEY=build-only-dummy-pin-key-0000 \
    /opt/venv/bin/python manage.py collectstatic --noinput

# ---------------------------------------------------------------------------
# backup: pg_dump + restic + rclone. Used by docker/backup.sh.
# python3 (no Django) only parses DATABASE_URL into PG* variables in backup.sh / restore.sh.
# ---------------------------------------------------------------------------
FROM debian:trixie-slim AS backup
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash ca-certificates postgresql-client-17 python3 restic rclone \
    && rm -rf /var/lib/apt/lists/*
COPY docker/backup.sh docker/restore.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/backup.sh /usr/local/bin/restore.sh
# Smoke test: every tool the two scripts call is in the image.
RUN python3 -c "import os, shlex, urllib.parse" \
    && pg_dump --version && pg_restore --version && psql --version \
    && restic version && rclone version
CMD ["/usr/local/bin/backup.sh"]

# ---------------------------------------------------------------------------
# prod (default target): slim runtime, non-root, gunicorn.
# ---------------------------------------------------------------------------
FROM python:3.13-slim-trixie AS prod
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    DJANGO_SETTINGS_MODULE=config.settings.prod \
    MEDIA_ROOT=/data/media
# Native libraries of the report PDFs (WeasyPrint, plan-025).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fontconfig fonts-dejavu-core \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 999 app \
    && useradd --system --uid 999 --gid app --home-dir /app --shell /usr/sbin/nologin app
COPY --from=build /opt/venv /opt/venv
COPY --from=build --chown=app:app /app /app
# Created in the image so fresh named volumes inherit the owner.
RUN mkdir -p /data/media/public /data/media/private \
    && chown -R app:app /data \
    && chmod 0755 /app/docker/loop.sh
WORKDIR /app
# Smoke test: the image must be able to make a PDF.
RUN python -c "from weasyprint import HTML; assert HTML(string='<p>ok</p>').write_pdf().startswith(b'%PDF')"
USER app
EXPOSE 8000
# %(U)s is the path without the query string (plan-001 S4); no client IP, no cookies.
CMD ["gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "3", \
     "--timeout", "30", \
     "--access-logfile", "-", \
     "--access-logformat", "%(t)s \"%(m)s %(U)s %(H)s\" %(s)s %(b)s %(L)s"]
