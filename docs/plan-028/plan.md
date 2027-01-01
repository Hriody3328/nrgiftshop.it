# Plan 028 — Portal and storefront on separate hosts
Status: **Release 1 built 2027-01-01** (WP1 to WP5; WP6 go-live and WP7 open) from v1.1 · Created: 2026-12-28 · Requirement: one project, one database, one deploy, but the staff portal lives on portal.nrgiftshop.it and the shop on nrgiftshop.it, with separate logins and cookies

Decision: [D0016](../decisions/0016-portal-and-storefront-hosts.md) · Rules: D0006, D0008, D0009, D0010, D0011, D0012 · Depends on: plan-027 (built first) · Goes live with: plan-015
Not built. Review 1 (independent, adversarial, 2026-12-28): 3 blockers, 11 majors, 11 minors, all written into this text; the list is in "Review 1" at the end. Verdict: build-ready after these changes, no redesign. Money (D0006): no path found that confirms an order or records PayPal money without a verified capture.

## As built (2027-01-01): this section wins over the text below
Owner: "one project, but no linkup between storefront and portal; after logout the portal shows its login page; they must work like separate projects, the portal goes on the portal. subdomain".

- **No redirect between the sites at all.** AC4 and the route table: a shop page on the portal host is a 404 (not a 302). So no token can reach a log through a redirect (AC17), and the `Location` log filter was not needed.
- **No link from the portal to the shop:** "View site", "View in shop", "Open on the site" and "Are you a customer?" are removed; there is no `shop_href`. Only the pay link / QR code and customer mails use `shop_url()`. Staff mails name the portal in the footer.
- **Wrong-site password (AC6):** the password is swapped for a random one before it is checked, so the normal wrong-password path runs (same hashes, limit and message).
- **Reset key on the wrong site (AC18):** the "invalid link" page (`ResetTokenGenerator.check_token`).
- **Limits** (failed logins, reset requests) are counted per site, never by the raw Host header. Ports are ignored when the host is compared.
- **Dev is split by default:** `http://localhost:8000` and `http://portal.localhost:8000`; with DEBUG every other allowed host shows the shop.
- **One shared address (`PORTAL_URL` empty):** a staff logout ends at the staff login, and the portal has its own 404 / 403 / 500 / CSRF pages there too (a wanted change of AC1).
- **Not built:** landing by privilege (wait for plan-027; today everybody lands on Home).
- Runbook: [docs/ops/domains.md](../ops/domains.md). Tests: `tests/hosts/`, `tests/e2e/test_two_hosts_ui.py`.

## Goal and acceptance criteria

