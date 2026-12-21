# Dev static cache-busting

**What:** In development only, add `?v=<file mtime>` to static URLs. One way is a small `StaticFilesStorage` subclass in the dev settings whose `url()` appends the mtime of the file found by `staticfiles.finders`.

**Why:** The dev `runserver` sends static files with `Last-Modified` and no `Cache-Control`, so Chrome can serve an old CSS file from its heuristic cache for hours. On 2026-12-19 the owner rejected the stock-page box cards three times because the browser still showed the old `stock.css`. A Ctrl+Shift+R fixed it.

**Effort:** About 30 minutes:
- the storage class and the dev settings line;
- a unit test that the URL changes when the file changes;
- a check that the test and prod settings are unaffected (prod already uses hashed names, if `STORAGES` is the manifest storage there).

**Status: DONE 2026-12-20** (after the owner reported menu groups that only opened after a refresh). Production did NOT use hashed names: `StaticFilesStorage` plus Caddy `Cache-Control: immutable` for a year, so the fix went into every environment. `config.storage.VersionedStaticFilesStorage` (base.py) adds `?v=<content sha256[:12]>` to `.js` / `.css` only; test.py keeps the plain storage. See D0011 "Static versions" and rule 8.
