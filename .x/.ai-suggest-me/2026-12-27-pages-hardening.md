# Content pages: small hardening left after plan-009 slice B review

- **Python runtime:** the venv is CPython 3.13.0 (`.venv/pyvenv.cfg`). Its `html.parser` predates the 2025 fixes
  (CVE-2025-6069 quadratic parsing; comment / raw-text / CDATA changes). The page sanitiser rebuilds HTML from an
  allowlist, so parser differences cannot inject markup, but pin the latest 3.13.x on dev and the VPS and rerun
  `apps/content/tests/test_page_html*.py` (some expected outputs for `textarea` / `title` may change). Effort: 30 min.
- **Trigger functions** in `content.0003_pages` name `content_page` without a schema and without
  `SET search_path`. No exploit (only someone who can already run SQL as the app role could shadow the table).
  Optional: a later migration that re-creates both functions with `SET search_path = pg_catalog, public`. Effort: 20 min.
