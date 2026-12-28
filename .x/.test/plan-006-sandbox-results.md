# PayPal sandbox run, 2026-12-28 (home PC, dev DB)

Real PayPal sandbox, our real pages, our real `paypal.js`, endpoints, gate, webhook and refunds. **Not real:** the login inside
the PayPal popup. No Personal login was available, so each order was approved through the sandbox API with PayPal's public test
card. Phones were a phone-sized browser. Refund "in the dashboard" was made through the API (same webhook, no `custom_id`).

| Item | Result | Evidence |
|---|---|---|
| 1 Pay in full (IT and EN page) | pass | NR-2026-000049, capture 8LT68954DJ4599546, fee 0.65, net 24.35 |
| 2 Deposit, staff confirm, balance | pass | NR-2026-000050, 15.00 + 35.00 |
| 3 Browser closed after approval | pass, by reconcile (after its 3 min wait) | NR-2026-000053 |
| 4 Decline, then pay | pass | NR-2026-000051. A DECLINED capture ends the attempt (no SDK restart, by design); the next tap starts a new one. Mock INSTRUMENT_DECLINED and TRANSACTION_REFUSED map to a decline |
| 5 Refunds: portal part, outside part, classify, rest | pass | NR-2026-000060, refunds 22U393531K3129514 / 094616033S143640Y / 3W289236JW267771U |
| 6 Webhooks: signature, processing, resend | pass | 1 verify call timed out at PayPal: we answered 500 |
| 7 Tampering | pass | 400 / 409 / 409, amount stayed 25.00 |
| 8 QR balance at pickup | pass | NR-2026-000061, staff screen "Paid" within 2 s |
| 9 Dispute, reversal | PARTLY: only PayPal's simulated events for unknown money (no row written). A dispute on a real order needs the buyer login | |
| 10 A7 / A8 | pass (A8 checked within seconds, not after hours) | same request id gave the same refund |
| 11 Counter QR: paid, cancel, 15 min over, cash instead, decline, check button, return + refund | pass | NR-2026-000054 to 000059, 000062 |
| Three captures at once; two tabs | pass: one capture, one row | NR-2026-000063, 000064 |
| Popup opens the PayPal login; closing it says "cancelled" | pass at 390 and 1280 px | |
| Daily money sweep | 12 checked, 0 mismatches | |

## Bugs found and fixed (committed 2026-12-28, VPS not deployed)
1. PayPal's buttons covered the cookie notice below 1024 px (their frames have z-index 100+): `static/storefront/css/payments.css`. Hit-tested before / after at 360, 390, 768, 1280. No automated test guards it.
2. Reconcile counted a declined payment as an error at every final check (30 min, 72 h): `apps/payments/services/reconcile.py`, new counter `declined`, test in `test_reconcile.py`.

## Still open
- [ ] Login and approval inside the PayPal popup with a sandbox Personal account.
- [ ] A real phone camera on the QR (public HTTPS host).
- [ ] Card inside the popup with 3-D Secure (failed at PayPal's sandbox 3DS page on 2026-12-26).
- [ ] A dispute / chargeback on a real order.
- [ ] A refund clicked in the PayPal dashboard itself; a payment PENDING at PayPal.

Scripts: `.x/.test/paypal-sandbox-tools/` (README there). Test users `pp-sandbox-owner@` / `pp-sandbox-staff@example.test` are switched off.
The webhook URL in the sandbox app points at a closed tunnel; a new tunnel needs `hook.py`.

Full unit suite after the fixes (PAYPAL_* empty): 2 failed, 8905 passed, 637 skipped in 1025.74s (0:17:05)
