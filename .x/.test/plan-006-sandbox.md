# plan-006 manual sandbox run (PayPal)

Runbook and setup: [docs/ops/paypal.md](../../docs/ops/paypal.md). Plan: [plan-006](../../docs/plan-006/plan.md) (Manual sandbox run, A7, A8, R6, R7).

**Prerequisites (do not start without them)**
- [ ] Sandbox keys in `.env`: `PAYPAL_MODE=sandbox`, client id, secret, merchant id (sandbox business Account ID), webhook id. (`.env` is never read or printed by Claude; the owner edits it.)
- [ ] `manage.py paypal_check` says `ok (sandbox)`.
- [ ] Dev server up with the checkout dev preview; `shop_tick` running (or run `manage.py shop_tick` by hand when a step says "wait for reconcile"; reconcile normally runs every 5 min).
- [ ] For the webhook steps only: a tunnel (`cloudflared tunnel --url http://localhost:8000`) and a sandbox webhook that points at `https://<tunnel>/payments/paypal/webhook/` with the ten event types. Without it, skip the steps marked **[webhook]**: reconcile covers the money paths.
- [ ] Sandbox personal account (buyer) email + password at hand; a sandbox test card.
- [ ] Open the portal as owner in one window and the shop at 360 px in another.

**Where to record evidence** for every item: write the order number, the PayPal ids and the result under the item (or in `.x/.test/plan-006-sandbox-results.md`), and save screenshots to `.x/.tmp/e2e/` (scratch) or `.x/.artifacts/plan-006/`. Real sandbox JSON goes to `tests/fixtures/paypal/<name>.json` with all payer data removed (no email, name, address, phone).

---

## 1. Option A, pay in full
Steps: log in as a guest or a customer. Add a product, Standard or Pickup, option A, place the order. On the done page press the PayPal button, log in as the sandbox buyer, approve.
Expected: popup closes, the page says "Payment received" and reloads; the order becomes **Confirmed** by itself; the customer email "order confirmed / payment" arrives (once); the portal money panel shows one `payment` row with the capture id, **fee and net** filled in; balance 0.
- [ ] Done. Evidence: order no. ____ capture id ____ fee ____ net ____

## 2. Option B, deposit, then the balance after staff confirm
Steps: as a registered customer, Pickup, option B. Pay the deposit (30 % or the € 10 minimum, as the page says). Then, as staff, **Confirm** the order. Ship / make it ready. On the tracking page press "Paga il saldo", pay the rest.
Expected: after the deposit: order stays **New**, "Partly paid", the page says staff will confirm. After staff confirm and the balance payment: balance 0, "Payment received" email for the balance; plan-005's rule lets the order be delivered.
- [ ] Done. Evidence: order no. ____ deposit capture ____ balance capture ____

