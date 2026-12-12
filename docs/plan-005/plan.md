# Plan 005 — Cart, checkout & orders
Status: planned · **final** (v2, after adversarial review; owner decisions P1–P4 confirmed) · Created: 2026-12-09 · Requirement: [BRD 01 §5, §6](../BRD/01-storefront.md), [02](../BRD/02-orders-payments.md), [03 §3](../BRD/03-inventory-purchasing.md), [07 §2, §4, §7](../BRD/07-customer-accounts.md), [12 §2–3](../BRD/12-coupons.md) · Decisions: [0003](../decisions/0003-inventory-costing-fifo.md), [0004](../decisions/0004-payments-ledger.md), [0006](../decisions/0006-paypal-verification-gate.md) · Next: [plan-006 PayPal](../plan-006/plan.md)

> **What this plan owns:** the order and the money rules. It defines the cart, the one pricing engine with reservable providers, stock reservation, the order, its **transition table**, and the **payment ledger** with its balance. plan-006 plugs PayPal into this ledger. plan-008 builds the portal screens on these services. plan-010 and plan-011 plug offers and coupons into the pricing engine.
> **Payment bypass rule (D0006):** nothing in this plan can make an A/B order confirmed or paid. Only **verified PayPal money** (plan-006 gate) confirms A/B. Staff money (cash / card / bank) is only accepted where the rules below allow it, through the service, and is reported to the owner.

## Goal and acceptance criteria

### Functional
| # | Criterion |
|---|---|
| F1 | **Server cart.** It lives in the session for guests and in the account for logged-in users (merged on login). The demo drawer UI stays. "+" stops at the available stock ("Disponibili solo N"). |
| F2 | **One pricing engine.** The drawer, checkout, order and PayPal all get the same numbers: lines, subtotal, savings, shipping, total, deposit. Hooks are left for offers (plan-010) and coupons (plan-011). |
| F3 | **Checkout on one mobile page:** contact (pre-filled when logged in), delivery (Standard / Express Florence / Pickup), address (a saved address or a new one, not for pickup), gift note and wrap per line, payment option, summary, terms and privacy consent, **Conferma ordine**. |
| F4 | **Payment options by server rule:** Guest → A · Registered → A, B · Verified → A, B, C. B and C need a **COD-area CAP (taken from the delivery address) or pickup**. C only up to the **pay-later limit (€ 150)**. A hidden option shows the reason. |
| F5 | **Placing an order is one atomic step:** re-quote → check the fingerprint → reserve stock and provider resources (offer qty, coupon use) → create the order and lines with frozen prices → freeze the deposit → order number, guest token and pickup PIN → event. Then A/B go to the PayPal step (plan-006), and C to "In attesa di conferma". |
| F6 | **Statuses only through the transition table** (below). |
| F7 | **Ledger and balance** (D0004): payments, refunds, reversals, reinstatements, credits. `balance = (total − credits) − paid`. The payment status is computed. |
| F8 | **Staff payments** (cash / card terminal with a slip ref / bank transfer with a reference): only on Confirmed, Shipped or Ready orders, amount > 0 and ≤ balance. "Collect & deliver" = exact balance + deliver in one transaction. |
| F9 | **Deliver** needs balance = 0 and no review flag. Pickup also needs the **pickup PIN**. Stock is consumed FIFO, cost and profit are frozen per line, and the `on_delivered` hook fires. |
| F10 | **Expiry:** unpaid New A/B orders expire after 30 min. **Unconfirmed New C orders expire after 48 h** (setting). Both release stock, offer qty and coupon uses. Orders with a PayPal attempt in progress are skipped. |
| F11 | **Tracking page** via the email link (guests too): timeline, lines, ledger summary, balance, the pickup PIN (for pickup orders), and the "Pay balance" slot (plan-006). |
| F12 | **Emails IT/EN:** placed, confirmed, payment received, shipped / ready, delivered, cancelled, expired, rejected, delivery refused. The shop gets an alert on each new order. |
| F13 | **Shop settings** (owner only; **UI built in [plan-017](../plan-017/plan.md)**): shipping fees, free-shipping threshold, Express cut-off and CAPs, COD CAPs, deposit % / min / small-order rule, pay-later limit, A/B expiry minutes, C expiry hours, enabled options (`option_a/b/c_enabled`), open-order limits, deposit default on refused delivery. |

