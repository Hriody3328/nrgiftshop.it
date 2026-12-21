# Portal: `no-store` on every page, and an e2e test for boosted re-auth

**What**
1. Send `Cache-Control: no-store, private` on every `/portal/` response (a small middleware or
   `never_cache` on the remaining views: products, stock, purchases, adjustments, damaged, users,
   settings). Today only the customer and money pages do it.
2. e2e: a stale owner opens a re-auth-gated coupon or customer page by a boosted click, gets the
   password page (full load, `portal-account` shell), types the password, and the action runs once.

**Why** (D0011 review F5 / F6): nav.js already reloads a portal page restored from the back-forward
cache, which covers the shared-PC case; `no-store` everywhere would make it independent of the JS.
The re-auth path works by design (allauth resumes the stashed request) but has no browser test.

**Effort**: 1) ~30 min with tests. 2) ~1 h (needs a stale-session helper in the e2e seed).
