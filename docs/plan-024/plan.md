# plan-024: PayPal QR at the counter sale

Status: **built 2026-12-26, committed 2026-12-27**; v1.1 approved (owner 2026-12-26, all Q1–Q9 defaults). Independent adversarial review 1 done: 1 blocker, 4 majors, 4 minors, all folded in (section 13).
Created: 2026-12-26 · Requirement: owner 2026-12-26, "at the counter too, payment by PayPal QR" (also `.x/.task/tasks.md`, 2026-12-24).
Depends on: plan-005 (orders), plan-006 (PayPal, QR pay token), plan-008 / 022 (counter sale), plan-023 (Tax Free), plan-012 (returns).
Rules: D0006 (verified capture only), D0004, D0008, D0009, D0011, D0012.

## 1. Scope

**In:** "PayPal QR" as a fourth way to pay in the portal counter sale. Staff pick products and choose PayPal QR. The stock is held for a short time and a QR appears. The customer scans it and pays on their own phone. The sale completes only when our server has verified PayPal's capture. If nobody pays, the sale ends by itself and the stock is free again.

**Out:** card reader integration, split payment (part cash, part PayPal), PayPal's own printed QR codes, a customer-facing second screen, new customer emails, offline sales.

**Unchanged:** cash, card terminal and bank transfer sales work exactly as today.

## 2. Acceptance criteria

| # | Criterion |
|---|---|
| AC1 | "PayPal QR" is offered only when PayPal is configured. A forged POST without configuration is refused and creates nothing. |
| AC2 | Choosing it creates one unpaid store order, holds the stock, offers and coupon, and opens the PayPal page with a QR. No payment row, no cost record, no "Sale done". |
| AC3 | The phone page shows only the logo, order number and amount. No products, names, address or staff name. |
| AC4 | A verified full capture finishes the sale by itself: Delivered, stock sold, costs recorded, offers and coupon used once. The till turns green: "Paid. Give the goods." |
| AC5 | Nothing except a verified capture (or a staff switch to cash / card / bank) can finish the sale. A phone "success" message proves nothing. |
| AC6 | Staff can cancel, show a new QR, or switch the same basket to cash / card / bank. Prices, offers and coupon stay as they were agreed. |
| AC7 | A double tap, resend or replay (same key) never makes two sales or two payments. After browser Back, staff cannot start a second sale without seeing the waiting PayPal sale first (3.4). |
| AC8 | Two tills selling the last piece: one gets it, the other gets the normal "not enough stock" message. |
| AC9 | While PayPal is processing, cancel and switch are refused: "Do not give the goods and do not take other money yet." |
| AC10 | Money that arrives after expiry or cancel is always recorded, the order is flagged and the owner alerted. The sale does not complete by itself. |
| AC11 | A browser closed on either side loses nothing. The server finishes the check, and staff can find the sale again from the counter page. |
| AC12 | A declined payment lets the customer try again on the phone. A pending payment keeps the stock held and the sale unfinished. |
| AC13 | Expiry or cancel frees stock, offers and coupon exactly once. |
| AC14 | Profit, Tax Free, returns and PayPal refunds work on a finished PayPal sale as on other sales. Unpaid sales count in no sales figure and in no customer's amount due, and have no receipt or slip. |
| AC15 | Privacy erase is refused while a sale is open. Start, QR, switch, cancel and completion are in the timeline and activity log. |
| AC16 | Usable at 360 / 390 / 768 / 1280 px, taps at least 44 px, no horizontal scroll, no page reload inside the portal. |

## 3. Approach

One order carries the whole story: `status=NEW`, `channel=store`, `payment_option="A"`, `expires_at` set, stock **reserved** (not sold). The existing QR token, PayPal attempt, gate, webhook and reconcile do the payment. A new small service, `counter_paypal.py`, holds, completes, switches and cancels.

### 3.1 Decisions

