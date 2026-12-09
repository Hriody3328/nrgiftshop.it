.PHONY: dev check test lint fmt migrate

dev:  ## run the dev server
	uv run python manage.py runserver

migrate:
	uv run python manage.py migrate
	uv run python manage.py createcachetable

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

test:
	uv run pytest --cov

check: lint
	uv run mypy
	uv run lint-imports
	uv run python manage.py check
	uv run python manage.py makemigrations --check --dry-run
	uv run pytest
