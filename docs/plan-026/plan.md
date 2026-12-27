# Plan 026: Storefront visitor analytics (who visits, what they look at)
Status: **final** v1.2 (Review 1 written in; owner answers 2026-12-27); build when the owner says so · Created: 2026-12-27

Requirement (owner, 2026-12-27): "when someone visits the storefront: who visited, a customer or a non-user, which IP,
which pages they open, so we can analyse which products / pages non-users look at and which customer looks at what.
Suggest how to manage it and how to keep it in the admin."

Owner decisions (2026-12-27, "plan approve"):
- **Two levels.** Level 1 = everyone, pseudonymous statistics, no consent (legitimate interest). Level 2 = a logged-in
  customer's own product-viewing history, only with that customer's separate opt-in.
- **Raw IP only in a 14-day security log**, owner only. Analytics never stores a raw IP.
- **Own system inside Django**, not Umami / Plausible. This replaces BRD 00 **Q32** and BRD 06 "Analytics"
  (new decision record, WP0).

Documents: decision [D0014](../decisions/0014-own-visitor-analytics.md) · LIA [lia.md](lia.md) · privacy and cookie texts
[privacy-texts.md](privacy-texts.md) · plain-language summary for the owner [client-summary-bn.md](client-summary-bn.md).
WP0 docs and the WP7 texts are written (2026-12-27); WP7 still adds the locale strings and the PrivacySection in code.

Not legal advice. Before go-live the owner has the privacy policy, cookie policy, banner and the legitimate-interest
assessment checked by their commercialista / privacy adviser (see "Legal checklist").

## Owner answers (2026-12-27)
- "BRD Q32 (Umami / Plausible) is dropped; we build our own system." -> WP0 writes the decision.
- "No cookies: take the customer's acceptance, then keep the history. Do it the way that is best, so there is no
  trouble." -> Q1-Q5 and Q7 take the defaults (bold). Q6 is decided: **no cookie banner**, see AC10 (v1.2).
  The storefront keeps only strictly necessary cookies (session, CSRF, language); Level 2 history is kept only
  after the customer's own opt-in on the account page.

## Legal basis (EU / Italy)
Two different laws apply; the design answers each one separately (Review 1, R1-1).

**ePrivacy art. 5(3) / Codice Privacy art. 122 (storing or reading on the device).**
- Level 1 stores and reads **nothing** on the device: no cookie, no localStorage, no JS beacon. So no consent is
  needed under this law for Level 1.
- No new cookie is added at all (v1.2): the cookie bar is removed and only the session, CSRF and language cookies stay.

**GDPR (processing personal data).**
- **Level 1 is pseudonymised, not anonymous.** The daily hash is personal data while that day's salt exists.
  - Basis: **legitimate interest** (art. 6(1)(f)): knowing which pages and products work, for a small shop.
  - A short legitimate-interest assessment (LIA) is written in WP0.
  - The privacy text names the purpose and the **right to object** (art. 21).
  - Minimisation (AC2) makes the data close to anonymous after the daily rollup: the visitor hash is blanked
    and the salt deleted.
- **Level 2 is profiling of a known customer**, so the basis is **consent** (art. 6(1)(a)). It must be specific,
  separate, unticked, and as easy to withdraw as to give (art. 4(11), 7). It is **not** tied to the cookie bar.
- **Security log**: legitimate interest (art. 6(1)(f), recital 49, network and information security).
  - Narrow triggers, 14 days, owner only.
- The Garante guidelines of 10 June 2021 (cookies and other tracking tools) are followed for the banner: no
  pre-ticked box, Reject as easy as Accept, a "Cookie settings" link, no new prompt for 6 months after a refusal.

## Goal and acceptance criteria

**AC1 Count (allowlist, R1-5).**
- One `PageView` is written only for a 200 HTML GET whose `request.resolver_match.url_name` is in an
  **allowlist**:
  - home, home_new;
  - shop (category / filter);
  - product;
  - about, contact;
  - the content / legal pages;
  - cart, checkout (the page only).
- Not counted:
  - requests with `HX-Request` but without `HX-Boosted` (partials: `search/suggest`, `wishlist/cards`,
    `checkout/quote`, cart and coupon fragments);
  - HEAD, and prefetch (`Sec-Purpose` / `Purpose: prefetch`);
  - bots: a user-agent list, no `Accept-Language`, and the Lighthouse / Playwright user agents in test settings;
  - staff and owner users (`is_staff` or role ≠ customer);
  - error pages.
- `lang` comes from `get_language()`.

**AC2 Minimised data (R1-2).**