| Question | Decision | Rejected, and why |
|---|---|---|
| New status? | No. NEW + store. The gate already accepts "NEW + option A, full amount", expiry already reads NEW. | A new status touches the DB CHECK, transition table, every list, label and report. Create the order only after payment: money without an order, no stock hold. Pretend it is "Ready for pickup" with a balance: false state, wrong emails and actions. |
| Complete by itself or by tap? | By itself, at the verified capture. The till shows green. | A "handed over" tap: if forgotten, a paid sale hangs, blocks Tax Free and misses reports. |
| Where does completion run? | Inside the capture transaction, in a **savepoint**. | A later job: creates a third "paid but not done" state and more screens. Without a savepoint: a stock error would undo the record of real money. |
| Hold time | 15 min, constant `COUNTER_QR_HOLD_MINUTES`. "New QR" restarts 15 min, never beyond 60 min after creation (`COUNTER_QR_MAX_MINUTES`). | The online setting `ab_expiry_minutes`: it has another purpose, and changing it would silently change the till. |
| Shop close | Nothing to do by hand. Holds end by themselves. A payment in process stays held until PayPal answers. | A close-of-day job: extra code for no gain. |

### 3.2 Completion and lock order

The capture already holds the Order lock. Completion runs as the **last** `on_ledger_changed` handler of the orders app (after review handling), so a flagged order is never completed.

Lock order in the project: Order, then payments / attempts, then VariantStock (one `lock_stock` call), lots, providers, customer profile. The capture path holds Order plus this order's own attempt / payment rows, then takes stock. That is the documented direction, and nobody can wait on those rows without first waiting on the Order lock. **Judgement: no new lock cycle.** WP1 must prove it with the race tests in section 10.

`complete_if_paid` in the handler:
1. Return at once unless store + NEW.
2. If `needs_review`: return (stock stays held).
3. If verified PayPal net is less than the total: return.
4. If now is later than `expires_at` + 10 minutes: flag `store_paid_late`, alert the owner, return. The customer has probably left; a human decides.
5. In a savepoint: deliver the reserved stock, consume providers, record costs, event `counter_paypal_done`, fire `on_delivered`. **Last statement inside the savepoint: set the deferred stock constraints `IMMEDIATE`, then `DEFERRED` again.** The stock triggers are `DEFERRABLE INITIALLY DEFERRED` (stock migrations 0002, 0005, 0013) and would otherwise fail at COMMIT, after the savepoint, and take the payment row with them. Same pattern as `_set_return_checks` in `apps/payments/services/return_refunds.py`.
6. If step 5 raises: roll back the savepoint, `refresh_from_db()` the order instance, flag `store_completion_failed`, alert the owner. **The payment row stays.**

After the savepoint rollback the per-transaction guard state of `lock_stock` must still be correct. WP1 tests this.

**Late or failed cases, sale still NEW:** the owner opens the order. "Clear review" completes the sale (goods were or will be given). "Cancel order" + refund gives the money back and frees the stock.

**Money on an Expired or Cancelled sale:** the only exit is the refund (reason `late`). "Clear review" is refused while a store order in those statuses holds money, so the money cannot drop out of the owner's sight.

### 3.3 What happens when

| Situation | Result |
|---|---|
| Customer pays in time | Complete, till green |
| Pays in the last seconds | Attempt already capturing: expiry skips it, the sale completes |
| Browser closed after approval, before capture | "Check payment" or reconcile captures it. If the hold ends first, the attempt is voided and no money is taken |
| Capture verified after expiry or cancel | Money recorded, order flagged, owner alerted, refund with the existing reason `late`. Status stays Expired / Cancelled |
| PayPal says PENDING | Stock stays held. Completed within the 10 min grace: automatic. Later: owner decides |
| PENDING becomes denied | Attempt released. Order expires on the next tick or staff show a new QR |
| Declined | Phone says so and offers another try. Till keeps waiting |
| Staff cancel while customer is approving | Whoever gets the Order lock first wins. If cancel wins, the capture is refused before money moves |
| Two staff open the same sale | Both see the same state. The second action gets a clear 409 |
| Double tap or resend (same key) | Redirect to the same sale's current page |
| Browser Back, then a new basket | The page has a new key, so this would be a second sale: see 3.4 |

### 3.4 A waiting sale blocks a careless second sale

Every GET of the counter page makes a new sale key. Without a guard, staff could show a QR, press Back, take cash for a new sale, and then the customer could still pay the first QR.