### Transition table (the only way an order changes status)
| From → To | Actor | Guard |
|---|---|---|
| — → **New** | customer (`place_order`) | all the F5 checks |
| New → **Confirmed** (A only) | system `on_payment_recorded` | **verified PayPal money ≥ the frozen order `total`** (> 0), i.e. a full payment. Credits and staff money never count. A deposit (B), a partial payment or pay-later (C) never auto-confirms (decided 2026-12-12). No review flag. |
| New → **Confirmed** (B, C) | staff | the same verified-PayPal guard |
| New → **Confirmed** (C) | staff | no money needed. Order not expired. |
| New → **Rejected** (C) | staff | reason required. Releases everything. |
| New → **Expired** | system job | A/B after the expiry minutes with no in-flight attempt · C after the expiry hours |
| Confirmed → **Shipped** / **Ready for pickup** | staff | no review flag |
| Shipped / Ready → **Delivered** | staff (`deliver` / `collect_and_deliver`) | balance = 0 · no review flag · pickup PIN for pickup |
| Shipped / Ready → **Delivery refused** | staff | reason required. Releases the reservation and revokes Verified. The owner chooses the deposit outcome: **keep** (credit `total − paid`, balance 0) or **refund** (refund + credit). |
| New / Confirmed → **Cancelling** | staff or owner (customer request → staff, plan-007/008) | refused while a PayPal attempt is approved or pending. Voids `created` attempts. |
| Cancelling → **Cancelled** | system | all refunds completed (paid − refunds = 0), then everything is released |
| Cancelling → previous status | owner | abort, reason |
| Delivered → Returned / Partially returned | plan-012 | — |
| anything else | — | **refused** (parametrised test over every pair) |

`needs_review` is a flag, not a status. While it is set, Ship, Ready and Deliver are blocked. Only the owner clears it, and clearing it never writes money.

