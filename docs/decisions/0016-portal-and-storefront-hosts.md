# 0016 — Portal and storefront on separate hosts, one process

_Status: **Accepted**, built 2027-01-01 (owner: "portal and storefront must work like separate projects, no linkup"). Stricter than the text below where they differ: nothing redirects from one site to the other (a page of the other site is a 404), the portal has no link to the shop ("View site", "View in shop" and "Open on the site" are gone), and only the customer's pay link / QR code names the shop. Page after login is always Home until plan-027 · plan: [plan-028](../plan-028/plan.md) · Related: [D0010](0010-server-layout-edge-proxy.md), [D0011](0011-spa-navigation.md), [D0012](0012-portal-english-only.md), [D0015](0015-dynamic-roles-and-capabilities.md), plan-015_

## Context
The staff portal and the shop are one Django project on one address. The owner wants them to behave as two sites: `portal.nrgiftshop.it` for staff and `nrgiftshop.it` for customers, with separate logins and cookies, while staying one project, one database and one deploy. IP and device limits for the portal and a request guard for the shop follow after the first release.

## Decision
- **The host decides.** `PORTAL_URL` names the portal, `SITE_URL` the shop. `PORTAL_URL` empty = one address, as before (dev, tests, preview). Production requires it once the split is stable.
- **One URL table, one guard.** `config/urls.py` stays whole, so links can be built for either host from anywhere. `HostGuardMiddleware` allows, refuses (404) or redirects by host and path. The portal side is an allow-list.
- **The account kind is tied to the host.** Owner and staff exist only on the portal host, customers only on the shop host. This is checked on every request and at login, not left to the cookie alone.
- **Host-only cookies.** No cookie `Domain`, ever. The production session cookie is `__Host-sessionid`. `CSRF_TRUSTED_ORIGINS` is empty in split mode, because `SameSite` does not separate two hosts of one domain.
- **Absolute links between hosts** come from `apps/core/hosts.py` (`shop_url`, `portal_url`). Pay links and QR codes always use the shop host. Payment endpoints and webhooks exist only there.
- **Static and public media** are served on both hosts, so the CSP stays `'self'`.
- The `/portal/` path prefix stays. After login users land on Home or on the first page their privileges allow.

## Rejected alternatives
| Alternative | Why not |
|---|---|
| A URL module per host | `request.urlconf` also drives `reverse()`: links and previews across the two sides would fail. |
| Two containers or two projects now | More to run and keep in step; the links and login rules are needed anyway. Possible later. |
| Path rules in Caddy only | Cannot tie accounts to a host or correct links in mails and QR codes. |
| A shared cookie for the whole domain | The opposite of the requirement. |
| Dropping `/portal/` now | Touches the menu, the scripts and 88 test files for a shorter address. |

## Consequences
- Every new top-level URL group must be classified for each host; a test enforces it.
- Links from the portal to the shop, and staff links in mails and alerts, must use the helper.
- Staff cannot be signed in on the shop. They browse it as guests.
- Everyone signs in again once at the switch.
- Google login, PayPal and Sendcloud are registered on the shop host only.
- Both hosts share process, workers and database: this separates sessions and pages, not server failures.
- D0010 stays valid; its go-live step now covers both names.