- If this staff member has a waiting PayPal sale, the counter page shows a notice above the form: number, amount, "Open it", "Cancel it".
- The server refuses a new sale by the same staff member, **whatever the payment method**, with 409 until the waiting one is finished or cancelled, or the form carries the explicit confirmation "This is another customer".
- With no waiting PayPal sale the cash / card / bank path is exactly as today.

## 4. Layers and rules

**Transitions (`apps/orders/transitions.py`), store only:**

| From | To | Who | Guards |
|---|---|---|---|
| NEW | DELIVERED | system | no review, verified PayPal net >= total > 0 |
| NEW | DELIVERED | staff / owner, only through switch or clear review | no review, balance = 0, paid > 0 |
| NEW | EXPIRED | system | same as online |
| NEW | CANCELLING | staff (unpaid), owner | same as online: nothing in flight |
| CANCELLING | CANCELLED | system / owner | same as online |

NEW to CONFIRMED stays online only. **`try_auto_confirm` must return False for a store order before anything else.** Today it would try to confirm it, be refused inside the ledger hook, and roll back the capture record. `switch_to_c` refuses store orders.

**Service `apps/orders/services/counter_paypal.py`:**
- `hold_counter_sale(...) -> CounterSale`: same arguments and checks as `place_counter_sale` without the payment.
- `complete_if_paid(order)`: the handler of 3.2.
- `complete_after_review(order, *, actor)`: owner path, no time limit. Paid = total and nothing in flight: complete. Nothing paid: clear the flag only, and the sale then expires on the next tick (flags such as `payment_unverified` come without money, and expiry skips flagged orders). Any other amount: refuse, and tell the owner to cancel and refund.
- `waiting_sale_of(actor)`: read for the guard in 3.4.
- `switch_payment(order, *, method, reference, actor)`: one transaction. Order lock, re-check NEW + store + unpaid + nothing in flight + no review + not own order, void `created` attempts, kill the token, insert the staff payment, complete. Same order number.
- `cancel_held(order, *, actor)`: `start_cancel` with a fixed reason.
- `renew_hold(order, *, actor, first_only=False) -> str`: extends the hold, voids `created` attempts, issues a token. Refused while in flight, after expiry or when the 60 min limit leaves less than 5 min. `first_only=True` refuses if any token was ever issued.

**Refactor in `counter.py`:** the shared steps (locks, replay lookup, customer, quote, refusal checks, create order and lines) move to private helpers used by both paths. The order of locks and events of the cash path does not change. The existing counter tests must pass **unedited**.

**One sale key for all methods.** The unique `checkout_key` stays `store:<actor>:<key>`. A replay returns the existing order whatever method is sent.

**Payments:**
- `_check_pay_access` and `_prepare_capture`: a pay grant may use purpose `full` only for a store order in NEW. Everything else stays `balance` only.
- `gate.py`: no change. The full amount rule already fits.
- `paypal_ready()` selector in `apps/payments/selectors.py`; the portal must not import `integrations.paypal`.
- `pay_slot` returns None for store orders, so a linked customer never sees pay buttons in their account.
- `reconcile.check_order(order_id)`: checks the order's open attempt now, without the 3 min settle wait but with the 90 s grace after a capture call. **One deadline for the whole request:** `get_order` gets a short timeout and the capture step only the time that is left. Gunicorn kills a worker after 30 s and today's separate budgets add up to about 40 s. Too little time left to start a capture: answer "in process" and leave it to the reconcile tick.

## 5. Changes: work packages

WP1 first (WP2 and WP3 can start at the same time against the signatures in section 4). Files do not overlap.

**WP1 Orders core**