### Security and integrity (every item has a test)
| # | Invariant |
|---|---|
| O1 | **Server prices only.** The browser sends ids, qty, gift options, delivery, address, payment option, form fields, `checkout_key` and the signed `quote_fingerprint` (used only for comparison, never as a price). Price fields are ignored in the HTMX forms and rejected with 400 in the JSON API. |
| O2 | **Frozen order.** Line snapshots, prices, `offer_line_id`, `coupon_share`, the totals and the deposit are frozen at placement. **No total edits by anyone.** A correction = an owner credit (logged). Σ credits ≤ total. |
| O3 | **No overselling.** One lockable `VariantStock` row per variant (`on_hand`, `reserved`, `damaged`; built by [plan-004](../plan-004/plan.md)) + `StockReservation` rows per order line (`active` → `released` / `consumed`). Reserve checks `on_hand − reserved ≥ qty` after `lock_stock(variant_ids)` (one call, ascending variant id). Release and consume are **idempotent** (the status changes once). `consume_fifo` fails atomically when the lots are short. plan-004 adjustments take the same lock. |
| O4 | **Offer qty and coupon uses are reserved too.** Providers have a pure `quote()` and a locked `reserve(order)` / `release(order)` / `consume(order)`, re-checked under `select_for_update` on the offer line and coupon rows inside `place_order`. A quote may split one product into an offer line + a normal line. |
| O5 | **No hoarding.** Limits are counted per **session, account and IP**: max 3 open unpaid orders. Email is only a soft signal, so an attacker cannot lock out a victim's email. A/B expire after 30 min, C after 48 h, and C needs Verified. Placement is rate-limited. |
| O6 | **Option gating is server-side.** The CAP comes from the chosen delivery address. A saved address must belong to the user (IDOR check). A forged option → 400, nothing created. |
| O7 | **Confirm A/B only with verified PayPal money** (see the table). A staff payment on a New A/B order is **refused**. The owner can switch a New order to option C (logged) when the customer wants to pay another way, and C then follows its own rules. |
| O8 | **Physical steps are guarded:** Ship, Ready and Deliver need no review flag. Deliver also needs balance = 0 re-read under the lock, and the PIN for pickup. Collect & deliver records exactly the balance, never with method PayPal. |
| O9 | **Ledger safety.** Append-only. DB checks: `amount > 0`, kinds, and in this plan `method IN (cash, card_terminal, bank_transfer)` (plan-006 widens it). Staff payments ≤ balance, only on Confirmed / Shipped / Ready, with a bank / card reference. **Manual reversal: owner only, non-PayPal rows only, amount ≤ that row minus earlier reversals.** PayPal corrections go through refunds only (plan-006). Credits: owner or the cancel / refuse / return services only. |
| O10 | **Cancel safety.** A `Cancelling` state blocks all physical steps. Stock is released only when reaching Cancelled. Cancel is refused while a payment is in flight. |
| O11 | **Order access.** Customers see only their own orders. Guest token: 32 random bytes, hashed, constant-time compare. It expires 30 days after a final status (delivered, cancelled, expired, rejected, refused). "Resend link" rotates it. The session grant is per order and expires. `Referrer-Policy: no-referrer`. The token is stripped from the URL. No token → 404. |
| O12 | **No double orders.** `checkout_key` is one-time and bound to the session or user. A replay from another session never sees the order. |
| O13 | **Money maths.** `Decimal`, 2 dp, `ROUND_HALF_UP`, EUR. Property tests on `quote()`. |
| O14 | **Re-price notice.** On submit the server re-quotes and compares with the signed `quote_fingerprint`. If anything differs → 409 with a notice, nothing created, one more click. |
| O15 | **Verified hook safety.** `on_delivered` grants Verified only if the order had **real money paid > 0** (not only credits). A reversal or chargeback on any order revokes Verified (plan-006 calls the hook). Guest orders are linked to an account only after a Google-verified login with an exact normalised email match (logged). |
| O16 | **Emails.** Gift notes and names are escaped. The gift note is **not** included in the guest "placed" email. No PII in logs. |
| O17 | **Audit.** Every transition, staff payment (with reference), credit, reversal, review action and settings change is logged (user, time, reason). Staff money is listed in the owner's daily per-user summary (plan-006 S19). The **residual risk** (a dishonest staff member typing fake cash on a C order) is accepted and controlled by this report. |

## Approach (and rejected alternatives)
- **Service layer.** Views and the portal only call `orders/services.py`, `orders/transitions.py` and `payments/services/ledger.py`. Each service is a short `transaction.atomic()` with `select_for_update()` on the order, and on stock or provider rows when reserving.
- **Pricing engine:** `quote(items, ctx) → Quote` (pure), with providers in a fixed order: **base → offer (plan-010) → coupon (plan-011) → shipping → deposit**. Each provider optionally implements `reserve` / `release` / `consume`. `place_order` calls them inside its transaction.
- **Order before payment:** A/B orders are New / Unpaid with reservations and an expiry. Then plan-006 takes over.
- **One periodic job, `shop_tick`** (every 1 min, cron / systemd): order expiry now. plan-006 registers its PayPal reconcile into the same job. The dead-man alert watches its heartbeat.
- **Stubs for later plans live here:** `on_payment_recorded`, `flag_review`, `clear_review`, `has_payment_in_flight` (returns False until plan-006 replaces it through a registry), `on_delivered`, `on_reversal`. plan-006 and later plans register handlers and **do not edit this plan's files**.

