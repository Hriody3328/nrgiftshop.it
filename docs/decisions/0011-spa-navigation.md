# 0011 — Page changes without a browser reload (htmx boost), with a top progress bar

_Status: **accepted** · 2026-12-20 · Owner request: "no browser load on any menu or button; a thin progress line on the page; single-page feel; every future page works this way"_

## Context
Every menu link, button and form in the portal triggers a full browser navigation. The tab spinner turns, the whole page repaints and the sidebar loses its scroll position. The owner wants a single-page feel:
- the page changes in place;
- a thin progress line runs across the top while it loads;
- the browser does not reload.

The stack is Django templates + htmx 2.0.8 (D0001). htmx `hx-boost` turns normal links and forms into AJAX requests: it swaps the `<body>` and pushes the URL. It is progressive enhancement, so every URL still works as a normal page.

Audits on 2026-12-20 found what breaks if `hx-boost` is simply switched on:
1. **Head is not merged.** Each page adds its own CSS in `{% block extra_head %}` (stock.css, orders.css …). Only `<title>` changes on a boosted swap.
2. **Scripts in the swapped body do not run** (`allowScriptTags: false`), and page scripts that bind once at load do not re-bind. Examples: sidebar.js, stock.js, print.js, the password eye toggle in portal.js.
3. **Some views return a fragment when `HX-Request` is set.** A boosted request also sends `HX-Request: true`, so a boosted click on "Orders" or "Customers" would get only the rows.
4. **`hx-target` / `hx-select` / `hx-swap` on list containers (`#p-results`) are inherited by every link inside.** A click on a row would swap the next page into the list box.
5. **Some URLs must stay full loads:**
   - downloads (Excel / PDF, label PDF);
   - logout;
   - the language switch (`<html lang>`);
   - login and other auth pages (a different page shell);
   - checkout and PayPal pages (their own CSP with a nonce, and the money path).
6. Error pages (4xx/5xx) were set not to swap, so a boosted link to a missing page would do nothing visible.

## Decision
**Boosted navigation is the default for every portal page.** The storefront keeps normal page loads: on 2026-12-20 the owner decided to leave it as it is (phase 2 below is on hold until the owner asks for it).