Two faces, one process. "Split mode" = `PORTAL_URL` is set. "Single mode" = it is empty (today's behaviour).

**Release 1**

| # | Criterion (each has a test) |
|---|---|
| AC1 | With `PORTAL_URL` empty, every page, redirect, mail link and cookie is as today. The existing test suite passes with no edited expectation. |
| AC2 | Split mode, portal host: `/` leads an anonymous visitor to the staff login. After login the user lands on Home, or on the first page their privileges allow. |
| AC3 | Split mode, shop host: `/portal/...`, `/accounts/2fa/...` and the admin answer 404 for everyone, for GET and POST. |
| AC4 | Split mode, portal host: shop pages, payment endpoints and webhooks are not served. GET of a language-prefixed page redirects to the same page on the shop; anything else is 404. |
| AC5 | A customer can never be signed in on the portal host, and an owner or staff user can never be signed in on the shop host: not by password, not by Google, not by copying the session cookie by hand. |
| AC6 | A wrong-host password gives the same message as a wrong password, counts against the login limit, and costs the same number of password hashes (no timing signal). |
| AC7 | No cookie has a `Domain`. In production the session cookie is `__Host-sessionid`, so one host cannot set it for the other. |
| AC8 | A POST with a shop `Origin` is refused by the portal, and the reverse. |
| AC9 | Pay links and QR codes made in the portal always point to the shop host. |
| AC10 | Mail and Telegram links: staff links open the portal host, customer links open the shop host. |
| AC11 | PayPal and Sendcloud webhooks work on the shop host with no redirect. |
| AC12 | A host that is neither the shop nor the portal is never served a page: 400 when not in `ALLOWED_HOSTS`, otherwise 404 (health checks excepted). |
| AC13 | Every page and every guard answer (404, redirect) on the portal host carries `X-Robots-Tag: noindex, nofollow`. |
| AC14 | Production refuses to start with a wrong pair of URLs (see Settings). |
| AC15 | Changed pages work at 360 / 390 / 768 / 1280 px, with no horizontal scroll and no console errors. |
| AC16 | Until WP7, turning split mode off again is one setting and `$C up -d`, with no data change. After WP7 a rollback needs a code revert. |
| AC17 | No pay or tracking token appears in an access log or a `Referer` because of a cross-host redirect. |
| AC18 | A password-reset link opened on the wrong host for its account never ends at a login that cannot work: it goes to the right host, or shows the normal "invalid link" page. |

**Later (after the first release):** L1 portal IP restriction, L2 trusted devices, L3 storefront request guard, L4 optional: drop the `/portal/` prefix, L5 optional: two processes. They have their own sections below.

## Approach (and rejected alternative)

**Chosen: one URL table, one host guard.** All routes stay in `config/urls.py`. A small middleware works out which face the request's host is and decides by path: serve, 404 or redirect. It also refuses the wrong kind of account. The host is the only switch.

Why not two URL modules: Django uses `request.urlconf` for `reverse()` as well as for routing. The portal builds storefront links and renders storefront templates in its previews, and the 404 page extends the storefront base. All of these would fail with `NoReverseMatch` and need special handling. The guard gives the same result to the visitor and touches far less code.

| Rejected | Why |
|---|---|
| Two URL modules chosen by host | See above. |
| Two containers now | Two health checks and two sets of workers, and the same host-aware links are still needed. The guard already supports it later (L5). |
| Two Django projects | Shared models, services and templates would have to be packaged. |
| Split only in Caddy (path rules) | No server-side rule on which account may be signed in where, and mail links and QR codes stay wrong. |
| One cookie for `.nrgiftshop.it` | The opposite of the requirement. |

**Order of work:** after plan-027 (it rewrites portal access checks), before or together with plan-015 (the domain). Best case: the domain goes live already split, so no public `nrgiftshop.it/portal/` link ever exists.

### `/portal/` stays in the address (Release 1)
The owner's picture is "open portal.nrgiftshop.it and see the login". That works: the root redirects. After login the address reads `portal.nrgiftshop.it/portal/orders/`. The doubled word is ugly but harmless. Removing it touches about 27 menu paths, several scripts and 88 test files, right after plan-027 has frozen the same routes. It is L4, optional.

### Host resolver
File: `apps/core/hosts.py` (pure functions, reads settings only).

    class Face(StrEnum): SINGLE, SHOP, PORTAL, NONE
    def split_enabled() -> bool
    def face_of(host: str) -> Face        # host as returned by request.get_host()
    def shop_url(path: str = "/") -> str  # always absolute, on SITE_URL
    def portal_url(path: str = "/") -> str  # absolute; on SITE_URL in single mode
    def shop_href(path: str) -> str       # for links in portal pages: absolute in split mode, unchanged in single mode

File: `apps/core/host_paths.py`: the path table and one pure function.

    def decide(face: Face, method: str, path: str) -> Decision   # allow | not_found | redirect(target)

Rules of the resolver:
- **Comparison:** lower case, one trailing dot removed, default ports (80 / 443) removed. Other ports count, so `portal.localhost:8000` and `localhost:8000` are two hosts.
- **Unknown host:** `get_host()` refuses anything outside `ALLOWED_HOSTS` (400). A host that is allowed but is neither face is `NONE`: only `/healthz` and `/healthz/live` answer, the rest is 404.
- **IP address as host:** no special case. In split mode an IP is `NONE` or 400. In single mode it works as today.
- **`X-Forwarded-Host`:** ignored (`USE_X_FORWARDED_HOST` stays off). The edge and app Caddy pass the original `Host` on.
- **Container health check:** `docker/healthcheck.py` sends the first `ALLOWED_HOSTS` entry. Health paths answer on every allowed host, so it needs no change.

### Host guard
File: `apps/accounts/host_middleware.py`, `HostGuardMiddleware`. It lives in `accounts` because it needs the account kind; `core` may not import `accounts`.

Position in `MIDDLEWARE`: directly after `allauth.account.middleware.AccountMiddleware`, before `PortalLanguageMiddleware`. The 404 page needs `request.user`, and allauth's context must be open.

Steps:
1. Set `request.face`. Single mode: stop here. Readers never touch the attribute directly: `apps/core/hosts.face(request)` returns `SINGLE` when it is missing (tests build requests without middleware).
2. Apply `decide()`. The guard **returns** the answer itself; it does not raise:
   - a refusal is a rendered 404 response (portal face: portal layout, under `translation.override("en")`; shop face: the shop 404), also when `DEBUG` is on;
   - before refusing or redirecting it sets `request.urlconf` to an empty URL module (`config/urls_none.py`), so the outer `LocaleMiddleware` and `CommonMiddleware` add no language or slash redirect on top (`/cart/` or `/portal` on the wrong host would otherwise answer 301 / 302). `reverse()` is not affected: Django applies `request.urlconf` only when it resolves the request;
   - a cross-host redirect carries `Cache-Control: no-store` and `Referrer-Policy: no-referrer`; its target is built from `request.get_full_path()` and the settings, never from the request host. A boosted (htmx) request gets `HX-Redirect` instead of a 302, because the browser cannot follow a cross-origin redirect inside an XHR.
3. **Account kind rule.** Portal face: a signed-in user must be owner or staff. Shop face: must be a customer. Otherwise call Django's `logout(request)`: the session is deleted and the request continues as anonymous. The rule reads the user row, so it needs no marker in the session. The rule itself is ONE pure function, `apps/accounts/host_rules.py: kind_allowed(user, face) -> bool` (D0008: the middleware holds no rule); the guard, `authenticate`, `login`, reset sending, the reset-key page and `_reset_url` all call it. A guard logout writes a log line with a reason code and the user id (it runs before the audit middleware).
4. Portal face: add `X-Robots-Tag` to everything, including the answers of step 2.

`decide()` matches prefixes exactly and case-sensitively, as Django does (`/PORTAL/`, `/portal` without the slash and `//portal/` are not the portal). No portal GET changes state: the Origin check protects only unsafe methods, and the two hosts are "same site" for browsers.

The portal table is an **allow-list** (unknown path = 404). The shop table is a **deny-list** of portal-only paths, because the shop also serves 404 pages, language redirects and later `robots.txt` / `sitemap.xml`. A test requires every top-level pattern of `config/urls.py` to be classified, so a new group cannot appear on a host by accident.

### Settings

| Setting | Default | Meaning |
|---|---|---|
| `SITE_URL` | as today | The shop. In split mode its host is the shop host. |
| `PORTAL_URL` (new) | `""` | The portal, for example `https://portal.nrgiftshop.it`. Empty = single mode. |

In `config/settings/prod.py`, when `PORTAL_URL` is set, start-up is refused unless:
- it starts with `https://` and has no path, query or user part;
- its host differs from the `SITE_URL` host;
- both hosts are in `ALLOWED_HOSTS`, written out (no `*`, no leading-dot entry).

Then: `SESSION_COOKIE_NAME = "__Host-sessionid"` and `CSRF_TRUSTED_ORIGINS = []`. If the env sets a trusted origin in split mode, start-up is refused: same-host posts need none.

`config/settings/dev.py`: add the `PORTAL_URL` host to `ALLOWED_HOSTS` when it is set.

Example files: `.env.example` gets `PORTAL_URL=` (a test requires every env key there; tools here may not read that file, so the owner may have to add the line). `docker/prod.env.example` gets:

    # Split hosts (plan-028). Empty = portal and shop on one address.
    # SITE_URL=https://nrgiftshop.it
    # PORTAL_URL=https://portal.nrgiftshop.it
    # ALLOWED_HOSTS=nrgiftshop.it,portal.nrgiftshop.it
    PORTAL_DOMAIN=portal.nrgiftshop.it

**How long does single mode stay?** Keep it in the code for dev, tests and CI. Cost: one early exit in the guard and a branch in about six places. The new split tests cover the other mode. In **production** it is allowed only until the split has been stable for two weeks; then WP7 makes `PORTAL_URL` required, so a lost env line cannot silently merge the two faces.

### Links across hosts

| File | Today | After |
|---|---|---|
| `apps/orders/emails.py:57,65` customer order / account links | `SITE_URL` | `shop_url()` |
| `apps/orders/emails.py:71,76` `portal_order_url`, `portal_return_url` | `SITE_URL` + `/portal/...` | `portal_url()` |
| `apps/accounts/services.py:525` `_reset_url` (invite, reactivated, owner-sent reset) | `SITE_URL` | by account kind: owner / staff `portal_url()`, customer `shop_url()` |
| `apps/accounts/services.py:535,547`, `customer_services.py:374`, `privacy_services.py:148`, `apps/notify/rendering.py:22` (mail footers) | `SITE_URL` | unchanged: the footer names the shop, for staff too |
| `apps/accounts/forms.py:104` Google hint | `SITE_URL` + shop login | `shop_url()` |
| Self-service reset mail (allauth) | request host | unchanged: each host mails only its own kind of account, so the request host is right |
| `apps/content/page_html.py:218`, `presenter.py:81`, `services/banners.py:99` ("this site" test) | `SITE_URL` host | unchanged: content links are shop links |
| `apps/portal/payments/views.py:356` `pay_url` (counter QR, collect link, delivery card) | request host | split mode: `shop_url()`; single mode: request host as today (phone tests on a LAN address) |
| `apps/portal/content/views_pages.py:253` "Open on the site" | relative | `shop_href()` |
| `apps/portal/content/views_pages.py:175-201` link targets of the page editor | relative | **unchanged: stored in page content, must stay relative** |
| `apps/portal/marketing/views_offers.py:170` offer link | relative | `shop_href()` |
| `templates/portal/partials/profile_menu.html:23`, `bottom_bar.html:65` "View site" | `/` | `shop_href` tag (`apps/core/templatetags/core_tags.py`) |
| `templates/account/login.html:41` "Are you a customer?" | relative | `shop_href` |
| `templates/portal/base.html:52,63` logo on the login page | `/` | unchanged: on the portal host `/` leads back to the login |
| `templates/storefront/partials/header.html:28`, `mobile_menu.html:27` staff link | `/portal/` | unchanged: shown only to a signed-in staff user, who cannot exist on the shop in split mode |
| `apps/storefront/templatetags/storefront_tags.py:38,43` hreflang | request host | unchanged: shop pages exist only on the shop host. plan-015's canonical and sitemap use `shop_url()` |

Links from the portal to the shop open in a new tab with `rel="noopener"` and are never boosted (`hx-boost="false"`, D0011).

### Cookies and sessions

- **Separate by browser rule:** no `Domain` on any cookie, so each host has its own session, CSRF, language and message cookies.
- **Same names on both hosts.** Different names per host would need our own session and CSRF middleware and add no safety. In production the session cookie is `__Host-sessionid`: browsers accept it only without `Domain` and only over HTTPS. A script on the shop therefore cannot plant a session cookie for the portal. Dev keeps `sessionid`.
- **`csrftoken` keeps its name** (`static/portal/htmx-setup.js` reads it). The shop could plant one, but Django's Origin check still refuses the post.
- **`SameSite=Lax` does not separate the two hosts.** Both belong to `nrgiftshop.it`, so browsers treat them as the same site. The CSRF token and the Origin check protect the portal here, which is why `CSRF_TRUSTED_ORIGINS` is empty.
- **Server-side refusal:** the account kind rule. A stolen cookie replayed on the other host ends that session.
- **Switch-over:** everybody signs in again once, because the address and the cookie name change. Anonymous carts on the old address are lost. This is one more reason to split at go-live and not later.

### Auth split

- **Login by kind.** `ClosedAccountAdapter.authenticate()` returns no user when the account kind does not match the face. Message and limits are those of a wrong password. On a mismatch it (a) runs one dummy password hash, so a correct wrong-host password costs the same two hashes as a wrong password (two auth backends are configured; without this the faster answer would reveal a correct staff password on the public shop login), and (b) calls `self.pre_authenticate(request, **credentials)` again, because allauth has already given the failure count back. A test counts hasher calls.
- **Belt and braces.** `ClosedAccountAdapter.login()` refuses the same mismatch for any other sign-in path by raising `ImmediateHttpResponse` to the login page (a role change between password and 2FA lands here). Google already refuses staff accounts (`apps/accounts/social.py`) and exists only on the shop host.
- **Password reset.** `ResetPasswordForm._save` sends nothing when the account kind does not belong to the host. The screen and the timing stay the same, and a reason code without an address is logged. The reset-key page (`/accounts/password/reset/key/...`) checks the account of the key too: on the wrong host it redirects to the same path on the right host (no-store, no-referrer, key never logged). Old customer reset links that the old-IP block sends to the portal are covered by this (AC18).
- **`next` after login** is limited to the current host (the adapter refuses a sibling-host `next`; allauth alone accepts every `ALLOWED_HOSTS` entry).
- **Login limit keys:** the per-account failure key contains the request host, so it is separate per host; the per-IP limit is shared. Harmless with the dummy hash above.
- **`LOGIN_URL`** stays `account_login`. On the shop the guard sends GET `/accounts/login/` to `storefront:login` in the active language and keeps the query string; POST is 404.
- **`LOGIN_REDIRECT_URL`** (`/portal/`) and the logout target (`/`) stay. On the portal `/` leads to the login, on the shop to the home page.
- **Google redirect URI:** unchanged, `https://nrgiftshop.it/accounts/google/login/callback/`. None for the portal.
- **2FA:** TOTP and recovery codes are not tied to a host, so existing codes keep working.
- **Admin:** portal host only, still at `ADMIN_URL`.
- **Language and layout:** on the portal host auth pages are always English in the portal layout; on the shop host always the storefront layout. `PortalLanguageMiddleware` and `auth_layout` read `request.face` first and keep today's path rules in single mode.

Note on today's behaviour (found while planning): the shop login page is allauth's password login in the shop layout, so today a staff password works on the shop login and a customer password works on the staff login. Split mode refuses both.

### Landing after login by privilege

File: `apps/portal/landing.py`, `landing_path(user) -> str`. It asks only one public question: which menu items does this user see.

1. Owner: Home.
2. The user sees Orders: Home (the Home cards are mostly about orders).
3. Otherwise: the first visible menu item with a real page, in menu order; Telegram settings are skipped.
4. Nothing found: Home.

The landing applies **only right after login**: `LOGIN_REDIRECT_URL` becomes `/portal/?start=1`, and `PortalHomeView` redirects to `landing_path(user)` only with that marker. A plain `/portal/` always shows Home, so the "Home" menu item works for every role (plan-027: any portal user may open Home). No new route and no new setting. With today's owner and staff roles the answer is always Home, so nothing changes. With plan-027 the function calls `groups_for(user)`; before plan-027 it would be `groups_for(user.role)`. That one line is the only contact point. An explicit `?next=` still wins.

### Static, media, previews, CSP

- Caddy serves `/static/*` and `/media/*` (public files) on **both** hosts from the same folders. Addresses stay relative.
- Rejected: absolute shop addresses in the portal. They would need CSP exceptions, CORS for fonts, and changes to the previews.
- Banner and page previews are `srcdoc` frames with relative addresses, so they work unchanged.
- CSP stays `'self'` on both hosts, with no shop entry on the portal. `X-Frame-Options: DENY` and the report viewer's same-origin exception stay.
- Private files stay under `/portal/media/`, so only on the portal host.
- Robots: header only. No `robots.txt` on the portal, because blocking crawlers there would hide the noindex header from them.

### Caddy, DNS, certificates

- DNS: `A` records for `nrgiftshop.it`, `www` and `portal` to 173.249.14.4. Add `AAAA` only if the server really answers on IPv6.
- Edge (`/srv/edge/sites/nrgift.caddy`): normal certificates, one block for both names.

      nrgiftshop.it, portal.nrgiftshop.it {
          reverse_proxy nrgift-app:80
      }
      www.nrgiftshop.it {
          redir https://nrgiftshop.it{uri} permanent
      }

- Old address, for the transition only (keeps its short-lived certificate block):

      https://173.249.14.4 {
          tls { issuer acme { profile shortlived } }
          @staff path /portal /portal/* /accounts/* /nr-control/*
          redir @staff https://portal.nrgiftshop.it{uri} 302
          redir https://nrgiftshop.it{uri} 302
      }

  Use the real `ADMIN_URL` if it differs, on the server only. Old invite links live under `/accounts/` and so reach the portal.
- `docker/app.caddy` routes by path and serves any host, but its **access-log filter changes**: today it strips the query from the request URI and deletes `Set-Cookie`, yet keeps the response `Location`. A cross-host redirect of a pay (`?p=`) or tracking (`?t=`) link would write the token to the log for 14 days. WP4 adds `resp_headers>Location delete` to the filter, and a check greps the log after a test redirect (AC17).
- `www.nrgiftshop.it` is answered by the edge redirect only; it is NOT in `ALLOWED_HOSTS` and not proxied (this replaces `docs/ops/deploy.md:94-98`).
- Before adding an `AAAA` record: check the client IP the app logs over IPv6. If Docker has no IPv6 network, every visitor may appear as the gateway, which merges all rate-limit buckets and defeats L1.
- `docker/Caddyfile` (own-HTTPS mode, not used on the VPS) gets the portal name.
- HSTS already covers subdomains with `preload`. Every subdomain of nrgiftshop.it must then work over HTTPS. Check for mail or panel subdomains before go-live.

### Rollout

| Step | Action | Check | Undo |
|---|---|---|---|
| 1 | Deploy the code with `PORTAL_URL` empty | Preview works as before | Redeploy the old code |
| 2 | Set the DNS records | All names resolve from outside | — |
| 3 | Add the domain blocks at the edge, reload | Certificates issued; the app answers 400 (hosts not allowed yet) | Restore the old site file |
| 4 | With no counter QR open: first turn the old IP block at the edge into redirects, then back up `.env`; set `SITE_URL`, `PORTAL_URL`, `ALLOWED_HOSTS`; remove `CSRF_TRUSTED_ORIGINS`; `$C up -d` | Smoke list under Verification; old links arrive | See below |
| 5 | **Edit the URL** of the existing PayPal webhook (keeps its id) and of the Sendcloud webhook; set the Google redirect URI on `https://nrgiftshop.it/...`; run `paypal_check` (in split mode it requires exactly `shop_url(WEBHOOK_PATH)`, not just the path) | Test event received | Old URL |
| 6 | After 30 days: the IP block answers 404. After two stable weeks: WP7 | — | — |

The old IP leaves `ALLOWED_HOSTS` in step 4, so the edge redirect must be in place first; otherwise old links, reset links and webhooks answer 400. A payment page opened on the old address before the switch cannot capture after it (no money is taken; the customer sees an error and reloads). Old tracking links in customer mails stop working when the IP block ends. PayPal is not configured on the VPS today, so the webhook risk is low if the switch happens before the live keys go in.

**Rollback of step 4 (until WP7):** empty `PORTAL_URL`, keep both hosts in `ALLOWED_HOSTS`, `$C up -d` (`restart` does not re-read the env file). Both addresses then serve everything as in single mode, and everyone signs in once more. No data changes.

## Work packages (non-overlapping files)

WP1 first. WP2 and WP3 can run in parallel. WP4 can start any time. WP5 runs after WP1 to WP3.

**WP1 Host core and guard** · depends on: plan-027 merged
- New: `apps/core/hosts.py`, `apps/core/host_paths.py`, `apps/accounts/host_rules.py`, `apps/accounts/host_middleware.py`, `config/urls_none.py`, `apps/core/tests/test_hosts.py`, `apps/core/tests/test_host_paths.py`, `apps/accounts/tests/test_host_guard.py`
- Changed: `config/settings/base.py` (`PORTAL_URL`, `MIDDLEWARE`, `LOGIN_REDIRECT_URL`), `config/settings/prod.py`, `config/settings/dev.py`, `config/settings/test.py` (`PORTAL_URL = ""`, so a developer's `.env` can never switch the suite to split mode), `apps/core/templatetags/core_tags.py` (`shop_href`), `apps/accounts/tests/test_accounts.py` (add prod-settings tests only), `.env.example`, `docker/prod.env.example`, `pyproject.toml` (mypy file list)
- Checks: new tests; the full suite in single mode.

**WP2 Auth split** · depends on: WP1
- Changed: `apps/accounts/adapters.py`, `forms.py`, `middleware.py`, `context_processors.py`, `services.py` (`_reset_url` only), `templates/account/login.html` (customer link), `templates/404.html` (portal layout on the portal face), `templates/403.html` (shop look on the shop face: today it always has the portal layout), the reset-key view hook (AC18)
- New: `apps/accounts/tests/test_split_login.py`, `test_split_reset.py`
- Checks: new tests; existing login, reset, reauthentication, session and Google tests unchanged.

**WP3 Links and landing** · depends on: WP1
- New: `apps/portal/landing.py`, `apps/portal/tests/test_landing.py`, `apps/portal/tests/test_split_links.py`
- Changed: `apps/portal/views.py` (`PortalHomeView`), `apps/portal/payments/views.py` (`pay_url`), `apps/portal/content/views_pages.py` (`site_url` only), `apps/portal/marketing/views_offers.py`, `apps/orders/emails.py`, `templates/portal/partials/{profile_menu,bottom_bar}.html`, `templates/portal/offers/detail.html`, `templates/portal/pages/form.html`
- Checks: new tests; counter QR, alert link, offer and page tests unchanged.

**WP4 Server files, CI, docs** · no code dependency
- New: `deploy/edge/sites/nrgift-domain.caddy.example` (not loaded: the edge imports `*.caddy`), `docs/ops/domains.md` (rollout and rollback)
- Changed: `docker/app.caddy` (log filter: `Location`), `apps/payments/management/commands/paypal_check.py` + its test (exact webhook host in split mode), `docker/Caddyfile`, `docker/compose.prod.yml` (`PORTAL_DOMAIN` for the caddy service), `.github/workflows/ci.yml`, `docs/ops/{deploy,paypal,sendcloud,google-oauth}.md`; `docs/plan-026/plan.md` (our own domain means both hosts; portal traffic is not counted; its middleware sits outside the guard, so it must read the face and skip refused requests)
- Checks: `caddy validate` on every Caddy file, `docker compose config -q`.

**WP5 Proof** · depends on: WP1 to WP3
- New: `tests/hosts/{__init__,conftest,test_route_matrix,test_cookie_isolation,test_mail_links}.py`, `tests/e2e/test_two_hosts_ui.py`
- Changed: `tests/e2e/conftest.py` (an `E2E_PORTAL_URL` fixture; `make_page` signs the owner in on the portal URL when it is set). The e2e suite runs twice, against a single-mode and a split-mode server; the release checklist fails when the split file was skipped.
- Then: reviewer, security-auditor, adversarial architect, ui-verifier. At most two fix rounds.

**WP6 Go-live switch** (with plan-015, only on the owner's word): rollout steps 1 to 6. No code.

**WP7 Tighten** (two stable weeks later): `PORTAL_URL` becomes required in `prod.py`; update `PROD_ENV` in `test_accounts.py`, the production env of `apps/fulfilment/tests/test_checks.py`, the CI env (also the backup job, which starts production settings) and the runbook.

Size: about 20 production files change, most by a few lines. No migration.

## Data / migrations

None. Same tables, same session table. Old session rows expire by themselves. L1 and L2 will add tables.

## API contract (endpoints, request/response) — if any

No new endpoint. Which host serves what:

| URL group | Single mode | Shop host | Portal host |
|---|---|---|---|
| `/` | language redirect | language redirect | 302 `/portal/` |
| `/it/...`, `/en/...` | yes | yes | GET / HEAD: 302 to the same address on the shop; other methods 404 |
| `/portal/...` (with `/portal/media/`, `/portal/telegram/`) | yes | 404 | yes |
| `/accounts/login/` | yes | GET / HEAD: 302 to the shop login; POST 404 | yes |
| `/accounts/2fa/...` | yes | 404 | yes |
| `/accounts/logout/`, `/accounts/password/...`, `/accounts/reauthenticate/`, `/accounts/inactive/` | yes | yes (customers) | yes (staff) |
| `/accounts/google/...`, `/accounts/3rdparty/...` | yes | yes | 404 |
| Closed allauth routes (signup, email, social) | 404 | 404 | 404 |
| `/payments/...` (PayPal create, capture, webhook) | yes | yes | 404 |
| `/fulfilment/...` (Sendcloud webhook) | yes | yes | 404 |
| `/i18n/setlang/` | yes | yes | 404 (the portal is English only) |
| `ADMIN_URL` | yes | 404 | yes |
| `/healthz` | yes | yes | yes |
| `/healthz/live` | Django only (Caddy: 404) | same | same |
| `/static/`, `/media/` | Caddy | Caddy | Caddy (dev: Django) |
| Anything else | Django | Django | 404 |

- Redirects between hosts use 302 with a target built from the settings, never from the request host.
- The 404 for `/portal/` on the shop is the normal shop 404 page. It does not name the portal.

## UI (pages, states) — if any

| Page | Change | States | Phone (360 px) |
|---|---|---|---|
| Staff login (portal host) | None in the form. "Are you a customer?" opens the shop. | empty; wrong password (also for a customer account); too many attempts; 2FA step | As today: one card, full width, targets ≥ 44 px |
| Landing | Home, or the first allowed page | as those pages | as those pages |
| "View site" in the profile menu and the phone "More" sheet | Opens the shop in a new tab | — | The row stays ≥ 44 px |
| 404 on the portal host | Portal look, English, "Back to the portal" | signed in: with menu; signed out: card | Text and one full-width button |
| 404 on the shop host | None | — | — |
| Shop header and mobile menu | No staff link in split mode, since no staff user is signed in there | — | — |
| Collect / counter QR | Looks the same; the code points to the shop | as today | as today |

No separate "wrong host" page: a redirect or the 404 page covers every case.

## Risks

| Risk | Mitigation |
|---|---|
| A new URL group appears on the wrong host | Portal allow-list; test that every top-level pattern is classified |
| A portal link stays relative and points at the portal host | The guard sends shop pages to the shop (a plain click by 302, a boosted click by `HX-Redirect`); `test_split_links` checks the known links |
| The shop sets a `csrftoken` cookie for the whole domain ("cookie tossing") | It cannot forge a post (Origin check), but could make real portal posts fail. `static/portal/htmx-setup.js` reads the token from `<meta name="csrf-token">` instead of the cookie (WP2) |
| **Pay link on the portal host (money)** | `pay_url` uses the shop; a test asserts the host inside the QR and the link. A missed case still reaches the shop by redirect with its token. No payment rule changes (D0006): create, capture and webhook run only on the shop host. |
| Webhooks stop at switch-over | Rollout step 5, before the checkout opens. Webhooks are never redirected. Existing PayPal reconcile is the safety net. |
| The shop is attacked and used against the portal | Separate sessions, `__Host-` cookie, no trusted origins, no CORS. Both hosts share process and database: this split does **not** protect against a break-in on the server itself. |
| Staff can no longer browse the shop while signed in | Intended. They browse as guests. The own-order rule also matches the email, so an order placed with their own address is still caught; with another address it is not, as today when signed out. |
| Split-only bugs hidden, because most tests run in single mode | Route matrix, cookie, mail and e2e tests in split mode; rehearsal on `portal.localhost` |
| `PORTAL_URL` lost in production | Until WP7 the site would merge back; WP7 makes it required |
| Password managers do not offer the old login | Tell the staff once; the reset link works |
| `portal.nrgiftshop.it` can be found | Certificate logs are public. The name is not a protection: login, 2FA and later L1 / L2 are. |
| Extra work per request | String comparison only; the user row is already loaded on each request by `SessionPolicyMiddleware`. No new query. |
| Conflicts with plan-027 (settings, middleware, `views.py`, `services.py`, compose) | Build strictly after it. If its parity harness is still used, landing and routes are unchanged in single mode. |

### L1 (later) — Portal IP restriction
- **Goal:** the portal opens only from places the owner allows.
- **Sketch:** table `PortalNetwork` (address or range, label, active, added by, expiry). Service and selector in `apps/accounts/portal_access_services.py` and `portal_access_selectors.py`; owner page under Settings; a second middleware after the host guard. A refused visitor gets a plain 403 before the login form. Refusals are logged and the owner is alerted, with a limit on alerts.
- **Django, not Caddy:** the owner must be able to change it without server access, and Caddy cannot know the user. Caddy stays an emergency brake (`remote_ip` on the portal block).
- **Mobile staff:** phone networks change address and share it between many people. IP rules alone would lock out deliveries. Recommended rule: **allowed network OR trusted device (L2)**. Build L1 and L2 together.
- **Lock-out recovery:** the owner cannot save a list that excludes their current address without confirming; a management command over SSH switches the check off; every change is logged.
- **Open questions:** does the shop have a fixed IP? Does the owner work from abroad? Do roles differ?
- **Release 1 prepares:** `request.face`; one trusted client IP (`ALLAUTH_TRUSTED_PROXY_COUNT`); one place in the middleware order.
- **Before L1 is built:** `docker/Caddyfile.edge` trusts all private ranges, so another app container on the shared `edge` network could forge the client IP and `X-Forwarded-Proto`. Trust only the edge proxy's address first.

### L2 (later) — Trusted devices
- **Goal:** a stolen password is not enough on an unknown phone or PC.
- **Sketch:** table `TrustedDevice` (user, token hash, label, approved by / at, last seen, revoked at). After a correct password on a new device the user sees "Waiting for approval", and the owner gets a Telegram alert and approves in the portal. Approval sets a long random cookie `__Host-nr_device`; only its hash is stored.
- **With 2FA:** 2FA proves the person, the device proves the machine; one does not replace the other. The owner approves their own new device with 2FA, so the owner needs 2FA before this is switched on.
- **Lost device:** revoke in the portal; its session ends on the next request. An owner who lost everything uses a recovery code or the SSH command.
- **Limits:** a cookie identifies a browser, not hardware, and can be copied by malware on the device.
- **Open questions:** how many devices per person; does approval expire; may a delegate approve?
- **Release 1 prepares:** the portal login exists on one host only; `__Host-` cookies; sessions tied to the account kind.

### L3 (later) — Storefront request guard
- **Goal:** odd and bad requests cost little and never disturb real customers.
- **What counts as bad:** unknown host; probe paths (`/wp-admin`, `/.env`, `/.git`, `*.php`); broken encoding or null bytes; very long address or query; wrong method; unexpected content type; oversized body; many 404 / 403 / 400 answers from one address in a short time.

| Layer | Does |
|---|---|
| Edge / app Caddy | Unknown host names, known probe paths (404 without Django), body size (2 MB exists), header and read timeouts |
| Django guard (`apps/storefront/request_guard.py`, rules as pure functions) | Query length, method, content type, a counter of **bad** requests per address on `apps/core/ratelimit.py`; above the limit 429 for some minutes |
| Existing limits | Cart, checkout, contact, coupon, payment limits stay as they are |

- **Count only bad requests.** The limiter writes one database row per hit; counting every page view would be a load problem of its own.
- **Never blocked:** `/payments/paypal/webhook/`, `/fulfilment/sendcloud/webhook/`, `/healthz`. PayPal create and capture keep only their own limits. Signed-in customers are not blocked by address, because many phones share one IP; the first answer is always a temporary 429.
- **Manual block list:** `BlockedAddress` with a reason and a mandatory expiry; the owner adds and removes.
- **Owner's view:** one page with counts by reason and address, on top of plan-026's security log. No second log of raw IPs; the retention is plan-026's 14 days.
- **Start in watch-only mode** for two weeks, then switch on.
- **Limits:** this does not stop a large attack; that needs the hosting provider or a CDN in front (which changes how the client IP is read). Caddy's standard build has no rate limiter.
- **Open questions:** the numbers (from watch-only data); is a CDN acceptable for privacy?
- **Release 1 prepares:** face and path table in `host_paths.py`; unknown hosts already refused.

### L4 (optional) — Drop the `/portal/` prefix
- **Goal:** `portal.nrgiftshop.it/orders/`.
- **Sketch:** first replace every literal `/portal/` by `reverse()` or a base path, then mount the portal at the root on its host, with redirects from the old paths.
- **Problem:** this needs different URL tables per host, so the cross-host `reverse()` problem comes back.
- **Open question:** is a shorter address worth touching 27 menu paths, the scripts and 88 test files? Recommendation: no.
- **Release 1 prepares:** staff links go through `portal_url()`.

### L5 (optional) — Two processes
- **Goal:** heavy shop traffic cannot slow the portal, and each side restarts alone.
- **Sketch:** a second `web` service from the same image; Caddy routes by host. Only one runs `migrate`. Each could get its own `ALLOWED_HOSTS`, but the start-up check that both hosts are listed must then be relaxed.
- **Open question:** is there a measured load problem?
- **Release 1 prepares:** no in-process state is shared between the faces.

## Verification (exact commands, UI checks)

    python manage.py check
    python manage.py makemigrations --check --dry-run      # must find nothing
    ruff check . && ruff format --check .
    mypy
    lint-imports
    pytest -q apps/core/tests/test_hosts.py apps/core/tests/test_host_paths.py apps/accounts/tests/test_host_guard.py
    pytest -q apps/accounts apps/portal/tests/test_landing.py apps/portal/tests/test_split_links.py tests/hosts
    pytest -q -n 6                                         # full suite, single mode

**Tests**
- **Unit:** `face_of` (case, ports, trailing dot, IP, unknown); `decide` for every group, face and method; production settings (missing host, same host, http, path in the URL, trusted origin set).
- **Route matrix:** walks the top-level patterns and requests one path of each on both hosts and on an allowed third host, for anonymous, customer, staff and owner.
- **Sessions:** a customer session replayed on the portal and a staff session on the shop are ended; no `Domain` on any cookie; foreign-Origin POST gives 403.
- **Auth:** right password on the wrong host equals a wrong password in message and count; Google URLs 404 on the portal; reset for the wrong kind sends nothing with the same screen; reauthentication and its replay work on both hosts; `next` pointing to a foreign host is ignored.
- **Links:** invite, reset, order, return, tracking and alert links; QR and collect link; page and offer links; stored page links stay relative.
- **Webhooks:** both answer on the shop host without a redirect and give 404 on the portal host.
- **Landing:** owner, today's staff, and users who see only stock, only catalogue, or nothing.

**The 88 existing `/portal/` test files** run in single mode, unchanged. Split tests use a `two_hosts` fixture in `tests/hosts/conftest.py` (`SITE_URL=http://shop.test`, `PORTAL_URL=http://portal.test`, matching `ALLOWED_HOSTS`) and send `HTTP_HOST`.

**CI:** a second `check --deploy` run with both URLs, and Caddy validation of the domain example. CI is red today for configuration reasons outside this plan, so the gates also run locally.

**e2e in split mode** (dev server started with `PORTAL_URL=http://portal.localhost:8000`):

    E2E_BASE_URL=http://localhost:8000 E2E_PORTAL_URL=http://portal.localhost:8000 pytest tests/e2e/test_two_hosts_ui.py -m mobile

**ui-verifier** (360 / 390 / 768 / 1280):

| URL | Flow | Expected |
|---|---|---|
| `http://portal.localhost:8000/` | open, sign in as owner | login page, then Home; no console errors |
| same | sign in as staff, click three menu items | no browser reload (`window.__spa`) |
| same | sign in with a customer account | wrong-password message |
| same | "View site" | new tab on `http://localhost:8000/it/` or `/en/` |
| same | a wrong address | portal 404 page, button works |
| `http://localhost:8000/portal/` | open | shop 404 page |
| `http://localhost:8000/it/accedi/` | customer signs in; portal tab stays open | both logins live side by side; logging out of one leaves the other |
| portal: collect page of an unpaid order | Show QR | the link starts with the shop address |
| portal: banner and page editor | preview IT / EN | pictures and fonts load |

Lighthouse mobile on the staff login and the shop home: not below today's result.

**Smoke list after the switch (production):** both hosts over HTTPS; `www` redirects; owner and staff sign in with 2FA; shop `/portal/` is 404; a mail link of each kind; a QR scanned with a phone; a webhook test from PayPal and Sendcloud; Google login; `curl -I` shows `__Host-sessionid` without `Domain` where a session is set, and `X-Robots-Tag` on the portal.

## Owner decisions

| # | Question | Options | Default taken |
|---|---|---|---|
| 1 | When to switch | with go-live / after go-live | **With go-live**: no old public links, nobody is logged out |
| 2 | `/portal/` in the address | keep / remove later (L4) | **Keep** |
| 3 | Somebody opens `nrgiftshop.it/portal/` | 404 / redirect to the portal | **404** |
| 4 | Old IP links | redirect for a time / stop at once | **Redirect for 30 days, then 404** |
| 5 | Staff signed in on the shop | not possible / allowed with a second login | **Not possible**: staff browse as guests |
| 6 | Page after login | automatic by privilege / the owner picks a start page per role | **Automatic** |
| 7 | Single address after go-live | keep as fallback / forbid after two stable weeks | **Forbid in production (WP7)** |
| 8 | IP and device restriction | IP only / device only / either is enough | **Either is enough** (staff phones); decided at L1 / L2 |
| 9 | Subdomains without HTTPS (mail, panels) | tell us which exist | **None assumed**; HSTS covers all subdomains |

## Unchecked claims

- context7 was not used; library facts marked "checked" were read in the installed source.
- Checked: allauth `authenticate`, `login`, `is_safe_url` and `AccountMiddleware`; Django's `delete_cookie` sets `Secure` for `__Host-`; the CSRF check compares Origin with the request host.
- From memory: Django routes and reverses with `request.urlconf`; Caddy passes the original `Host` upstream; Caddy's standard build has no rate limiter; browser rules for `__Host-`; desktop browsers resolve `*.localhost`. Python on Windows may not, so e2e probes should send a `Host` header.
- `is_safe_url` accepts any host in `ALLOWED_HOSTS` as `next`, so a login on one host may redirect to the other host's login page. Judged harmless; the adversarial review should confirm.
- The exact way to consume allauth's failed-login limit again (AC6) is not worked out; look at it in WP2.
- Not read: `.env.example`, `apps/payments/csp.py`, `apps/portal/reports/http.py`, `static/portal/banners.js`, the PayPal client's return addresses, the plan-009 and plan-024 plans, most e2e files.
- `static/portal/pages.js:172` shortens pasted links of the page's own host. In split mode a pasted shop link is shortened by the server instead (`page_html.py:218`). Verify in the browser.
- That the portal has no language switch follows from D0012 and a template search, not from a click-through.
- The counts "about 27 menu literals" and "88 test files" come from a scout.
- plan-027 is not built: names such as `groups_for(user)` are taken from its plan.
- Whether other subdomains of nrgiftshop.it exist, and who controls its DNS, is unknown.

## Review 1 (independent, adversarial, 2026-12-28) — written in above

Read-only, against the code and the installed Django / allauth source; nothing was run. Verdict: **build-ready after these changes, no redesign**. The shape (one URL table + one guard) was confirmed; rejecting two URL modules is sound.

| ID | Finding | Where it went |
|---|---|---|
| B1 | A cross-host redirect writes pay / tracking tokens to the Caddy access log (`Location` is kept) | AC17; guard step 2; Caddy section; WP4 |
| B2 | Wrong-host login leaks "correct password" through timing (one hash vs two) | AC6; Auth split (dummy hash + hasher-count test) |
| B3 | A raised 404 inside the guard cannot meet AC3 / AC4 / AC12 / AC13 (outer locale and slash redirects, no header, Italian text, DEBUG page) | Guard step 2 (returns the answer, empty URL module); AC13 |
| M1 | Landing redirect on every `/portal/` visit makes Home unreachable for some roles | Landing (`?start=1` only after login) |
| M2 | Reset links were not tied to the account kind | AC18; Auth split |
| M3 | A `PORTAL_URL` in a developer's `.env` would switch the test suite to split mode | WP1 (`test.py`) |
| M4 | `paypal_check` passes for a webhook on the wrong host | Rollout step 5; WP4 |
| M5 | Gap between rollout steps 4 and 6; `restart` does not re-read env | Rollout table and rollback text |
| M6 | `deploy.md` puts `www` in `ALLOWED_HOSTS` | Caddy section; WP4 |
| M7 | AC16 conflicted with WP7 | AC16 |
| M8 | WP7 file list incomplete | WP7 |
| M9 | Split e2e would be skipped by default; `make_page` logs in on the shop URL | WP5 |
| M10 | `request.face` missing in tests that build bare requests | Guard step 1 (accessor) |
| M11 | Client IP traps for L1 (edge trusts all private ranges; `AAAA` without Docker IPv6) | L1; Caddy / DNS section |
| m1 | `decide()` needs the full path and exact, case-sensitive matching | Guard text |
| m2 | The kind rule must live in one function | `apps/accounts/host_rules.py` |
| m3 | Say how `login()` refuses | Auth split |
| m4 | Login-failure key is per host | Auth split |
| m5 | `next` may point at the sibling host | Auth split (current host only) |
| m6 | `403.html` always has the portal layout | WP2 |
| m7 | A boosted click cannot follow a cross-host 302 | Guard step 2 (`HX-Redirect`); Risks |
| m8 | Cookie tossing of `csrftoken` | Risks; WP2 (meta tag) |
| m9 | Same-site rule: no portal GET may change state | Guard text |
| m10 | Guard logouts leave no trace | Guard step 3 |
| m11 | plan-026's middleware sits outside the guard | WP4 note |

Claims confirmed by the review: a staff password works on the shop login today and the reverse (no role check in the shared login view); overriding `authenticate()` / `login()` is feasible in the installed allauth; `pre_authenticate` called again consumes the limit (AC6); `request.urlconf` drives `reverse()` only from request resolution onward; the Origin check works with empty trusted origins behind the proxies as long as Host and `X-Forwarded-Proto` pass through; `__Host-` fits the settings; PayPal has no return / cancel URL; the link table is complete except `403.html`; exactly 88 test files contain `/portal/`; the work packages do not overlap.

Not checked by anyone yet: nothing was executed (tests, browser, `caddy validate`, DNS, certificates); the Caddy log contents, `Host` pass-through, `docker compose restart` behaviour and `*.localhost` on Windows are from memory; `.env` files were not read; plan-015 does not exist yet.