**Rejected:**
- *Cart in localStorage:* breaks O1 and O3.
- *Order created after payment:* reservation and price could not be guaranteed.
- *Stored paid or status-of-payment columns:* they drift from the ledger.
- *Owner total edit:* breaks frozen lines and coupon shares. Credits are used instead.

## Work packages (non-overlapping files)
| WP | Owner files | Content |
|---|---|---|
| **WP1 Settings & shipping** | `shop/models.py`, `shop/services/settings.py`, `shop/migrations/*` | **Tables are built by plan-017** (`ShopSettings`, `ShippingMethod`, `CapZone`, screens, services). plan-005 only adds the remaining fields with additive migrations (`ab_expiry_minutes`, `c_expiry_hours`, `max_open_unpaid`, `refused_deposit_default`, `ShippingMethod.cost_to_shop`, `carrier`) and reads settings through `apps.shop.selectors`. |
| **WP2 Pricing engine** | `orders/pricing.py`, `orders/pricing_providers.py`, `orders/fingerprint.py` | `quote()`, provider interface (quote + reserve / release / consume), base / shipping / deposit providers, signed fingerprint |
| **WP3 Cart** | `cart/*`, `static/js/cart.js`, `templates/cart/*` | Server cart, stock cap, merge on login, drawer partials |
| **WP4 Models** | `orders/models.py`, `payments/models.py` (base), migrations, read-only admins | `Order`, `OrderLine`, `OrderEvent`, `Payment` (base), `OrderCredit`. Postgres sequence for order numbers. |
| **WP5 Transitions & services** | `orders/transitions.py`, `orders/services.py`, `orders/rules.py`, `orders/hooks.py`, `payments/services/ledger.py` | The transition table as data + guards, `place_order`, `confirm`, `reject`, `ship`, `ready`, `deliver`, `collect_and_deliver`, `refuse_delivery`, `start_cancel`, `finish_cancel`, `abort_cancel`, `expire_due`, `balance()`, `record_staff_payment`, `record_credit`, `reverse_staff_payment`, the hook registry |
| **WP6 Stock reservation (on plan-004's primitives)** | `stock/models_reservations.py` or the plan-004 `models.py` (per plan-004: `StockReservation`, `OrderLineLot`, new nullable `StockMovement.order_line` FK, the `sale_out` kind by replacing CHECK `stk_move_shape`), `stock/services/reservations.py`, a stock migration that depends on `orders.0001` (string FKs to `orders.OrderLine`, no Python import of orders) | `reserve`, `release`, `consume_fifo` (idempotent), built on plan-004's `lock_stock`, `take_fifo` and `movements.record`. `reserve` raises `reserved` under the `VariantStock` lock. `consume_fifo` calls `take_fifo(stock, qty, from_reserved=qty)` so `reserved` and `on_hand` fall in one statement, then writes one `OrderLineLot` per lot with `unit_cost` copied. It registers a reservation check with `stock.checks.register_check` and a delete blocker for variants on open orders (`catalogue.hooks`). **plan-004 owns `VariantStock`, the lots and the primitives; plan-005 does not redefine them.** |
| **WP7 Checkout UI** | `orders/views/checkout.py`, `orders/forms.py`, `templates/checkout/*`, `static/js/checkout.js` | Page, options with reasons, re-price notice, consent, waiting / thank-you pages. **No fake pay button.** |
| **WP8 Tracking & emails** | `orders/views/tracking.py`, `orders/tokens.py`, `orders/emails.py`, `templates/emails/orders/*`, `templates/orders/tracking.html` | Token link → grant, resend with rotation, PIN, emails on commit |
| **WP9 Job** | `shop/management/commands/shop_tick.py`, `shop/tick_registry.py` | `shop_tick` + heartbeat. Expiry is registered. |
| **WP10 Tests** | `orders/tests/*`, `cart/tests/*`, `payments/tests/test_ledger*.py`, `stock/tests/test_reservations.py` | T01–T34 |

## Data / migrations
```text
ShopSettings (singleton): free_shipping_threshold, deposit_pct, deposit_min, deposit_full_below,
  pay_later_limit (150), ab_expiry_minutes (30), c_expiry_hours (48),
  option_a_enabled / option_b_enabled / option_c_enabled (plan-017), max_open_unpaid (3), refused_deposit_default (keep|refund)
ShippingMethod(code standard|express|pickup, fee, cost_to_shop, cutoff_time, active) · CapZone(kind express|cod, cap)

VariantStock (one per variant, lock row; owned by plan-004): on_hand, reserved, damaged
StockReservation (plan-005): order_line, variant, qty, status active|released|consumed, changed_at
OrderLineLot (plan-005): order_line, lot, qty, unit_cost (copied at consumption), returned_qty

Cart / CartItem (product, qty, gift_note ≤ 200, gift_wrap)
Order: number (Postgres sequence → "NR-2026-000123"), user (null), email, name, phone, language,
  address snapshot + address_id (null), delivery_method, payment_option A|B|C, status, previous_status (for abort),
  needs_review + review_reason, subtotal, savings, shipping_fee, total, deposit_amount (frozen),
  access_token_hash, token_expires_at, pickup_pin_hash, checkout_key (unique, + session/user binding),
  consent versions, expires_at (New only, cleared on confirm), timestamps per status
OrderLine: order, product (PROTECT), snapshot name_it / name_en / sku, qty, list_price, unit_price,
  offer_line (null), coupon_share (0), gift_note, gift_wrap, cost_total (null), profit (null)
  (no unique (order, product): an offer line and a normal line may coexist)
OrderEvent: order, type, from, to, user, reason, data, at
Payment (base): order, kind payment|refund|reversal|reinstatement, method, amount > 0, reference,
  related_payment (for reversals), recorded_by, initiated_by, note, created_at
  CHECK method IN (cash, card_terminal, bank_transfer)  ← plan-006 migration widens to paypal + its rules
OrderCredit: order, amount > 0, reason, created_by, created_at  (service guard: Σ credits ≤ total)
```

## API / endpoints
| Method & path | Who | Request | Response |
|---|---|---|---|
| Cart `GET /cart/`, `POST /cart/items/`, `PATCH /cart/items/<id>/`, `DELETE …` | session | `{product_id, qty, gift_note?, gift_wrap?}` | Drawer partial / JSON quote |
| `GET /checkout/` · `POST /checkout/quote/` | non-empty cart | delivery, address id or fields, option | Page / re-quoted summary + new signed fingerprint |
| `POST /checkout/` | same + CSRF + rate limit | form + `checkout_key` + `quote_fingerprint` | 302 → PayPal step (A/B) or waiting page (C) · 409 re-price notice / stock gone |
| `GET /order/<number>/?t=<token>` | token or owner account | — | Tracking page (grant set, token stripped) |
| `POST /order/<number>/resend-link/` | anyone (rate-limited, generic reply) | email | Sends a new rotated link to the order email |
| Portal services | staff / owner per the table | — | UI in plan-008 |

## UI (pages, states)
- **Drawer:** old / new prices, qty capped, savings, free-shipping progress.
- **Checkout states:** normal · re-price notice · option hidden with a reason · item sold out (removed) · validation errors · submitted (disabled, idempotent).
- **After submit:** A/B → payment step. Until plan-006 is built it shows "Pagamento non ancora disponibile", and there is **never a fake pay button**. C → "Ordine ricevuto, ti contatteremo".
- **Tracking:** timeline, lines, "Pagato € X · Da pagare € Y", PIN for pickup, Pay-balance slot.

## Risks
| Risk | Mitigation |
|---|---|
| Deadlocks | Global lock order (from plan-004): order → `VariantStock` rows by variant id (one `lock_stock` call) → lots (inside `take_fifo` / `put_back`) → damaged lots → provider rows by id. Short transactions. |
| Bots hoarding stock | O5 limits per session / account / IP, rate limit, short expiry. Captcha later if needed. |
| Rounding drift | One engine, frozen quote, PayPal uses the stored amount |
| plan-004 not built yet | plan-004 Build A (stock core and primitives) must exist before WP6. Build B must be live before plan-005 goes live. |
| Dishonest staff with fake cash | Accepted residual risk. Reference required, owner daily per-user report, owner-only reversals, audit log. |
| Email failures | On-commit send, logged retries, never block the order |

## Verification
**Automated:** `ruff check . && pytest cart orders payments stock -q`. Concurrency tests on **PostgreSQL** (`TransactionTestCase` + threads).

| Test | Proves |
|---|---|
| T01 price / total / deposit / discount fields in requests → no effect (HTMX) / 400 (API) | O1 |
| T02 `quote()` property tests · T03 drawer = checkout = order numbers | O13, F2 |
| T04 two buyers, last unit, parallel → one order · T05 double release (expire then cancel) → stock unchanged · T06 adjustment racing a reservation → consistent · T07 `consume_fifo` with short lots → rollback | O3 |
| T08 two buyers, last offer-qty unit, parallel → one gets the offer price (provider-reserve double for now) | O4 |
| T09 4th open unpaid order per session / account / IP → refused · email-only collision does not block the victim · rate limit | O5 |
| T10 forged option B/C · C above € 150 · B/C to a non-COD CAP · another user's saved address id → 400 / 404 | O6 |
| T11 parametrised: every (from, to, actor) not in the table → refused | F6 |
| T12 an owner credit = total on a New A order → **not confirmed** · T13 staff cash on a New A/B order → refused | O7 |
| T14 Ship, Ready or Deliver with `needs_review` → refused · Deliver with balance > 0 → refused · pickup without or with a wrong PIN → refused | O8 |
| T15 collect & deliver: exact balance in cash → Delivered · wrong amount or method paypal → refused | O8 |
| T16 staff payment > balance / no reference for bank → refused · update / delete Payment → refused · reversal by staff → 403 · owner reversal of a PayPal row → refused · reversal > row → refused | O9 |
| T17 balance formula over every row kind → correct payment status · Σ credits > total → refused | F7, O2 |
| T18 start_cancel with an in-flight attempt → refused · in Cancelling: ship / deliver refused · finish only after the refunds · abort → back | O10 |
| T19 refuse delivery: keep → credit, balance 0, Verified revoked · refund → refund + credit | table |
| T20 C unconfirmed after 48 h → Expired + releases · reject → releases | F10 |
| T21 A/B expiry after 30 min · in-flight attempt skipped (hook double) | F10 |
| T22 tracking: no token / wrong / expired / another user → 404 · resend rotates the old token (old one → 404) · grant scoped to one order · no-referrer header | O11 |
| T23 same `checkout_key` from another session → no access, no second order | O12 |
| T24 fingerprint mismatch (price changed) → 409, nothing created | O14 |
| T25 `on_delivered` grants Verified only with real money paid > 0 · reversal hook revokes it · guest-order linking only after a verified login with an exact email | O15 |
| T26 gift note with HTML or a link → escaped, absent from the guest placed email | O16 |
| T27 settings change by staff → 403 · owner → logged | F13, O17 |
| T28 Express rules (CAP, cut-off) · pickup hides the address and allows B/C | F3, F4 |
| T29 cart merge on login capped at stock · T30 order numbers unique under concurrency | F1 |
| T31 emails on commit, in the order's language, none on rollback | F12 |
| T32 `shop_tick` heartbeat written · registry runs the registered jobs | Approach |
| T33 happy path C: place → confirm → ship → collect & deliver · T34 happy path pickup with PIN | F1–F12 |

**Manual check** (`.x/.test/plan-005-manual.md`): at 360 px: stock cap in the drawer, guest sees only A, Registered A + B, Verified A + B + C, non-Florence CAP hides B/C with a reason, double-tap submit, tracking link in a private window then resend (old link dead), devtools price edit has no effect.

**Review gate:** done (v2). `security-auditor` + `reviewer` after the build.

## Owner decisions (confirmed 2026-12-09)
| # | Question | Decision |
|---|---|---|
| P1 | Refused delivery: keep the deposit or refund it? | **Approved: keep** (covers the shipping cost). The owner can choose per order. |
| P2 | How long may a C order wait for confirmation? | **Approved: 48 hours**, then it expires |
| P3 | Counter sale (BRD 02 §8) | **Approved:** in scope for plan-008. It must use `collect_and_deliver` rules: exact amount, non-PayPal, logged. |
| P4 | Customer "Request cancellation" | **Approved:** button in plan-007 (My orders), approval in plan-008 (→ `start_cancel`) |

## Hand-off notes from plan-017 (settings; they override earlier wording)
- **A4 Deposit formula:** `deposit = min(total, max(round_half_up(total × deposit_pct / 100), deposit_min))`; if `total ≤ deposit_full_below` then `deposit = total`; a deposit is never 0 (option B needs `deposit_min ≥ 1.00`).
- **A5 (superseded 2026-12-12):** `auto_confirm_on_deposit` no longer exists. Auto-confirm is a fixed rule: a verified full PayPal payment only.
- **A5 Never re-check for existing orders:** plan-005 and plan-006 never re-check `option_*_enabled`, the CAP lists or `pay_later_limit` for an order that already exists.
- **A6 Option B / C allowed** only if the delivery is Pickup, or Express and the CAP is in `express_caps ∩ cod_caps` (decision D1). Empty lists mean not allowed.

## Hand-off notes from plan-004 (stock; they override earlier wording)
- **Naming:** `ProductStock` is now `VariantStock`; stock is locked by **variant id**, not product id. `StockReservation` and `OrderLineLot` use `variant` / `order_line`. Cart, `OrderLine` and the other plan-005 tables follow the v2.1 product → variant rename (data-model §13).
- **WP6 is built on plan-004's primitives.** `lock_stock(variant_ids)` is called once per transaction with the full id set (a later call asking for a lower, unheld id raises `LockOrderError`). `take_fifo(stock, qty, *, supplier_id=None, from_reserved=0)` is the only way to take lots; consume passes `from_reserved=qty`. Counters are changed only through these primitives (F() updates), never by `save()` of a separately fetched row.
- **What plan-005 adds to the stock app:** `StockReservation`, `OrderLineLot` (+ `returned_qty`), `StockMovement.order_line` (nullable FK) and the `sale_out` kind (replace the `stk_move_shape` CHECK), and `reserve / release / consume_fifo` in `apps/stock/services/reservations.py`. The stock migration depends on `orders.0001`.
- **Checks and blockers:** register a reservation check (`reserved = Σ active StockReservation`) with `stock.checks.register_check`, and a variant-delete blocker for variants on open orders.
- **Counter sale** (plan-008) consumes through `consume_fifo`.
- **L9 migration rule:** a migration must not write stock rows and ALTER stock tables in the same transaction (PostgreSQL refuses ALTER TABLE with pending trigger events from the deferred constraint trigger). Use separate migrations.
- **Order of builds:** plan-004 Build B (adjustments, damaged stock, alerts) must be live before plan-005 goes live.

## Change log
- v2 (2026-12-09), after the adversarial architect review:
  - New statuses Cancelling and Rejected, and the full transition table.
  - A/B are confirmed only by verified PayPal money; credits and staff cash never count.
  - The review flag blocks the physical steps.
  - Delivery refused is defined (keep or refund the deposit).
  - Provider reservations for offer qty and coupon uses.
  - Concrete stock-reservation contract with idempotent release.
  - Owner reversals only on non-PayPal rows.
  - Signed quote fingerprint, C expiry, pickup PIN, token rotation.
  - Hook registry so that plan-006 does not edit plan-005 files, and one `shop_tick` job.
  - The total edit is dropped (credit instead). Tests T01–T34.
