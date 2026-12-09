-- Runs once, on first start of an empty data directory (postgres image init hook).
-- Extensions go into the app database and into template1, so the test database
-- that pytest-django creates (CREATE DATABASE ... TEMPLATE template1) has them too.
SELECT current_database() AS app_db \gset

\connect template1
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

\connect :app_db
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