`PageView` holds:
- `day` and `hour`: the time is cut to the **hour**, not the minute;
- `visitor` (the daily hash, blanked after that day's rollup);
- `url_name`;
- `kind`: home, shop, product, page, cart, checkout;
- `product_id` (product pages only) and `category_id` (from a whitelisted shop query parameter);
- `page_slug` (content pages only);
- `ref_domain`: the domain only, and empty for our own domain;
- `device` (phone / tablet / desktop) and `browser` family;
- `country` (2 letters, nullable);
- `is_customer` and `lang`.

It never holds:
- a raw path or query string;
- an IP, a full user agent, a user id or a cookie value.

Order, checkout-done, pay, receipt, account and tracking URLs are never counted at all.

**AC3 Speed and safety.**
- The middleware sits right after `AuthenticationMiddleware` (base.py) and writes **after** `get_response`.
  `ATOMIC_REQUESTS` is not set (False), so the write is outside any request transaction.
- It catches only `DatabaseError`, logs it, and still returns the response.
- Query budget per counted page:

  | Visitor | Extra queries |
  |---|---|
  | Anonymous | +1 INSERT |
  | Logged-in customer | +1 INSERT (`request.user` is already loaded on these pages) |
  | Consented customer on a product page | +1 `CustomerView` INSERT; the consent flag is cached in the session, so there is no SELECT |

**AC4 Daily salt (R1-9).**
- `DailySalt(day unique, salt)`: created with `INSERT … ON CONFLICT DO NOTHING` + `SELECT`, then kept in a
  per-process memo keyed by `localdate()` (Europe/Rome). This is safe across gunicorn workers at midnight.
- `visitor = sha256(salt + ip_key(client_ip) + ua_family)`. `client_ip` comes from
  `allauth.core.internal.httpkit.get_client_ip`, the same as `audit/context.py`; prod trusts 1 proxy.
- The salt of a closed day is deleted by the tick even if the rollup fails.

**AC5 Rollup and retention (R1-8).**

`analytics.rollup` is registered in `apps.core.tick_registry` with `every=1h`, `max_age=3h`, `timeout=10m`.
Each run:
1. Deletes the salts for `day < localdate()`. This runs first and on its own.
2. Rolls up every **closed** day (`day < localdate()`) that has raw rows and no `RollupDay` marker, into:
   - `DailyStat(day, kind, url_name, page_slug, product_id, category_id, ref_domain, device, country, is_customer,
     lang, views, visitors)`;
   - `DailyTotal(day, visitors, views, customer_views)`.
3. Blanks `visitor` on that day's raw rows and writes the `RollupDay` marker, all in one transaction per day.
4. Runs retention:
   - `PageView` older than 90 days;
   - `CustomerView` older than 12 months;
   - `SecurityAccessLog` older than 14 days;
   - `CartEvent` older than 90 days (its totals are already in `DailyStat`).

A day that already has a marker is never rolled up again. That keeps history safe after the raw rows are gone.

**AC6 Funnel (R1-7).**
- `CartEvent(day, product_id)` is written by the storefront `cart_add` view after a successful add.
- Orders per product per day come from `orders` (existing data, a selector in analytics).
- The Visitors page shows views, carts and orders per product.

**AC7 Visitors page.**
- Portal, owner only: Reports > Visitors.
- Date chips: today, 7 days, 30 days, month, custom.
- Cards: visitors (labelled "sum of daily visitors" for a range), page views, customer share, orders / visitors %.
- Sections:
  - top products: views, carts and orders, with a small bar;
  - top pages;
  - sources: ref domains, plus "direct";
  - device;
  - country.
- Reads `DailyStat` / `DailyTotal` for closed days, and raw `PageView` for today.
- Excel through the plan-025 viewer pattern, no CSV.
- Works after a boosted click and on a direct load, at 360 / 390 / 768 / 1280.
- An "approximate (bots filtered)" note.

**AC8 Level 2 consent (R1-3, R1-4).**
- A separate, unticked switch on the storefront account privacy page, with its own text (Q5). There is also an
  optional one-time card after login, with "Yes" and "No thanks" as equal buttons.
- It is never given through the cookie bar. A guest's Accept never creates a `ConsentRecord`.
- Withdrawal is one analytics service, in one transaction: it appends the `ConsentRecord` withdrawal (through an
  accounts service) and deletes all `CustomerView` rows.
- The consent text has a version. A new version asks again.

**AC9 Customer history.**
- `CustomerView(user, product_id, at)`: products only, last 12 months.
- Shown to the owner as a "Recently viewed" card (last 20) on the portal customer detail page. Without the consent
  it shows "No consent".
- Shown to the customer as "Recently viewed" on the storefront, if Q5 = yes.

**AC10 No cookie banner (owner 2026-12-27, v1.2; replaces the R1-15 cookie-bar design).**
- The storefront sets only strictly necessary cookies: the session, CSRF and language cookies. Level 1 sets nothing.
  Under the Garante guidelines (10 June 2021), technical cookies need an information notice, not consent and not a
  banner.
- So the cookie bar is **removed**:
  - `templates/storefront/partials/cookie_bar.html` and its include;
  - the cookie-bar code in `static/storefront/js/storefront.js`, including the old localStorage key `nr-cookie`,
    which is cleared once;
  - the bar CSS.
- The footer keeps a "Cookie policy" link. The cookie policy lists every cookie with its name, purpose and lifetime
  (WP7 text).
- A test fails if any storefront response sets a cookie that is not in the allowlist (session, csrftoken,
  django_language).
- **Fallback.** If the adviser decides Level 1 needs consent, `ANALYTICS_REQUIRE_CONSENT=True` counts only
  logged-in customers with the Level 2 consent. Guests are then not counted at all, so no banner comes back.

**AC11 Security log (R1-12).**

`SecurityAccessLog(at, ip, path ≤200, method, status, user_id null, ua ≤200, event)` is written only for these
events:
- allauth `user_logged_in` and `user_login_failed`;
- password reset request;
- signup;
- portal login;
- checkout POST;
- any 403 or 429 response.

How it is written:
- through signals or the middleware after the response, never inside the allauth transaction;
- 14 days, owner only, read-only, filters (IP, event, status, date), no export.
- On erase, `user_id` is set to null and the rows age out within 14 days (default Q7). Rows are never deleted by IP,
  because an IP can be shared by several people.

**AC12 Privacy rights (R1-14).**
- `apps.analytics` registers a `PrivacySection` (accounts/privacy.py, unique key, rank < 90):
  - export: the `CustomerView` rows;
  - erase: deletes the `CustomerView` rows and nulls the `user_id` on `SecurityAccessLog`.
- Consent records are already exported by accounts; they are not exported twice.

**AC13 Texts.**
- Draft IT and EN paragraphs for the privacy policy and the cookie policy are written in
  `docs/plan-026/privacy-texts.md`: purposes, bases, LIA summary, retention, the right to object and the rights
  over the history.
- The owner publishes them through plan-009 Pages after the adviser check.

## Approach (and rejected alternatives)
**Chosen: a new app `apps/analytics`, a layer of its own directly below `apps.portal | apps.storefront` and above
`apps.payments` (R1-6).**
- Imports: `orders` (funnel selector), `catalogue` (ids and names), `accounts` (consent selector, privacy
  registration, consent service), `audit` (`ip_key`) and `core` (tick registry).
- Nothing below it imports it. Storefront and portal call it.
- The product view sets `request.analytics_product_id = found.id` (views/product.py).
- `shop` sets `request.analytics_category_id`.
- `cart_add` calls `analytics.services.record_cart_add()` after `services.add_item` succeeds (views/cart.py).
- No hook is needed.

Rejected:
- **Umami / Plausible.** They cannot join our products, carts, orders and consented customers, and they add a
  container.
- **A JS beacon.** It needs CSP changes, ad-blockers stop it, and a client id needs consent.
- **A raw IP and user id on every view.** That is profiling everyone, so it needs consent for all visitors.
- **Buffering writes in the cache.** `CACHES` is a `DatabaseCache`, so a buffer saves nothing.

## Work packages (non-overlapping files)
- **WP0 Decision + BRD + LIA** (docs):
  - `docs/decisions/00xx-own-visitor-analytics.md` (supersedes Q32);
  - `docs/plan-026/lia.md`, the legitimate-interest assessment for Level 1 and the security log;
  - BRD 00 Q32 and BRD 06 Analytics / Privacy rows;
  - ROADMAP: plan-026 row, and plan-015 drops Umami.
- **WP1 Data:**
  - `apps/analytics/` with these models: `DailySalt`, `PageView`, `CartEvent`, `DailyStat`, `DailyTotal`,
    `RollupDay`, `CustomerView`, `SecurityAccessLog`;
  - migration `analytics 0001`, with indexes `(day)`, `(day, product_id)`, `(user, at)`, `(at)` on the security log;
  - `INSTALLED_APPS` and its layer comment (base.py), the `.importlinter` layers contract;
  - `ConsentKind.ANALYTICS_PERSONAL = "analytics_personal"` (18 chars, fits `max_length=20`), plus migration
    `accounts 00xx` (the choices change is an AlterField).
- **WP2 Collect:**
  - `apps/analytics/middleware.py`, `services/collect.py`, `rules.py` (the allowlist and bots), `ua.py`, `salt.py`;
  - one line each in the storefront product, shop and cart_add views;
  - `CustomerView` write.
- **WP3 Jobs:** `services/rollup.py` + the registration in `apps.py` `ready()`, as AC4 and AC5 describe.
- **WP4 Consent UI:**
  - the storefront account privacy page switch, the optional post-login card, `views/consent.py` (POST, CSRF);
  - remove the cookie bar (`cookie_bar.html`, its include, its JS and CSS; clear the old `nr-cookie` key once), and keep the footer "Cookie policy" link;
  - the customer "Recently viewed" block if Q5 = yes.
  - No inline script.
- **WP5 Country (Q3):**
  - `integrations/geoip/` (`Protocol` + an adapter over `maxminddb`, opened once per process with `MODE_MMAP`) and
    a forbidden-import contract;
  - the DB-IP Lite country file, its path in settings, a monthly update in the deploy script, and an attribution
    line in the privacy text.
  - Without the file, country stays empty.
- **WP6 Portal:**
  - `apps/portal/analytics/` (views), `apps/analytics/selectors.py`;
  - templates `portal/analytics/visitors.html`, `security_log.html`, the customer detail card;
  - `static/portal/css/analytics.css`;
  - menu: Reports "Visitors" and Settings "Security log";
  - Excel through the plan-025 helper.
- **WP7 Privacy + texts:**
  - the analytics `PrivacySection`, the withdrawal service;
  - `docs/plan-026/privacy-texts.md` (IT + EN);
  - locale .po.
- **WP8 Tests:**
  - **Unit:**
    - the allowlist: order, checkout-done, pay, receipt, account and tracking URLs are never stored; HX partials,
      HEAD, prefetch, bots and staff are not counted;
    - no IP, user or raw path field on `PageView` (a model-field test);
    - the hash differs across days;
    - `visitor` is blank after the rollup, and the salt is deleted even when the rollup raises;
    - the rollup is idempotent, a marked day is never redone, midnight across two days, a range with no raw rows;
    - retention deletes;
    - a failing INSERT still returns 200;
    - `X-Forwarded-For` behind the proxy;
    - only a logged-in customer's own switch writes a `ConsentRecord`; consent on, off, and withdrawal deletes the history;
    - the storefront sets no cookie outside the allowlist;
    - export and erase (`user_id` nulled on the security log);
    - security-log triggers;
    - owner-only pages give 403 to staff and customers and 302 to anonymous users;
    - storefront query budgets: exactly +1, per AC3.
  - **e2e:**
    - a product view shows in Visitors after the rollup;
    - no cookie bar on the storefront, and only allowlisted cookies set (session, csrftoken, django_language);
    - the account privacy switch;
    - SPA navigation into Visitors.
  - `lint-imports` passes with the new layer.

## Data / migrations
- New: `analytics 0001` (8 small tables); `accounts 00xx` (the consent choice).
- Volume: about 2 000 views a day gives about 180 000 `PageView` rows in 90 days, a few tens of MB. `DailyStat` stays
  small. No partitioning.
- Deploy: migrate **before** the new code, because the middleware writes to the new tables.

## UI (pages, states)
- **Visitors** (phone first):
  - date chips; 4 stat cards (2×2 on phones, 4 in a row from 768);
  - section cards (top products, top pages, sources, devices, countries); 1280: two columns;
  - empty state "No visits in this period".
- **Customer detail** (portal): a "Recently viewed" card with product thumbs (scrolls on phones), or "No consent".
- **Security log**: the shared stock-list pattern (filters, rows, pager; cards on phones).
- **Storefront**:
  - the account privacy page switch;
  - an optional one-time card after login;
  - no cookie bar; the footer "Cookie policy" link stays;
  - "Recently viewed" for the customer (Q5).

## Risks
- **Legal.** If the adviser says Level 1 needs consent too, the setting `ANALYTICS_REQUIRE_CONSENT` (default False)
  counts only logged-in customers with the Level 2 consent (AC10); guests are not counted. Nothing else changes.
- **Re-identification within one day.** Someone with DB access during the day could recompute the hash from
  `placed_ip_key` on orders. Three things limit this:
  - the time is cut to the hour;
  - there are no order or account URLs;
  - `visitor` is blanked at the rollup.
  The LIA records this residual risk.
- **Bot noise.** The bot list lives in one file, and the page says the numbers are approximate.
- **Proxy.** A wrong proxy count would hash Caddy's IP for everyone. A test covers it, and the first deploy checks
  that visitors are greater than 1.

## Owner questions (defaults in bold)
- Q1 Unique visitors per day only, with no "returning visitors" across days? **Yes** (it keeps Level 1 without
  consent).
- Q2 Who sees a customer's history in the portal? **Owner only**.
- Q3 Country from the IP with the free DB-IP Lite file? **Yes**.
- Q4 Retention: raw page views and cart events **90 days**, customer history **12 months**, security log
  **14 days**? **Yes**.
- Q5 What Level 2 is for. **Both:** the customer sees their own "Recently viewed" in the shop, and the owner sees it
  to make offers. The consent text says both.
- Q6 Cookie banner: **decided by the owner 2026-12-27: no banner, technical cookies only (AC10).** The adviser still
  confirms this before go-live (checklist 2).
- Q7 Security log on erase: **null the user and keep the rows until they expire (14 days)**, or delete them at once?

## Legal checklist before go-live (owner + adviser)
1. Privacy policy:
   - the purposes (statistics, Level 2 history, security log), the bases (LI, consent, LI);
   - the LIA summary, retention, the right to object, and withdrawal.
2. Cookie policy: the list of the technical cookies (session, csrftoken, django_language); no analytics cookies, no banner.
3. The adviser confirms that no banner is needed with technical cookies only (AC10).
4. Registro dei trattamenti (art. 30): the three processings.
5. The LIA (`docs/plan-026/lia.md`) signed off.
6. The DB-IP attribution (WP5).
7. No automated decisions about a person (no per-visitor prices).

## Review 1 (architect, adversarial, 2026-12-27): findings and what changed
| # | Severity | Finding | Change in v1.1 |
|---|---|---|---|
| R1-1 | blocker | "Consent-free" mixed ePrivacy and GDPR; the daily hash is pseudonymised, not anonymous | Legal basis split; LI + LIA + right to object |
| R1-2 | blocker | Path, minute timestamp and `ip_key` could link visits to an order | url_name allowlist; no order / account URLs; hour; visitor blanked at rollup |
| R1-3 | major | Level 2 bundled in the cookie-bar Accept; guests see it | Separate unticked switch; a guest Accept is never a consent |
| R1-4 | major | Level 2 purpose did not match the use | Q5; text says what really happens |
| R1-5 | major | A denylist would count HTMX partials; wrong account path | Allowlist + HX rule + `get_language()` |
| R1-6 | major | Layer unclear; a hook from orders is impossible | Own layer under portal / storefront; direct calls from storefront views |
| R1-7 | major | No cart counts; DailyStat lost pages and customer share | `CartEvent`, `DailyTotal`, more DailyStat dimensions |
| R1-8 | major | tick_registry has no "after midnight"; re-run could wipe history | Hourly task, closed days, `RollupDay` marker, salt step on its own |
| R1-9 | major | A salt query per request; midnight race | Per-process memo + ON CONFLICT; exact query budget |
| R1-10 | minor | ATOMIC_REQUESTS "check"; middleware position; staff rule | Stated as fact; placed after AuthenticationMiddleware; role rule |
| R1-11 | minor | Client IP function not named | `get_client_ip` + XFF test |
| R1-12 | major | Security log triggers undefined; erase by IP wrong | Exact triggers; null the user (Q7); never inside the allauth transaction |
| R1-13 | minor | maxminddb not behind an adapter | `integrations/geoip` + Protocol + contract, MMAP once |
| R1-14 | minor | Consent choice migration and privacy section undecided | accounts 00xx; PrivacySection; withdrawal service |
| R1-15 | minor | Cookie attributes, version, old key, history restore | AC10 |
| R1-16 | minor | Missing tests | WP8 list |

Verified against the code before writing: the order-number URLs (`apps/storefront/urls.py`), the interval-only
`tick_registry`, `CACHES` = `DatabaseCache`, and `ATOMIC_REQUESTS` unset.

## Verification
- `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`,
  `uv run python manage.py makemigrations --check --dry-run`.
- `uv run --with pytest-xdist pytest apps -n 6 -p no:randomly -q`.
- e2e (serial, cache cleared per file): new `tests/e2e/test_analytics_ui.py`, `test_spa_nav.py`, `test_mobile_layout.py`.
- ui-verifier at 360 / 390 / 768 / 1280: Visitors, Security log, customer detail, the storefront without the cookie bar,
  the account privacy switch. Lighthouse mobile on `/it/` and a product page: no drop.
- Manual SQL:
  - no raw IP in `analytics_pageview`;
  - `visitor` is blank for closed days;
  - no salt row for a closed day.
