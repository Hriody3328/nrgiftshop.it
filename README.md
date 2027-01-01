# NR Gift Shop

Django 6.1 + PostgreSQL, server-rendered templates + HTMX. Italian (default) and English.
Rules for Claude sessions: `CLAUDE.md`. Plans: `docs/`.

## Start on a new PC (5 steps)

1. **Clone and install tools:** `git clone <repo> && cd nr-gift-shop`; install git, [uv](https://docs.astral.sh/uv/) (Python 3.13 is fetched by uv) and either Docker or PostgreSQL 17.
2. **Config:** `cp .env.example .env` and set `SECRET_KEY`, `IP_HASH_SALT`, `DATABASE_URL`.
3. **Database**
   - *With Docker:* `docker compose -f docker/compose.dev.yml up -d --build` (app + PostgreSQL + mail catcher; added by the Docker work package), then prefix the commands below with `docker compose -f docker/compose.dev.yml exec web`.
   - *Without Docker (local PostgreSQL):* create a role with `CREATEDB` and a database, e.g.
     `CREATE ROLE nrgift LOGIN PASSWORD '...' CREATEDB; CREATE DATABASE nrgift_dev OWNER nrgift;`
     and put it in `DATABASE_URL=postgres://nrgift:...@localhost:5432/nrgift_dev`.
     As the `postgres` superuser, also run in **both** `nrgift_dev` and `template1` (so test databases get them):
     `CREATE EXTENSION IF NOT EXISTS btree_gist; CREATE EXTENSION IF NOT EXISTS pg_trgm;`
     `.env` also needs `SECRET_KEY`, `ALLOWED_HOSTS=localhost,127.0.0.1`, `SITE_URL=http://localhost:8000` and `IP_HASH_SALT` (see `.env.example`).
4. **Set up** (on Windows, first install the PDF libraries once: [docs/ops/pdf-windows.md](docs/ops/pdf-windows.md)):
   ```bash
   uv sync
   uv run python manage.py migrate
   uv run python manage.py createcachetable
   uv run python manage.py create_owner --email owner@example.it
   ```
5. **Run:** `make dev` (or `uv run python manage.py runserver`), open the shop at `http://localhost:8000/it/` and the staff portal at `http://portal.localhost:8000/` (two separate sites, [docs/ops/domains.md](docs/ops/domains.md)).

## Checks (same as CI)
```bash
make check        # ruff, mypy, import-linter, django check, migrations check, pytest
make test         # pytest with coverage
make fmt          # ruff fix + format
```
Production settings check:
`DJANGO_SETTINGS_MODULE=config.settings.prod uv run python manage.py check --deploy`
(needs `SECRET_KEY`, `DATABASE_URL`, `ALLOWED_HOSTS` in the environment).
