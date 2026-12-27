# 0014 — Visitor analytics: our own server-side system, no cookie banner

_Status: **accepted** · 2026-12-27 · Owner: "BRD Q32 (Umami / Plausible) is dropped, we build our own system"; "no cookies: take the customer's acceptance, then keep the history; do it the way that is best, so there is no trouble" · Plan: [plan-026](../plan-026/plan.md) · Supersedes: BRD 00 **Q32**_

## Context
The owner wants to know who visits the storefront (a customer or a guest), which pages and products they look at,
and, for a customer, what that customer looked at. BRD 00 Q32 had chosen a cookie-free, self-hosted tool (Umami or
Plausible). Such a tool counts pages, but it cannot join our products, carts and orders, and it cannot show a known
customer's history. The shop is in Italy, so GDPR, the ePrivacy rules (Codice Privacy art. 122) and the Garante
cookie guidelines of 10 June 2021 apply.

## Decision
1. **Own system** in a new Django app `apps/analytics`, server-side. There is no JS beacon and no outside service.
   The data stays on our VPS.
2. **Two levels:**
   - **Level 1, everyone.**
     - Pseudonymous statistics with a visitor hash that changes every day. Its salt is deleted after the day,
       and the hash itself is blanked after the daily rollup.
     - Coarse fields only: the time is cut to the hour. No raw IP, no user id, no raw path.
     - Basis: legitimate interest, with a written LIA ([lia.md](../plan-026/lia.md)) and a right to object.
     - Order, checkout, account and payment pages are never counted.
   - **Level 2, a logged-in customer's own product history.**
     - Only after that customer's separate opt-in on the account page.
     - Easy to withdraw: withdrawal deletes the history.
     - Kept 12 months, and shown to the owner and to the customer.
3. **No cookie banner.**
   - The storefront sets only strictly necessary cookies: the session, CSRF and language cookies. Level 1 stores
     nothing on the device.
   - The cookie bar is removed, and a cookie policy page lists the technical cookies.
   - A test fails if the storefront sets any other cookie.
4. **Raw IP only in a security log:**
   - for login, password reset, signup, portal login, checkout POST, and 403 / 429 responses;
   - 14 days, owner only;
   - legitimate interest (network and information security).
5. **Retention:**
   - raw page views and cart events: 90 days, then daily totals only;
   - customer history: 12 months;
   - security log: 14 days.
6. **Owner only:** the Visitors page (Reports) and the Security log page.
7. **Fallback.** If the adviser decides that Level 1 needs consent, the setting `ANALYTICS_REQUIRE_CONSENT=True`
   counts only customers who gave the Level 2 consent. No banner comes back.

## Consequences
- BRD 00 Q32 and BRD 06 "Analytics" / "Privacy" are updated, and plan-015 (Go-live) no longer installs Umami.
- New import-linter layer `apps.analytics`, directly below portal / storefront.
- Before go-live the owner's adviser checks:
  - the privacy and cookie texts ([privacy-texts.md](../plan-026/privacy-texts.md));
  - the LIA;
  - that no banner is needed.
- Not legal advice. The design follows GDPR art. 5, 6, 13, 15, 17, 21 and the Garante guidelines of 10 June 2021.