| File | Change |
|---|---|
| `apps/orders/services/counter_paypal.py` (new) | Section 4 |
| `apps/orders/services/counter.py` | Extract shared helpers, no behaviour change |
| `apps/orders/transitions.py` | Store rows, `try_auto_confirm` guard |
| `apps/orders/services/lifecycle.py` | Store refusal in `switch_to_c`; let the reserved-stock delivery steps be reused |
| `apps/orders/services/review.py` | Clear review on a store NEW order calls `complete_after_review`; refused on a store Expired / Cancelled order that holds money |
| `apps/orders/services/pay_token.py` | Allow a store NEW order that is not expired, flagged or in flight. Expiry = `order.expires_at`. Shipped / Ready unchanged |
| `apps/orders/services/expiry.py` | Store events text only if needed; logic stays |
| `apps/orders/apps.py` | Register `complete_if_paid` last |
| `apps/orders/actions.py` | Cancel for a store NEW order: staff if unpaid, owner always, never in flight. `needs_owner_correction` also true for a store order in Expired / Cancelled with balance < 0 (other store statuses stay false) |
| `apps/orders/portal_selectors.py` | `paypal` in `PAY_METHODS`; `waiting_counter_sales()` for the strip |
| `apps/orders/customer_list_selectors.py` | Leave store NEW / CANCELLING out of the customer's amount due |
| `apps/orders/customer_selectors.py` | Hide store orders that were never delivered |
| `apps/orders/privacy.py` | Blocker `open_order` also for unlinked orders with a typed email that are not done |
| `apps/orders/tests/` | Section 10 |

**WP2 Payments and phone page**

| File | Change |
|---|---|
| `apps/payments/services/attempts.py` | Grant rule for `full` |
| `apps/payments/services/reconcile.py` | `check_order` |
| `apps/payments/selectors.py` | `paypal_ready`, `pay_slot` guard; `pay_page_context` uses purpose `full` with `creating=True` for a store NEW order, so the phone never shows buttons that must fail in the last 2 min |
| `apps/storefront/views/pay.py` | Page language from the phone |
| `templates/storefront/` pay page | Only the texts "This QR is no longer valid. Ask the shop." and "Paid. Show this to the shop." if not already covered |
| `apps/payments/tests/`, storefront pay tests | Section 10 |

`static/storefront/js/paypal.js` should need no change. It currently has an uncommitted change from other work: do not overwrite it.

**WP3 Portal**

| File | Change |
|---|---|
| `apps/portal/sales/views_counter_paypal.py` (new) | Thin views of section 7 |
| `apps/portal/sales/urls.py`, `forms.py`, `views_counter.py` | Routes; `paypal` only in the counter sale form (the shared `MethodChoices` stays without it); branch to hold; `counter_done` redirects a sale that is not finished; prefill with `?from=` |
| `apps/portal/orders/selectors.py` | `counter_summary` also leaves out NEW from the sale counts (it counts NEW today). Money cards stay ledger based |
| `apps/portal/orders/present.py`, `texts.py`, `views.py` | Label "Waiting for PayPal", link to the PayPal page, event labels, hide the option label for store orders, undo note only after delivery |
| `apps/portal/payments/selectors.py` | Words for the two new review reasons |
| `apps/portal/orders/reports.py`, `views_reports.py`, `templates/portal/orders/_head.html` | No receipt or slip for a store order that was never delivered: links hidden, URLs 404 |
| `templates/portal/orders/_request.html`, `list.html` | The banner "already paid and delivered" only when delivered; otherwise "Waiting for PayPal" + link |
| `templates/portal/counter/sale.html`, `paypal.html` (new), `_paypal_status.html` (new) | Section 8 |
| `static/portal/css/sales.css` | Styles, phone first |
| `apps/portal/tests/` | Section 10 |

**WP4 E2E and docs (after WP1 to WP3)**

`tests/e2e/test_counter_paypal_ui.py`, `tests/e2e/ops_seed.py`; `locale/{it,en}/LC_MESSAGES/django.po` + `.mo` (only here; WP1 to WP3 list their new strings); plan-006 S12 / T02 / F9 (a pay grant may now use `full` for a held store sale); `docs/ROADMAP.md` (row plan-024), `docs/ops/paypal.md` (counter flow, two new review reasons), a note in D0006 and plan-005 (store rows), `.x/.test/plan-006-sandbox.md` (counter steps).

## 6. Data

- **No new model or field, no migration expected.** The existing CHECKs and triggers allow a store order with option A in NEW when set at insert. The index on NEW + `expires_at` covers expiry.
- Confirm with `makemigrations --check --dry-run`. If the review finds that a trigger blocks a step, that needs a new migration and a plan change, not a workaround.
- Nothing destructive, no backfill.
- **Code rollback:** old code cannot expire a held store order. Before rolling back, hide the option and wait until no store order is NEW or CANCELLING.

