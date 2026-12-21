# Pages change without a browser reload (owner rule, 2026-12-20)

The owner does not want the browser tab spinner or a full repaint when a menu, link or button is
clicked. The page must change in place with a thin progress line at the top ("single page feel"),
and **every future page in this project must work this way**.

How (D0011, docs/decisions/0011-spa-navigation.md):
- `<body hx-boost="true" data-shell="…">` in the app shell; `static/shared/nav.js` + `nav.css` run
  the bar, the shell guard, the head (CSS) merge, scroll/focus, error pages and double-submit guard.
- `apps.core.middleware.HtmxBoostMiddleware`: boosted requests render the full page.
- Page JS loads from the base and initialises on `htmx:load`; never a `<script>` in a page block.
- `hx-disinherit` on containers with hx-target/select/swap that hold links; `hx-boost="false"` on
  downloads, logout, language form, account/auth, checkout and payment.
- e2e: set `window.__spa` before a click, expect it after (tests/e2e/test_spa_nav.py). Wrap
  every page-changing click in `with page_change(page):` (tests/e2e/spa.py), never
  `expect_navigation()`; `wait_for_url()` alone fires before the new page is settled.
- Storefront: owner said 2026-12-20 "leave it as it is" -> normal page loads, phase 2 on hold
  until the owner asks. Do not boost storefront pages on your own.
- Scripts / stylesheets only through `{% static %}`: their URL gets `?v=<content digest>`
  (config.storage.VersionedStaticFilesStorage). Without it an old cached sidebar.js broke the
  menu groups after a page change (owner report 2026-12-20); Caddy caches /static/ immutable.
