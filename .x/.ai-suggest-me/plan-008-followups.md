# plan-008 Build A: follow-ups not done in the build

Found by the Build A review, the security audit and the builders (2026-12-17). Each item: what, why, rough effort.

## Before go-live (plan-015)
- **Search terms in access logs (security L3, S08).** The orders search (`hx-get ?q=` + `hx-push-url`), the record-payment search and the owner's customer search send names, emails and phone numbers in GET query strings, so the proxy / gunicorn access log keeps them. Fix in the deploy config: drop query strings for `/portal/` in the access-log format (or log path only). Effort: small (proxy config + a note in `docs/ops`).
- **Carrier tracking links not verified (A2).** The URL templates in `apps/fulfilment/carriers.py` (BRT, GLS, Poste/SDA, DHL, UPS) come from secondary sources; none was opened with a real number. Manual check M3 in `.x/.test/plan-008-manual.md`. Effort: 15 min with real numbers.
- **Shipment erasure (security L4).** Build A keeps tracking numbers on erasure until B2 adds `FulfilmentSection`; FX1 adds a go-live gap so this cannot be missed.
- **Shop settings and team pages can still replay an abandoned password POST (round-2 security low, older code).**
  - **Affected views:** `apps/portal/shopsettings/views.py:136,179` and `apps/portal/team/views.py` (`user_role` ~L323, `user_active` ~L353, `user_reset_password` ~L271). They use `reauthentication_required(allow_get=True)`.
  - **What protects them today:** they clear the stashed POST on any GET, and settings checks `loaded_at`.
  - **The gap:** an abandoned password tab that the owner fills in later still replays the old POST. `user_role` and `user_active` carry no age token, so a role change could land hours later.
  - **Fix:** use `apps/portal/orders/formage.py` there too (signed issue time, refused when older than 15 min or older than the latest password). Move `formage` to a shared place such as `apps/portal/formage.py`.
  - **Effort:** small.

## Owner decisions / product
- **Staff can make a customer Verified with fake cash (security note).** Staff record non-PayPal money and deliver an accomplice's order → Verified. Accepted design (staff are trusted with cash). Possible mitigation: an owner alert when a staff-recorded payment is what makes a customer Verified. Effort: small.
- **Refunds after delivery.** Manual `late` refunds now follow PayPal (expired / rejected / cancelled only). A goodwill refund on a Delivered order waits for plan-012 returns (stock back, profit corrected). Revisit in plan-012.
- **Home "Today's sales" sums order totals**, not money kept (credits ignored); "To collect" / "To prepare" are not day-scoped (BRD 04 says "today"). Decide in plan-014 reports.

## Code quality
- **`start_refund` guards are optional (all-or-none)** because ~40 tests and the plan-012 return flow call it without a form. The portal always sends them. Make them required when plan-012 is built. Effort: medium (call sites).
- **`present.day_bounds` duplicates `portal_selectors._day_window`.** Make one public helper. Effort: tiny.
- **Orders list on phones uses numbered pages**, not the products-style scroll window (§8). Effort: small.
- **Call / WhatsApp / Map buttons are text only** (the icon template was not in A3's files). Add icons. Effort: small.
- **Counter quote takes 13 queries** (plan said ≤ 6); `counter_quote` context needs ~6 on its own. Optimise if the counter feels slow. Effort: medium.
- **Owner confirm page takes 11 queries** (plan said ≤ 8). Fine in practice.
- **Session one-time keys on owner pages are not safe against two parallel requests** (same session loaded twice); the services refuse the second call by state, so no harm today. Keep services as the guard.