| Field on a held sale | Value |
|---|---|
| `status` / `channel` / `payment_option` | `new` / `store` / `A` |
| `expires_at` | now + 15 min, moved by "New QR", cleared on leaving NEW |
| `delivered_at`, payments, costs | empty until completion |
| New review reasons | `store_paid_late`, `store_completion_failed` |
| New events | `counter_paypal_started`, `counter_paypal_switched`, `counter_paypal_done` (cancel and expiry use the existing events) |

## 7. Endpoint contract

Portal: staff or owner, CSRF, `Cache-Control: no-store`, `Referrer-Policy: same-origin`. `<number>` is the order number. Unknown number or an online order: 404. All these URLs start with `/portal/counter-sale/`.

| Method and path | Request | Response |
|---|---|---|
| POST (existing) | existing fields, `method=paypal` | 303 to `paypal/<number>/`. 409 with the form and basket kept on short stock, price or coupon change, or a waiting PayPal sale without `other_customer=1` (3.4; this one applies to every method). 400 form errors |
| GET `?from=<number>` | an expired or cancelled store order | 200, basket and coupon prefilled, prices calculated fresh, customer not copied |
| GET `paypal/<number>/` | | 200 page. 303 to the done page if delivered |
| POST `paypal/<number>/qr/` | `first=1` or empty | 200 HTML fragment with the QR, sent once. 409 fragment with the reason |
| GET `paypal/<number>/status/` | poll every 3 s; every 15 s in review and refund due / pending | 200 fragment. When paid: `HX-Location` to the done page. When the state is final (expired or cancelled without money) the fragment has no poll |
| POST `paypal/<number>/check/` | | 200 fragment. 429 when tapped too often (limit per order) |
| POST `paypal/<number>/switch/` | `method` = `cash` / `card_terminal` / `bank_transfer`, `reference` | 303 to done. 400 form errors. 409 in process, paid, expired or flagged |
| POST `paypal/<number>/cancel/` | | 303 to the same page (cancelled state). 409 in process or paid |

Non-htmx POSTs to `qr/` render the full page, so the flow also works without JS.

Phone: the existing token link and the existing JSON endpoints of plan-006 (create, capture). Same shapes and codes: 402 declined, 404 no access, 409 closed or restart, 503 PayPal not answering. New: purpose `full` is accepted from a pay grant on a held store sale.

**The raw token** exists only inside the QR fragment. It is never stored, logged or put in a portal URL. A page refresh cannot show it again, and must not silently replace it because the customer may be paying. The refreshed page says "QR already shown" with a "New QR" button and the note "The old QR stops working".

## 8. UI

**Counter sale page:** a fourth radio "PayPal QR". When selected, the reference field hides and the main button reads "Show PayPal QR". Above the form is a strip "PayPal sales": waiting ones (number, amount, minutes left, link), ones that need the owner, and ones **paid in the last 30 minutes** ("Paid 14:32. Were the goods given?"). The last group covers a till that was closed when the payment came. No strip when there are none.

**PayPal page**

| State | Shown |
|---|---|
| Loading | QR frame with "Preparing the QR", fixed height so nothing jumps |
| Waiting | QR (at least 220 px), amount, number, "Valid until 14:45", "Do not give the goods yet" |
| Under 2 min left | "New QR" instead of the image (PayPal can no longer be started) |
| QR already shown | "New QR" button instead of the image, rest as waiting |
| In process | Amber: "PayPal is checking the payment. Do not give the goods. Do not take other money yet." Actions hidden, "Check payment" stays |
| Paid | Green, `role="status"`: "Paid. Give the goods." then the usual done page with receipt and Tax Free |
| Expired | "Time is over. Nothing was paid." Button "Start again with the same items" |
| Cancelled | "Sale cancelled. The items are back in stock." Same button |
| Needs the owner | Red: "Money arrived, but the owner must check this sale." Owner sees the link to the order. Polls every 15 s, so staff see when the owner settles it (also refund due / pending) |
| QR spent (PayPal refused a pending payment) | "A new QR is needed" + "New QR" button instead of the dead image |
| Error / offline | Old state stays, "Connection lost. Trying again." PayPal not reachable: text + cash / card / bank |

"Expired" says "Nothing was paid" only when the ledger shows zero and nothing is in process.

**Per width**

