---
name: stack-django-drf
description: Coding, testing and review rules for Django and Django REST Framework code (models, migrations, views, serializers, viewsets, permissions, admin, Celery tasks). Load before writing, testing or reviewing Django/DRF code.
---
# Django + DRF rules

Follow the project's existing patterns first; these rules fill the gaps. Check current APIs with context7 when unsure of a version-specific detail.

## Structure
- One Django app per bounded area. Business logic in `services.py` (writes) and `selectors.py` (reads); views and serializers stay thin.
- Settings split by environment; secrets and hosts from env vars. Never commit `.env`.

## Models and data
- Every FK has an explicit `on_delete`; add `db_index`/`Meta.indexes` for fields used in filters and ordering.
- Constraints in the DB (`UniqueConstraint`, `CheckConstraint`), not only in forms.
- Multi-step writes in `transaction.atomic()`; use `select_for_update()` for counters/balances.
- Migrations: always generate with `makemigrations`; never edit an applied one; destructive changes (drop/rename) in separate steps with a data migration if needed.

## Queries
- Lists that touch relations use `select_related` (FK/one-to-one) and `prefetch_related` (M2M/reverse). No queries inside loops or serializer methods.
- Paginate every list endpoint. Use `.only()`/`.values()` for heavy reports.
- Never build SQL with f-strings; use the ORM or `params=` in `raw()`.

## DRF
- Separate read and write serializers when shapes differ. Explicit `fields`, never `"__all__"` on models with sensitive columns.
- Validation in serializers (`validate_<field>`, `validate`); cross-object rules in services.
- Permissions on every view: `permission_classes` plus object-level checks (`get_queryset` filtered by the user/tenant). Default to deny.
- Consistent error shape; correct status codes (201 create, 204 delete, 400 validation, 403 permission, 404 missing).
- Filtering with `django-filter`; throttling on auth and public endpoints.
- Document with drf-spectacular if the project uses it.

## Tests (pytest + pytest-django)
- Factories (factory_boy) over fixtures. `APIClient` for endpoints.
- Per endpoint: success, validation error, unauthenticated, forbidden (other user's object), and not found.
- Use `django_assert_num_queries` on list endpoints to lock in query counts.

## Commands
`python manage.py check` · `python manage.py makemigrations --check --dry-run` · `pytest -q` · `ruff check . && ruff format .`