## 3. Close the browser after approval, captured by reconcile
Steps: start an A payment, approve in the popup, and **close the tab before the page reports back** (or block the browser's call to `/payments/paypal/attempts/<id>/capture/` in devtools with "Block request URL", then approve). Wait for reconcile (or run `shop_tick`).
Expected: within about 10 minutes the capture is recorded, the order is confirmed, the customer gets the email; no duplicate row if you then open the page again.
- [ ] Done. Evidence: order no. ____ time approved ____ time recorded ____

## 4. Card decline, then restart
Steps: pay with a sandbox card that PayPal declines (negative-testing values: **check in the dashboard / PayPal testing guide**). Then pay again with a good method.
Expected: the page shows "The payment was declined. Please try another payment method." and the buttons restart (a new PayPal flow, not a frozen page). No ledger row for the decline. The next capture works and uses a **new** request id (one `payment` row only).
- [ ] Done. Evidence: the issue name PayPal returned: ____ (compare with `DECLINE_ISSUES` in `integrations/paypal/client.py`)

## 5. Partial refund in the portal, the rest in the PayPal dashboard
Steps: on a paid order (item 1) open `/portal/payments/orders/<number>/`. Refund **part** of the capture through PayPal (reason `correction` if overpaid, `cancel` for a cancelling order). Then refund the **rest** in the PayPal dashboard (Activity → the payment → Issue a refund).
Expected: the portal refund shows a refund row and (where the reason allows) a credit; the dashboard refund shows up (webhook **[webhook]** or the daily sweep: run `manage.py shell` → `from apps.payments.services import sweep; sweep.run_sweep()` for a quick check) as a refund row with **no credit**, the order is flagged "A refund was made in the PayPal dashboard", and **Classify** adds the credit once. `refundable` never goes below 0.
- [ ] Done. Evidence: order no. ____ portal refund id ____ dashboard refund id ____

## 6. Resend an old webhook, no duplicate **[webhook]**
Steps: in the dashboard (Webhooks events) resend the `PAYMENT.CAPTURE.COMPLETED` of item 1.
Expected: the response is 200, the order and ledger are unchanged (one `payment` row), the event shows `ok` or `ignored` in the admin (read-only). Also resend an event that ended `error` (if any): it is retried, not ignored.
- [ ] Done. Evidence: event id ____ ledger row count before/after ____

## 7. Change the amount in devtools, no effect
Steps: on the done page, in devtools edit `data-purpose`, add an `amount` to the request, or replay the create call with another amount / purpose / extra field using "Edit and resend".
Expected: extra keys give 400; a different purpose gives 409 `wrong_purpose`; the PayPal order is created with the **server's** amount (check it in the PayPal order / capture: amount = the frozen total). No client value changes a price or a status.
- [ ] Done. Evidence: request/response ____

## 8. QR balance at delivery
Steps: take a Confirmed order with a balance, make it **Shipped** or **Ready**. As staff open `/portal/payments/orders/<number>/collect/` (QR). Scan the QR with a phone (a different browser, no login). Pay.
Expected: the phone opens only the pay page (logo, number, amount; no address, PIN, items). The QR works once and for 15 minutes. After paying, the staff screen turns to "Paid" within about 3 seconds and the Deliver button of plan-008 can turn on (until plan-008, check balance 0). Opening the same QR again gives a 404. After the capture the phone does not reload into an order page.
- [ ] Done. Evidence: order no. ____ time QR shown ____ time "Paid" ____

## 9. A sandbox dispute and reversal (record the shapes)
Steps: with the sandbox buyer, open a dispute on a paid order (PayPal sandbox: log in as the buyer → Resolution Center, or the Disputes API / dashboard simulator **(check in the dashboard)**). Let it end in a chargeback / reversal if the sandbox allows it.
Expected: owner alert "PayPal dispute"; order flagged "PayPal opened a dispute", delivery blocked; on a reversal a `reversal` row appears, the balance goes up, the customer's Verified is revoked. Record the real JSON of `CUSTOMER.DISPUTE.CREATED / UPDATED / RESOLVED` and `PAYMENT.CAPTURE.REVERSED` (and the resource they point at) into `tests/fixtures/paypal/` (strip payer data), so the plan's T33 / T55 fixtures are real.
- [ ] Dispute alert + flag.
- [ ] Reversal row (or write "sandbox cannot produce it": ____).
- [ ] Fixtures saved: ____
- [ ] Is there a "reinstated" event after a seller-favour resolution? ____ (R7; none is booked automatically today)

## 10. Refund `custom_id` and idempotency window (A7, A8)
Steps: A7: make a portal refund and read the stored refund at PayPal (`GET /v2/payments/refunds/<id>`, or the webhook body). A8: repeat the same refund POST with the **same** `PayPal-Request-Id` (use curl with a sandbox token) once inside 1 hour, and (if you can wait) once after 6 hours.
Expected: A7: `custom_id` equals our refund attempt's `request_id` (so a fast webhook is matched). A8: the repeat returns the first refund and does not create a second. The PayPal documentation says v2 keeps the id for 6 hours by default; the code uses 1 hour, which is safe.
- [ ] A7 confirmed. Evidence: ____
- [ ] A8 confirmed (inside the window). Evidence: ____
- [ ] A8 after 6 h (optional): ____

---

## 11. PayPal QR at the counter (plan-024) **[phone, public HTTPS]**
Steps: on a public HTTPS host (tunnel or staging), portal Counter sale, pick an item, **Show PayPal QR**, scan it with a real phone on the sandbox buyer. Do each case with a new sale.
Expected: the phone page shows only logo, number and amount, in the phone's language. The till follows within about 3 seconds.
- [ ] Paid sale: till "Paid. Give the goods.", order Delivered, one `paypal` payment row, stock sold. Order no. ____
- [ ] Cancel on the till, then pay on the phone: refused ("This QR is no longer valid"), no money taken. ____
- [ ] Expiry: leave a sale 15 minutes: till "Time is over", stock free again, the phone cannot pay. ____
- [ ] Card payment with 3-D Secure on the phone browser: completes the sale. ____
- [ ] "Pay another way" (cash) while the phone is open: the phone is refused. ____
- [ ] Refund of a paid counter sale from the money panel. ____

---

## Open `PAYPAL-ASSUMPTION` items (each one: confirm, write the result, then change the code comment)

- [ ] `integrations/paypal/client.py:55`: the declined-payment issue names in `DECLINE_ISSUES` match what PayPal returns (item 4). Found: ____
- [ ] `integrations/paypal/client.py:70`: locales `it-IT` / `en-US` accepted in the order experience context (items 1 and 2, Italian and English pages). Result: ____
- [ ] `integrations/paypal/client.py:286`: capture with an empty body works (item 1). Result: ____
- [ ] `integrations/paypal/client.py:312`: `note_to_payer` limit 255 (refund with a 255 and a 256 character note). Result: ____
- [ ] `integrations/paypal/protocol.py:194`: a refund's `links[rel=up]` host and path (item 5). Link seen: ____
- [ ] `integrations/paypal/protocol.py:320`: refund echoes `custom_id` (item 10, A7). Result: ____
- [ ] `apps/payments/services/gate.py:332`: capture carries `supplementary_data.related_ids.order_id` (item 1: read `GET /v2/payments/captures/<id>`). Result: ____
- [ ] `apps/payments/services/refunds.py:42`: refund idempotency window (item 10, A8). Result: ____
- [ ] `apps/payments/services/refunds.py:54`: definite-refusal issue names for refunds (try refunding more than the refundable amount, and an already fully refunded capture). Issues seen: ____
- [ ] `apps/payments/services/webhooks.py:438`: shape of the resource of `PAYMENT.CAPTURE.REVERSED` (item 9). Result: ____

## Close the run
- [ ] `paypal_check` still `ok` after all steps.
- [ ] Needs review list is empty or every entry is understood.
- [ ] No row appears twice in the ledger (`/portal/payments/orders/<n>/` for each test order).
- [ ] Update `.x/.status/status.md` with the date and what is still open; copy confirmed facts into `.x/.memory/facts.md`.