| Width | Layout |
|---|---|
| 360 / 390 | One column: amount, QR centred, status line, then "Check payment", "New QR", "Pay another way" (opens the method form in place), "Cancel sale" with confirmation. No fixed bar over the QR |
| 768 | Same, max width about 560 px, centred |
| 1280 | Two columns: QR left, amount, status and actions right |

Boosted navigation (D0011): the poll belongs to the page fragment and stops when the user leaves. Containers with `hx-target` that hold links get `hx-disinherit`. No inline script or style. The status line announces changes only when the state changes, not on every poll.

**Orders list and detail:** held sales appear under All, New and Counter with "Waiting for PayPal" and a link to the PayPal page. Expired and cancelled ones show their status. The new online orders badge, "to confirm" and home sales figures do not include them.

## 9. Security, performance, risks

| Risk | Answer |
|---|---|
| Fake "I paid" screen | The till reads only our database, written by the gate (D0006) |
| Pay grant misuse | One order, `full` only while store + NEW, amount from the server, dies with a new QR, switch or cancel |
| QR photographed by a bystander | They can only pay the bill. They see number and amount |
| Staff sells to themselves | Existing own-order guard on QR and switch |
| Cash taken while PayPal is processing | Switch refused under the Order lock (AC9). Staff who take cash anyway need an owner refund |
| Capture record lost by a completion error | Savepoint + flag + alert. Tested by forcing an error |
| Deadlock | Section 3.2, race tests |
| Held stock makes an item look sold out online for up to 60 min | Accepted: short time, visible in the strip |
| Many abandoned holds | Staff only, 15 min expiry, visible to all staff |
| Polling load | One light read per 3 s per open till: order + open attempt, no PayPal call. Lock the query count in a test |
| Strip on the counter page | One indexed query, limited to 20 rows |
| Slow PayPal answer | "Check payment" makes an HTTP call: never hold the Order lock during it (existing pattern in `attempts.py` / `reconcile.py`) |
| Phone cannot open the QR link | The QR needs the public HTTPS host. On localhost a phone cannot open it: use a tunnel or staging for the real test |
| Old gift: PayPal reversal months later | Existing plan-006 handling on delivered orders |

## 10. Verification

**Tests**

| File | Proves |
|---|---|
| `apps/orders/tests/test_counter_paypal.py` (new) | Hold creates no payment or cost; offers and coupon reserved, used once, freed once; completion; switch for all three methods; cancel; expiry; renew and 60 min limit; late guard; replay across methods; forced completion error keeps the payment, flags and alerts, and clear review then completes; clear review with paid = total, nothing paid, another amount, and on Expired / Cancelled with money |
| `apps/orders/tests/test_counter_paypal_races.py` (new, `transaction=True`) | Last piece from two tills; capture against cancel, expiry, switch and new QR; double switch; capture against another sale of the same variants (no deadlock). **Real stock drift that only the deferred trigger catches: payment row and flag are committed, the order stays NEW** |
| `apps/payments/tests/test_counter_qr.py` (new) | Grant `full` only for store NEW, `balance` rules unchanged; wrong amount; declined; pending then completed in and after grace; pending then denied; duplicate webhook + browser + reconcile = one payment, one completion; capture after expiry and cancel; refund `late`; an attempt of an old QR refused after "New QR"; `check_order` keeps its deadline (`_monotonic` seam) |
| `apps/portal/tests/test_counter_paypal_pages.py` (new) | Every endpoint and code of section 7; anonymous and customer refused; option hidden when not configured; done page never for a held sale; refresh does not issue a token; every state; query counts; the waiting-sale guard (3.4) for all methods; receipt and slip 404 on an unpaid sale |
| Existing, extended | Transitions table, privacy blocker, orders list and counter summary, customer "My orders", Tax Free and returns on a PayPal counter sale, pay page |
| Existing, **unedited** | `apps/portal/tests/test_counter_sale.py`, `test_pay_method_choices.py`, `apps/orders/tests/test_counter_*.py` for cash / card / bank |

If an existing test fails because it says "a store order is never NEW", report it. Do not edit it silently.

**Commands**