**Client: `static/shared/nav.js` + `static/shared/nav.css`** (loaded by each site's base after htmx). The script:
- **Progress bar.** A thin brand-coloured line fixed at the top runs while a boosted request, a back/forward restore, or a request from an element with `data-nav-progress` is in flight. It is appended to `<html>`, so body swaps never remove it. Reduced motion gives a still bar.
- **Shell guard.** Each base sets `data-shell` on `<body>` (`portal`, `portal-auth`, `storefront` …). If a boosted response has a different shell, the swap is cancelled and the browser loads the final URL normally. This covers a session that expired and was redirected to login, and a link that crosses between sites. It does the same when the response is not `text/html`.
- **Head merge.**
  - **Stylesheets.** Stylesheets the new page needs are added to `<head>` before the swap. `#main` stays hidden until they have loaded, with a 4 s cap, so there is no flash of unstyled content. Stylesheets the new page does not have are removed after the swap.
  - **Metas.** `<meta name="referrer">` and `<meta name="csrf-token">` are copied.
  - **Title.** htmx itself updates `<title>`.
- **Body attributes** (`class`, `data-*`) are copied from the new `<body>`.
- **After a boosted swap of `<body>`:**
  - scroll to the top, or to the URL's `#anchor`;
  - move focus to `#main` (`tabindex="-1"`) for screen readers.
- **Errors.**
  - **4xx/5xx in the same shell.** The error page is swapped in as the whole page, as a normal load would show it (also when the click only meant to swap a part, like a pager).
  - **GET answered by another shell, by a non-HTML body, or lost (network error, timeout).** The browser loads the URL normally; a GET is safe to send again.
  - **POST whose outcome is unknown** (an answer outside the shell such as the 500 / 404 / CSRF pages or a proxy 502 without redirect, a lost connection, a timeout). The POST is **never sent again on its own**, not even as a GET: the buttons stay disabled and a banner says the action may or may not have been saved, with a "Reload page" button (a GET of the page the form was on). A POST that was redirected to another shell (login, re-auth) loads that page normally.
- **One POST at a time.** While a boosted POST is on its way the `<body>` is `inert` and new boosted requests are cancelled, so a late answer can never replace a page the user moved to. A newer boosted GET aborts an older one (a POST is never aborted).
- **Double submit.** The submit buttons of a boosted form are disabled while its request is in flight; the clicked button's name / value is added from `event.submitter` when htmx missed it.
- **Deploys.** Each page carries `<meta name="asset-version">` (a digest of every static JS / CSS file, `core_tags.asset_version`). When it changes, the next navigation is a normal load, so no tab keeps old scripts. Under DEBUG the digest comes from file times and sizes, checked again after a second, so an edit in development does the same.
- **Static versions (added 2026-12-20 after an owner report).** The menu groups stopped opening after a page change until a refresh. The cause was the browser running an old cached `sidebar.js`, which bound its clicks to the first sidebar only. File names are not hashed, and Caddy serves `/static/` as `immutable` for a year (in development the browser's heuristic cache does much the same), so a normal load did not fetch the new file either. Every `.js` / `.css` URL from `{% static %}` now ends in `?v=<content digest>` (`config.storage.VersionedStaticFilesStorage`, in every environment). The digest changes only when the file does. Fonts and images keep their plain URL, because the CSS refers to them by relative path and a `<link rel="preload">` must match that URL.
- **Redirect anchors.** The browser drops a redirect's `#anchor` from the XHR. The middleware passes it in a 10-second `nav-anchor` cookie; nav.js scrolls there (opening a `<details>`), and puts it in the address.
- **Back-forward cache.** A portal page restored from the bfcache loads again (`pageshow`), so nothing of a logged-out session shows on a shared PC.
- **Back/forward.** `historyCacheSize: 0` stays, and `historyRestoreAsHxRequest: false` is set, so htmx asks the server for the full page. The same head merge, body-attribute copy and shell guard run on restore.

**Server: `apps.core.middleware.HtmxBoostMiddleware`.**
- **Request.** For a boosted request (`HX-Boosted: true`), it removes `HX-Request`, so every view, now and later, renders the full page. Views that answer real htmx requests with partials keep working for non-boosted requests.
- **Response.**
  - A response that varies on `HX-Request` also varies on `HX-Boosted`, so a cache cannot mix full pages with fragments.
  - A boosted POST that is not redirected gets `HX-Push-Url: false`: a POST-only URL in the history would fail on Back or reload.
  - A redirect with a valid `#anchor` sets the `nav-anchor` cookie (see Deploys / Redirect anchors above).
- **Access log.** `docker/app.caddy` deletes the `Hx-Current-Url` request header from the log (it holds the page URL with search terms).

**Templates.**
- **Base templates:**
  - `<body hx-boost="true" data-shell="…">`, only for pages inside the app shell (the portal with its navigation, the storefront);
  - `<main id="main" tabindex="-1">`;
  - allauth pages (password, 2FA, passkeys) render inside the portal layout but set their own shell, `portal-account`, without `hx-boost` (`templates/allauth/layouts/base.html` overrides `{% block shell %}`): they run their own scripts, so they always load normally;
  - the money steps behind a password (owner actions `orders/owner_action.html`, the money panel `payments/order.html`) set the shell `portal-plain`, without `hx-boost` (plan-008 R2: no HTMX on gated forms). Links into them carry `hx-boost="false"`;
  - `<meta name="referrer" content="same-origin">` and `<meta name="asset-version">` sit in the base head; the body carries the banner labels (`data-nav-error`, `data-nav-offline`, `data-nav-reload`).
- **Containers that swap a part of the page** (`#p-results` and the like) carry `hx-disinherit="hx-target hx-select hx-swap hx-indicator"`. Their pager and sort links repeat those attributes on themselves.
- **Preview boxes that post on input** (`#card-preview`, `#cp-preview`) carry `hx-disinherit="*"`.
- **Opt-out with `hx-boost="false"`:**
  - download links (Excel, PDF);
  - logout;
  - the language form;
  - links into checkout and payment;
  - auth (login, password reset, OAuth);
  - any form that returns a file.
  - `target="_blank"` links are never boosted.
- **Page JavaScript is loaded by the base, never from a page block.** The one exception is the blocking `sidebar.js` loader right after the sidebar (it restores the menu before the first paint); it is idempotent and re-applies itself on `htmx:afterSwap`. It initialises on `htmx:load` (new content) and keeps document-level listeners to one set. It works the same on a full load and on a boosted swap. A page-only `<script>` in `extra_head` or `extra_body` is allowed only on pages that are opted out of boost (checkout, payment).
- **Page CSS** may stay in `extra_head`. The head merge loads it.

## Rules for all future work
1. Every new page must work when reached by a boosted click and by a direct load. Check both.
2. New JavaScript initialises on `htmx:load` (scoped to `event.target`) and uses delegated or once-only document listeners. Do not rely on `DOMContentLoaded` alone.
3. A view never decides on `HX-Request` alone for anything a user can navigate to. The middleware makes boosted requests look like normal ones. If a view must tell them apart, use `request.headers.get("HX-Boosted")`.
4. Any container with `hx-target`, `hx-select` or `hx-swap` that has links or forms inside gets `hx-disinherit`.
5. Downloads, auth, logout, language switch, checkout and payment links get `hx-boost="false"`.
6. The e2e check for any new page clicks into it from the menu and asserts that no full reload happened. Set `window.__spa` before the click and expect it to still be there after.
7. In e2e tests, wrap every click or submit that changes the page in `with page_change(page):` (`tests/e2e/spa.py`). Do not use `page.expect_navigation()`: it resolves on htmx's `replaceState` of the current address, before the request. `page.wait_for_url()` alone is not enough either: htmx changes the address as it swaps, before the new page is settled. nav.js marks a change in progress with `html[data-nav-pending]` (from the swap to `nav:done`) and counts finished ones in `html[data-nav-seq]`. `page_change` waits for both.
8. Reference every script and stylesheet through `{% static %}`, never as a hard-coded `/static/...` path: only then does its URL carry `?v=<digest>`, and a changed file reaches every browser. The e2e check `test_menus_open_after_every_page_change` asserts this for the portal head.

## Phase 2 (storefront) — on hold (owner, 2026-12-20: "leave the storefront as it is")
Kept for the day the owner asks for it. What needs care:
- **Cart.** The cart views answer `HX-Request` with the drawer. The middleware fixes this.
- **Cookie bar and footer accordions.** storefront.js `initShell`, the cookie bar, the footer accordions and the wishlist `fill()` must run on `htmx:load`.
- **Product and shop scripts.** product.js needs delegation. shop.js and countdown.js must load from the base.
- **SEO head tags.** Meta description, hreflang and robots are not merged on a boosted swap. Search engines always do full loads, so this only affects what a browser tab holds.
- **Coupon links.** `CouponLinkMiddleware` captures `?coupon=` only on real navigations (`Sec-Fetch-Mode: navigate`). Coupon links must be `hx-boost="false"`, or the middleware must also accept boosted requests.
- **Pages that stay full loads.** Checkout, payment, done, receipt and all auth pages. They set `hx-boost="false"` on their body.

## Adversarial review (2026-12-20, architect)
No blocker: no path lets boost confirm an order or record money; every money and stock POST is replay-safe on the server (`form_key`, `sale_key`, `entry_key`, `expected_*`, one-time session keys). The should-fix items were applied before this decision went live:
- F1 / F2: a POST with an unknown outcome is never repeated; banner + disabled buttons (see Errors).
- F3: one POST at a time, page inert while it runs.
- F4: `Hx-Current-Url` removed from the access log.
- F5: bfcache restore reloads a portal page.
- F6: allauth pages are their own shell and never boosted.
- Notes N1 (referrer meta in the base), N2 (asset version), N3 (`HX-Push-Url: false`), N4 (history errors reload), N5 (stylesheet removal race), N6 (submitter), N7 (CSRF meta), N8 (redirect anchors), N9 (focus after CSS) are applied. N10 belongs to phase 2.

## Consequences
- Faster, app-like navigation. The sidebar no longer repaints from scratch on every click.
- Every page change parses the response once more on the client (DOMParser), which is a small cost.
- Page JavaScript has to be written for `htmx:load`. This is enforced by the rules above and by the e2e SPA check.