```
ruff check . && ruff format --check .
mypy
lint-imports
python manage.py check
python manage.py makemigrations --check --dry-run
pytest -q apps/orders apps/payments apps/portal apps/storefront tests/test_architecture.py
pytest -q                      # full suite, own TEST_DB_NAME
pytest -q tests/e2e/test_counter_paypal_ui.py tests/e2e/test_paypal_ui.py tests/e2e/test_spa_nav.py tests/e2e/test_mobile_layout.py   # serial, e2e settings
```

**ui-verifier** (360 / 390 / 768 / 1280: no horizontal scroll, taps at least 44 px, no console errors; Lighthouse mobile performance at least 85, accessibility at least 90; PayPal faked)

| # | URL | Flow | Expected |
|---|---|---|---|
| U1 | `/portal/counter-sale/` | Click in from the menu, add a product, choose PayPal QR, submit | PayPal page with QR and amount, `window.__spa` still set |
| U2 | PayPal page | Refresh | "QR already shown", the old QR still works on the phone |
| U3 | Phone link, second browser | Open | Logo, number, amount only; address bar has no token after opening |
| U4 | Both | Fake successful capture | Till turns green within about 3 s, done page, receipt opens |
| U5 | PayPal page | "Pay another way", cash | Done page, same number, phone page now refuses to pay |
| U6 | PayPal page | Cancel, then "Start again with the same items" | Cancelled state, then a filled basket |
| U7 | PayPal page | Fake pending | Amber text, no cancel or switch |
| U8 | PayPal page | Expire the order in the DB, run the tick | Expired state, stock back |
| U9 | Counter page | Leave a sale open and come back | Strip shows it and links to it |
| U10 | `/portal/orders/` and detail | Open a held sale | "Waiting for PayPal", no "already paid and delivered" |
| U11 | `/portal/counter-sale/` | PayPal not configured | No PayPal QR option |
| U13 | PayPal page | Browser Back, new basket, cash | Notice with the waiting sale; refused until opened, cancelled or "another customer" is confirmed |
| U12 | `/portal/counter-sale/` | Normal cash sale | Exactly as before |

**Before going live (manual, sandbox):** finish the open plan-006 sandbox list, then on a real phone: one paid sale, one cancel, one expiry, one card payment with 3-D Secure, one refund.

**Then:** reviewer, security-auditor, independent adversarial review of the built code.

## 11. Open questions for the owner

| # | Question | Default |
|---|---|---|
| Q1 | How long do we hold the goods? | 15 minutes; "New QR" restarts it, at most 60 minutes |
| Q2 | Finish the sale by itself when paid, without a "handed over" tap? | Yes |
| Q3 | May staff (not only the owner) cancel or switch an unpaid PayPal sale? | Yes |
| Q4 | After a switch to cash / card, keep the same order number? | Yes |
| Q5 | Money confirmed more than 10 minutes after the hold ended: does the owner decide? | Yes, goods are not marked as given |
| Q6 | Phone page in the phone's own language (Italian or English)? | Yes |
| Q7 | On the phone, offer what online checkout offers (PayPal, card, Pay Later)? | Yes, same settings |
| Q8 | Send the customer an email receipt? | No, as for counter sales today; print or show the receipt |
| Q9 | Show waiting sales in the Orders list? | Yes, as "Waiting for PayPal" |

PayPal charges its fee on these sales too. The owner should check the rate in the PayPal account; cash, and perhaps the card terminal, may be cheaper.

## 12. Not verified

- Nothing was run. All facts come from reading code on 2026-12-26.
- No real PayPal capture has been made yet in sandbox or live (plan-006 list still open).
- "No migration" and "no lock cycle" are conclusions from reading; the dry run and race tests must prove them.
- PayPal rules (attempt lifetime, 3-D Secure on a phone browser, fees for in-shop use) were not checked in PayPal's documentation. The implementer checks with context7 / PayPal docs.
- An attempt of an old QR is refused after "New QR" (review 1 read this in `attempts.py`); the test in section 10 must prove it.

## 13. Change log

- **v1 (2026-12-26):** architect draft from two scout reports.
- **v1.1 (2026-12-26):** adversarial review 1, verdict "approve with changes".

| # | Severity | Finding | Where fixed |
|---|---|---|---|
| 1 | Blocker | Deferred stock triggers fail at COMMIT, outside the savepoint: a verified payment could be rolled back | 3.2 step 5, race tests |
| 2 | Major | After browser Back a second sale and a second payment were possible | AC7, 3.4, U13 |
| 3 | Major | Clear review impossible on a flagged sale without money; stock held for ever | 4, WP1 |
| 4 | Major | Late money on an expired / cancelled sale could leave the owner's review list | 3.2, WP1 `actions.py`, `review.py` |
| 5 | Major | "Check payment" could exceed the 30 s worker limit | 4 Payments |
| 6 | Minor | QR shown in the last 2 minutes cannot be paid | 4, 8, WP2 |
| 7 | Minor | Receipt and slip opened for an unpaid sale | AC14, WP3 |
| 8 | Minor | Wrong file row, locale files in no package, plan-006 S12 / T02 not amended | 5 |
| 9 | Minor | Held sale counted as the customer's amount due | AC14, WP1 |

After the build a second independent review of the code is required.

### Fix round 1 (reviews of the built code, 2026-12-26)

- A replay of a PayPal sale's key with cash / card / bank now warns that nothing was recorded.
- A stock fault during a switch or a review clear is refused (`completion_failed`) and rolls the whole action back.
- A flagged held sale can be cancelled by the owner only; a cancel from the sale page is refused once money landed.
- Counter sales get no customer payment or refund mail.
- A Delivered counter sale with too much money needs the owner's correction.
- An undelivered counter sale can be paid through the QR pay grant only, never through an account view.
- A sale with a refund on its way says so, not "PayPal is checking the payment".
- The "PayPal sales" list shows sales that need attention before paid ones.
- The create rate limit of a QR payer is per QR, so "New QR" starts clean.

## Build notes (2026-12-26): where the build differs from the plan

| # | Plan | Built |
|---|---|---|
| B1 | §7: form errors of the counter sale POST are 400 | They stay **422**, as the counter sale already answered (existing tests). The switch form on the PayPal page answers 400. |
| B2 | §7: status answers 200 with the fragment | **204** when nothing changed (no swap, so a half-typed reference stays). |
| B3 | §8: "Connection lost. Trying again." | No such text. The old state stays and the next poll tries again. |
| B4 | - | `templates/portal/base.html`: htmx swaps a **429** answer, so "Too many checks" is shown. |
| B5 | §4: cash path locks unchanged | One extra advisory lock on every counter sale (`cs:<staff id>`), so the waiting-sale guard of §3.4 cannot be passed by two requests at once. |
| B6 | §7: a dead pay link is 404 | The 404 is a "This QR is no longer valid. Ask the shop." page (`qr_dead.html`) for any `?p=` link that does not work, online-order QR links too, and the same for unknown numbers. |
| B7 | §5: `paypal.js` unchanged | A 404 from create / capture shows the dead-QR text on a counter sale (`data-msg-gone`); a pending payment there says "Show this to the shop", not "we will write to you". |
| B8 | §8: refreshed page says "QR already shown" | Also pushed by the status poll when another tab or till made a new QR: the poll carries `v`, the id of the newest `pay_token_issued` event (never the token or its hash). The poll and the QR buttons share `hx-sync` so a poll in flight cannot remove a fresh image. |
| B9 | §8: strip lists review sales | It also lists a paid sale the owner cancelled but has not refunded yet. |
| B10 | §10: `complete_after_review(order, *, actor)` | It also takes `reason`, kept in the `review_cleared` event. |

Not verified: no real PayPal call (sandbox or live); U11 has no browser test (unit tests cover it).

### Fix round 2 (second review and UI check, 2026-12-26)

- A toast no longer covers Complete sale / Show PayPal QR (above the bar below 1024 px, bottom left from 1024 px).
- The waiting-sale notice offers "Cancel it" on a flagged sale to the owner only.
- A QR spent by a payment PayPal refused in the end is replaced by "A new QR is needed".
- A 404 from capture on a counter sale says "Ask the shop to check the payment. Do not pay again."
- Review and refund states poll every 15 s.
- "Check payment" and "New QR" show the connection / error banner of `nav.js` (`data-nav-problem`) when they fail; switch and cancel are boosted forms and already had it.
- The strip says "Time is over" for a sale past its time that the expiry tick has not reached.
- Unused `with_paypal_csp` removed.
