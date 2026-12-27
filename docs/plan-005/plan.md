# Plan 005 — Cart, checkout & orders
Status: planned · **v2.2 draft** (2026-12-13; the sections "v2.1 amendments" and "Review amendments v2.2" at the end override everything above them, v2.2 wins over v2.1; needs a new independent review and owner approval before building; v2 was reviewed and P1–P4 confirmed) · Created: 2026-12-09 · Requirement: [BRD 01 §5, §6](../BRD/01-storefront.md), [02](../BRD/02-orders-payments.md), [03 §3](../BRD/03-inventory-purchasing.md), [07 §2, §4, §7](../BRD/07-customer-accounts.md), [12 §2–3](../BRD/12-coupons.md) · Decisions: [0003](../decisions/0003-inventory-costing-fifo.md), [0004](../decisions/0004-payments-ledger.md), [0006](../decisions/0006-paypal-verification-gate.md) · Next: [plan-006 PayPal](../plan-006/plan.md)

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


## v2.1 amendments (2026-12-13; these override anything above)
Written against the real code after plan-004 (scout facts, 2026-12-13). Items marked **Q** need an owner answer; a default is given.

### V1. Variants, not products (D0007)
- Cart items, order lines, `StockReservation`, `OrderLineLot` all point to **`catalogue.Variant`** (PROTECT). `OrderLine` snapshots `product_name_it/en`, `variant_label` (the option values, IT/EN) and `sku`.
- `Variant.price` can be null and `active` needs a price. **Only an active variant with a price, of an active product, can be bought.** `quote()` refuses anything else with a clear line error (the item is dropped from the cart with a notice, same as sold out).
- `list_price` = `compare_at_price` if set, else `price`; `unit_price` = `price` (offers change it later, plan-010). Savings = Σ (list − unit) × qty.
- Available to sell = `stock.selectors.available_for(variant_ids)` (`on_hand − reserved`). No new stock read is written.

### V2. Apps and layers (the code is now the source)
- **One new app `orders`** holds the `cart` package, pricing engine, `Order`, `OrderLine`, `OrderLineCost`, `OrderEvent`, the **base ledger** (`Payment`, `OrderCredit`), transitions, tokens and emails. data-model §6 and §7 are the column source; the separate `cart` app and `payments` base are merged into `orders` to keep one-way imports simple. plan-006 adds the app **`payments`** (PayPal tables, gate, API) **above** `orders` and registers hooks into it.
- import-linter layers become: `portal | storefront > payments > orders > stock > catalogue > notify > shop > accounts > audit > core` (`payments` is added when plan-006 is built; until then `portal | storefront > orders > stock …`).
- `orders` talks to `stock` through plan-004 primitives only (`lock_stock`, `take_fifo`, `put_back`, `movements.record`, `available_for`). `stock` never imports `orders` (string FK `StockMovement.order_line`; its migration depends on `orders.0001`).
- `orders` registers: a **catalogue delete blocker** (variants on open orders), a **`stock.checks` check** (`reserved = Σ active StockReservation`), and its tick tasks.
- **`StockReservation` and `OrderLineLot` live in `apps/stock`** as written in WP6. L9 rule applies (no stock row writes and ALTER in one migration).

### V3. Columns and rules taken from data-model §6 / §7 (v2.1 list)
`Order.channel online|store` · `shipping_cost_to_shop` (owner-only) · cost moved to **`OrderLineCost`** (owner-only, filled at delivery) · `pay_token_*` (15 min, plan-006 F9) · `cancel_requested_at` + reason · `CHECK total > 0` · `CHECK 0 ≤ deposit_amount ≤ total` · `Payment.related_payment` (not `related_capture`) · `Payment.reference` required for card / bank.
- **Closing rule:** Cancelled, Expired, Rejected and Delivery refused write a closing `OrderCredit` of `amount_due − paid`, so the balance is exactly 0. **`expire_due` and `reject` refuse (and flag the owner) while `paid ≠ 0` or `needs_review` is set.**
- `record_manual_refund` (owner, non-PayPal paid only, always with a credit). Transition row **Cancelling → New (abort)**. Release stock on Rejected and Delivery refused. **Counter sale (`channel = store`)** has no New state: the service creates it already Delivered through the `collect_and_deliver` rules (plan-008 builds the screen).
- Partially returned / Returned rows are added by plan-012.

### V4. Settings: what exists and what plan-005 adds
- **Already built (plan-017):** `ShopSettings` (free-shipping threshold, deposit %, min, full-below, pay-later limit, `option_a/b/c_enabled`), `ShippingMethod` (fee, cut-off, active), `CapZone` (Express and COD postcode lists), and the pure `shop.rules.deposit_for()`. **Reuse them; do not recompute.** Shipping fees live on `ShippingMethod`; there is no COD fee (Satispay and the demo COD fee in `app.js` are out of scope).
- **plan-005 adds (migration `shop.0004`, plus `PaymentsInput` and the Payments form, extended through plan-017's service pattern with a log row and stale-edit check):** `ab_expiry_minutes` (30), `c_expiry_hours` (48), `max_open_unpaid` (3), `refused_deposit_default` (`keep`). `ShippingMethod.cost_to_shop` and `carrier`. The return / review fields in data-model §5 belong to plans 012 / 013.

### V5. Customer level and addresses (plan-007 does not exist yet)
- The code has **no `CustomerProfile`, no `Address`, no Verified level, no guest linking.** plan-005 adds only what money needs: `accounts.CustomerProfile(user 1:1, verified, verified_at, verified_source)` (migration in `accounts`), `accounts.selectors.customer_level(user)` → guest / registered / verified, and the services `grant_verified(user, source)` / `revoke_verified(user, reason)` (logged), called from the `on_delivered` and `on_reversal` / `refuse_delivery` handlers (O15).
- **Saved addresses and guest-order linking move to plan-007.** Until then checkout takes the address inline (snapshot on the order). The "saved address belongs to the user" IDOR check (O6, T10) and the linking half of O15 / T25 are tested in plan-007.

### V6. Build split
| Build | Content | Needs |
|---|---|---|
| **A: backend** | WP1 (settings fields), WP2 pricing, WP4 models, WP5 transitions and services, WP6 reservations, WP9 jobs, ledger, level services (V5), the rate limiter (V7), tests T01–T08, T11–T21, T23–T25 (no linking), T27, T30, T32 and the pricing / ledger property tests | plan-004 (done) |
| **B: storefront side** | WP3 cart (server cart, merge on login, endpoints), drawer partials, header cart icon, WP7 checkout, WP8 tracking, emails, shop new-order alert, T09, T10 (no saved address), T22, T26–T29, T31, T33–T34, manual check, e2e at 360 / 390 / 768 / 1280 + Lighthouse | Build A and **plan-003** (product page and shop pages that host the add-to-cart button) |
- **Q1 (owner): build order.** Default: **Build A now → plan-003 storefront → Build B.** Reason: the storefront is only a placeholder today, so there is no product page to add an item from. The add-to-cart button is a template include `storefront/partials/add_to_cart.html` that plan-003 uses. Other option: build a minimal product page inside Build B (more work now, thrown away later).
- `shop_tick` already exists (`apps/core`, advisory lock, `tick_registry.register(name, func, every, max_age, timeout)`). **WP9 only registers** `expire_due` (every 1 min, max_age 10) from `orders` `AppConfig.ready()`. No new command.

### V7. Rate limiting (nothing exists)
No throttle library is installed (only allauth limits). O5 and the placement limit use a small helper `apps/core/ratelimit.py` over the existing `DatabaseCache` (fixed window, key = scope + IP or session hash, atomic `cache.add` + `incr`). IP comes from the trusted-proxy setting already used by allauth. The three open-order counts (session, account, IP) are real DB counts, not cache.

### V8. Emails and alerts (existing `notify`)
- Use `notify.services.notify(template, channel, user, to_address, context, language, dedupe_key)`; templates in `templates/notify/order_*/{email.html,email.txt,email_subject.txt,telegram.txt}`. Customer mails go to the order email with the order language (guests have no user). Dedupe keys: `order-<id>-<event>`.
- Shop alert for a new order: Telegram to **every active owner and staff user** (same audience as the low-stock digest), email fallback is built into `notify`.
- Messages sent inside the transaction are only queued (outbox), so rollback sends nothing (T31).

### V9. Other facts that change wording above
- Money maths and `deposit_for()` already exist in `shop.rules`; plan-005 adds `orders/pricing.py` for the rest.
- PDF receipt (BRD 02 §7, "Payment received"): **Q2 default: not in plan-005.** It is sent with the payment-received email by plan-006 / plan-008, after the owner confirms the receipt wording.
- `StockMovement` gets `order_line` and the `sale_out` kind: replace CHECK `stk_move_shape` in a migration (no data change).
- Tests for concurrency run on PostgreSQL (`TransactionTestCase` + threads) as in plan-004.

### Open questions for the owner
| # | Question | Default |
|---|---|---|
| Q1 | Build order | Build A → plan-003 → Build B |
| Q2 | PDF receipt in plan-005? | No, with the payment email later |


## Review amendments v2.2 (independent adversarial review of v2.1, 2026-12-13; these override everything above)
Result of the review: 3 Blocker, 18 Major, 10 Minor, all accepted. Numbers V10+ continue v2.1.

### V10. Confirm rows (replace the three "→ Confirmed" rows of the table) [Blocker]
`paypal_net = Σ paypal payment − Σ paypal refund − Σ paypal reversal + Σ paypal reinstatement` (rows with `method = 'paypal'` only; credits and non-PayPal rows never count).
| From → To | Actor | Guard |
|---|---|---|
| New → Confirmed (A) | system `transitions.try_auto_confirm(order)` | option A · status New · no review flag · `paypal_net ≥ total` and `> 0` |
| New → Confirmed (B) | staff | `paypal_net ≥ deposit_amount` (> 0) · no review flag |
| New → Confirmed (C) | staff | no money needed · no review flag · `now() < expires_at`, re-read under the order lock |
The system **never** confirms B or C, even when PayPal covers the whole total (deposit = total, deposit + balance, C paying through "Pay balance"). `try_auto_confirm` lives in `orders/transitions.py`; plan-006 only calls it through `on_ledger_changed` and has no confirm rule of its own. plan-006 S10 / F2 and process-flows §1 are aligned to this.
Tests: T12b B with deposit = total → stays New · T12c C fully paid by Pay balance → stays New · T12d staff confirm B with `paypal_net` = deposit − 0.01 → refused · T12e A capture 100 + reversal 100 → not confirmed.

### V11. Consume / release contract [Blocker]
- **Consume** flips reservations with one `UPDATE stock_stockreservation SET status='consumed', changed_at=now() WHERE order_line_id = ANY(%s) AND status='active' RETURNING order_line_id, variant_id, qty` and passes **that row's qty** as `from_reserved`. A line with no active reservation → `ReservationMissing` (409), nothing written. **No fallback to `from_reserved = qty`.**
- **Release** lowers `reserved` by the Σ qty of the rows it actually flipped (`RETURNING`), so a second release changes nothing.
- **Store orders (counter sale)** have no reservations: `sell_unreserved(lines)` → `take_fifo(stock, qty, from_reserved=0)`, which refuses units reserved by other orders.
- **Stock migration** replaces `stock_check_variant` so it also requires `reserved = Σ qty of active StockReservation`, and adds a deferred constraint trigger on `stock_stockreservation`, so drift fails at COMMIT. It writes no rows (L9).
- Tests: counter sale of 2 with on_hand 5 / reserved 5 → ShortStock, reserved still 5 · consume of a released line → 409 · double release → unchanged.

### V12. Abort of a cancel [Blocker] (replaces the "Cancelling → previous status" row and V3's "→ New")
`Cancelling → previous_status (New or Confirmed)` | owner, reason. Allowed **only if no Payment row of any kind and no OrderCredit was written after the `cancelling` OrderEvent** (checked under the order lock); otherwise 409 "Refunds were already made: finish the cancel". If the previous status is New, `expires_at` is reset to now + the option's window. Test T18b.

### V13. Deposit received (B) [Major]
When `on_ledger_changed` sees option B, status New and `paypal_net ≥ deposit_amount`, it sets `expires_at = now + c_expiry_hours` once (OrderEvent `deposit_received`) and alerts staff "B order waiting for confirmation" (Telegram, dedupe `order-<id>-deposit`). After that window `expire_due` refuses (paid ≠ 0), flags the owner once, and skips flagged orders later. Test T21b.

### V14. Credits on New orders, `clear_review` [Major]
Owner credits are **refused on New orders** (409 "Switch to C or cancel"); on New orders credits come only from the closing services. `clear_review` (owner) ends with `try_auto_confirm(order)` in the same transaction and still writes no money. plan-006 S18 "Accept & confirm" is `clear_review`. Test T12f.

### V15. `close_with_credit` and finishing a cancel [Major]
`close_with_credit(order, status)` under the order lock: `due = amount_due − paid`; `due > 0` → one OrderCredit(due, reason = status); `due = 0` → no row; `due < 0` or `paid < 0` → the transition is refused and `flag_review('overpaid')`.
- **Cancelling → Cancelled** guard: `paid = 0` and no refund attempt pending (not "paid − refunds", which double counts). `try_finish_cancel(order)` runs from `on_ledger_changed` after every Payment insert, and inside `start_cancel` when `paid = 0` already, so that order goes Cancelling → Cancelled in the same transaction.
- **Delivery refused** always closes with `close_with_credit`. "Refund" means the owner refunds afterwards; each refund carries an equal credit (plan-006 S17), so Σ credits ends ≤ total. Recording a verified PayPal refund is never blocked by the Σ credits guard: the credit is capped at `total − Σ credits` and the order is flagged.
- Test T19b: "keep" on a fully paid order writes no credit; overpaid → refused and flagged.

### V16. Hooks (complete list) [Major]
plan-006 registers them; plan-005 never imports `payments`: `has_payment_in_flight(order)` (default False; a Django system check fails if `apps.payments` is installed and no handler is registered) · `void_open_attempts(order, reason)` (called under the order lock by `start_cancel`, expire, reject, `refuse_delivery`, `switch_to_c`) · `on_ledger_changed(order)` (plan-005 runs `try_auto_confirm`, the deposit step and `try_finish_cancel`) · `on_delivered(order)` · `on_reversal(order)`. Selector `orders.selectors.can_view(request, order)` is the one access check (account owner or session grant); plan-006 attempt endpoints use it.
plan-006 status rules: create / capture return 409 **without calling PayPal** unless the status is New (A `full` / B `deposit` only), Confirmed, Shipped or Ready; purpose `balance` only on Confirmed, Shipped or Ready. Test T18d.

### V17. D2 and `switch_to_c` [Major]
- Row `New / Confirmed → Cancelling`: **staff only when `paid = 0`**, owner always; no attempt approved or pending; voids created attempts; if `paid = 0` the same transaction continues to Cancelled (release + `close_with_credit`). Test T18c.
- `switch_to_c(order, *, actor, reason)`: owner only · status New · option A or B · D1 still holds (Pickup, or Express with the CAP in express ∩ cod) · no approved or pending attempt (created ones are voided). Sets `payment_option='C'` and `expires_at = now + c_expiry_hours`; OrderEvent `option_switched`; ActivityLog with reason. Verified and `pay_later_limit` may be overridden (D7). plan-006 does not re-check the account level for balance attempts on a switched order. Test T35.

### V18. Hoarding [Major]
- New settings `max_line_qty` (default 10) and `max_order_units` (default 30); `quote` and `place_order` refuse above them (this also bounds the money columns).
- **Strikes:** 3 or more orders that expired unpaid within 24 h for the same IP key, account or normalised email → placement refused for 24 h with a generic message.
- **IP key:** the IPv4 address or the IPv6 /64, salted with `audit.hash_ip`.
- **Race guard:** `place_order` takes `pg_advisory_xact_lock(hashtext('ordlim:'||key))` for each key in sorted order (lock-order step 0), then counts and inserts in the same transaction. Session limits stay only as a double-click guard.
- Tests T09b (line cap), T09c (4 parallel placements from one IP → exactly `max_open_unpaid`), T09d (IPv6 /64).

### V19. Rate limiter (replaces V7) [Major]
`DatabaseCache.incr` is not atomic and culls keys when full, so it is not used. `apps/core/ratelimit.py` uses its own table `core.RateBucket(key char(64), window_start timestamptz, count int, PK (key, window_start))` with one statement `INSERT … ON CONFLICT (key, window_start) DO UPDATE SET count = core_ratebucket.count + 1 RETURNING count`.
- The view calls it **before** the service transaction (assert `not connection.in_atomic_block`). Every applicable scope is checked (IP key, session, account); over any one → refuse.
- Limits: `POST /checkout/` 10 / 10 min per IP key and 5 per session · `/checkout/quote/` 60 / 10 min · resend-link 3 / h per IP key and per order. A tick task prunes rows older than 2 days.
- Set `CACHES['default']['OPTIONS'] = {'MAX_ENTRIES': 100000}` so allauth's login limits are not culled. The caller passes the key it computed (core does not import audit).
- Tests T36: 20 parallel hits → count 20; after 1,000 unrelated keys the IP counter is still there.

### V20. Order columns for limits and binding [Major]
Add `placed_ip_key` (char 64), `placed_session_hash` (char 64; hash of a random `cart_id` kept in session **data**, which survives `cycle_key` at login), `created_by` (FK User, null; staff author of store orders). Partial indexes `(placed_ip_key) WHERE status='new'`, `(placed_session_hash) WHERE status='new'`, `(user_id) WHERE status='new'`. Both hashes are blanked 90 days after a final status. The per-account count only counts orders placed **while logged in** (not guest orders linked later), so nobody can lock a victim out with guest orders under the victim's email.

### V21. Pickup PIN [Major]
6 digits, **derived, not stored**: `int(HMAC_SHA256(PICKUP_PIN_KEY, f"{order.pk}:{order.pin_version}"), 16) % 10**6`, zero-padded, checked with `hmac.compare_digest`. Shown on the tracking page and in the Ready email (pickup orders only). 5 wrong tries per order (counted on the order under the lock) → deliver blocked and the owner alerted; the owner resets with `pin_version += 1` (logged). Resend-link also bumps `pin_version` for a pickup order not yet Delivered. Columns: `pin_version smallint`, `pin_failures smallint` (replace `pickup_pin_hash`). Test T38.

### V22. Guest access hardening [Major]
- The session grant stores `{order_id: (token_hash_prefix_16, expires_at)}` and each request compares the prefix with the current `access_token_hash`, so a rotation ends every old grant.
- `resend-link` rotates and sends **only if the posted email equals `order.email`** (normalised, `compare_digest`); at most 1 rotation per order per 10 min and 5 per day; every case gets the same generic reply and timing.
- Ops: Caddy log filter drops the `t` query parameter; Sentry `before_send` strips it; a tick task blanks `context.url` of sent `order_*` outbox rows after 7 days.
- Tests T22b (old grant after resend → 404), T22c (wrong email → no rotation, same response).

### V23. Cart ownership [Major]
Routes use the **variant id**: `POST /cart/items/ {variant_id, qty, gift_note?, gift_wrap?}`, `PATCH|DELETE /cart/items/<variant_id>/`. Every lookup is `CartItem.objects.get(cart=current_cart(request), variant_id=…)`; anything else is 404. `CartItem.variant` is `on_delete=CASCADE`. Test T29b.

### V24. Cost never reaches staff [Major]
`shipping_cost_to_shop` moves out of `Order` into owner-only `orders.OrderCost(order 1:1, shipping_cost_to_shop, computed_at)` next to `OrderLineCost`. `OrderEvent.data`, ActivityLog data, emails and Telegram contexts never contain cost, profit, `unit_cost` or `cost_to_shop`. Staff selectors return `.values()` or DTOs without those tables (plan-004 H6). Test T37: render every staff order page and fragment and the new-order Telegram alert with a unique cost string and `string_if_invalid='INVALID%s'` → absent.

### V25. Stock API shape, lock order, expiry isolation [Major]
```
@dataclass(frozen=True) class LineQty: order_line_id: int; variant_id: int; qty: int
reserve(lines: Sequence[LineQty], stocks: dict[int, VariantStock]) -> None   # sums qty per variant first
release(order_line_ids, stocks) -> int
consume(order_line_ids, stocks, *, user) -> list[LotTaken]                    # V11
sell_unreserved(lines, stocks, *, user) -> list[LotTaken]                     # store orders only
```
`stock` never imports `apps.orders`. The orders service calls `lock_stock(all variant ids of the order)` **once**, after the Order row lock, and passes the dict. **Complete lock order:** 0 advisory order-limit locks · 1 Order row · 2 VariantStock rows (one call) · 3 lots · 4 damaged lots · 5 offer lines, then coupon rows, by id · 6 Payment and RefundAttempt rows of that order · 7 CustomerProfile.
`expire_due` selects the due ids, then runs **one transaction per order** with `select_for_update(skip_locked=True)`, re-checks status and `expires_at` under the lock, catches errors per order (log, flag once, skip flagged orders next time) and carries on. Portal bulk actions (plan-008) are one transaction per order.
Tests: two lines of one variant over the limit → 409, not 500 · delivering lines [9, 4] → no `LockOrderError` · reversed variant sets delivered in parallel → no deadlock · `expire_due` continues past a failing order.

### V26. Ledger schema is complete in plan-005; no upward FKs [Major]
- `orders.Payment` is created with **every data-model §7 column** (PayPal ones null) and all its CHECKs: `method='paypal' ⇒ recorded_by IS NULL AND a PayPal id is set` · `method<>'paypal' ⇒ all PayPal ids NULL` · kind/method id rules · the partial uniques · `reference ~ '\S'` for card_terminal and bank_transfer. **plan-006 adds no column or CHECK to `orders` tables.**
- plan-005 code writes only non-PayPal rows (`StaffMethod` enum). An import-linter `forbidden` contract stops `apps.portal` and `apps.storefront` importing `apps.orders.services.ledger_paypal`; only `apps.payments` calls it.
- Upward links become **reverse FKs owned by the higher app**: `PaymentAttempt.payment` (1:1), `RefundAttempt.credit`, `ReturnLine.credit`, `OfferUse.order_line`, `CouponUse.order`. Dropped from `orders`: `Payment.attempt`, `OrderCredit.refund_attempt / return_request`, `OrderLine.offer_line`, `Order.coupon` (the snapshots `coupon_code`, `coupon_discount`, `coupon_share` stay).
- **plan-006 v2.2 (small, applied with this plan):** `related_capture` → `related_payment`, `expire_unpaid` → `expire_due`, S10 / F2 aligned to V10, 409 list gets `cancelling`, S18 = `clear_review`, no new `orders` columns.

### V27. Counter sale row [Major]
Table row `— → Delivered (channel store)` | staff or owner via `create_counter_sale(lines, payment, *, actor, customer=None, coupon=None)`. **Service is built in Build A; the screen is plan-008.** One transaction: `sell_unreserved`; offers (D6) reserved and consumed; optional coupon; exactly one non-PayPal Payment equal to the total (card / bank need a reference); `created_by = actor`; `on_delivered` (Verified only for a linked customer with money > 0). Store orders have no other transition except plan-012 returns. T11 iterates over channel too.

### V28. Go-live gate [Major]
Setting `ORDERS_CHECKOUT_OPEN`, default **False**: cart add and `/checkout/` show "Ordini in arrivo". A deploy system check fails when it is True and any of these is missing: `apps.payments` with the `has_payment_in_flight` and `void_open_attempts` handlers · a passing PayPal `settings_check` · the plan-008 order screens · the staff-money daily summary task.

### V29. Selectors, rules, phone layouts, Lighthouse [Major]
- WP5 adds `orders/selectors.py` (`balance`, `ledger_summary`, `tracking_view`, `open_unpaid_counts`, `staff_order_view`, `owner_order_view`) and `orders/rules.py` (pure: option gating, deposit, closing amount).
- **Phone (360 px):** *Drawer:* bottom sheet, 44 px steppers, sticky total + Checkout. *Checkout:* one column: Contact → Delivery → Address → Gift → Payment option cards (each with its reason text) → Summary → Consent → sticky "Conferma ordine". *Waiting / thank-you* page. *Tracking:* timeline, lines, "Pagato / Da pagare", PIN card, Pay-balance slot. *Resend-link* page.
- Lighthouse mobile on `/checkout/` and `/order/<n>/`: Performance ≥ 85, Accessibility ≥ 90.

### V30. Minor items (all accepted)
- **DB guards** (`orders` migration `0002_db_guards`): append-only BEFORE UPDATE / DELETE triggers on Payment, OrderCredit, OrderEvent · no-delete triggers on Order and OrderLine · a BEFORE UPDATE trigger that refuses changes to `subtotal, savings, coupon_discount, shipping_fee, total, deposit_amount` and to OrderLine prices, qty and `coupon_share` · CHECKs `total = subtotal − coupon_discount + shipping_fee` and `payment_option <> 'B' OR deposit_amount > 0` · partial UNIQUE `(reference) WHERE kind='payment' AND method='bank_transfer'`.
- **Pricing seams:** subtotal = Σ unit_price × qty after offers · the free-shipping threshold compares `subtotal − coupon_discount` · a free-shipping coupon sets `quote.shipping_waived` · `coupon_share` uses largest-remainder allocation in cents (Σ shares = discount, property test) · fingerprint = `signing.dumps(canonical quote, salt='orders.quote')`, missing or invalid → 409 · `quote()` stays pure, the cart service drops unbuyable items (inactive product, inactive variant, unpriced, inactive category) · add `hypothesis` to dev dependencies.
- **Notify keys:** `order-<id>-<event>-<payment_id|event_id|pin_version>`. For A/B the customer "placed" mail and the shop alert go out on the **first verified payment**, not at placement. Guest "placed" mail: at most 3 per normalised email per day.
- **Setting bounds** (service and DB CHECK): `ab_expiry_minutes` 15–120 · `c_expiry_hours` 1–168 · `max_open_unpaid` 1–10 · `max_line_qty` 1–99 · `max_order_units` 1–999; a change applies only to new orders; add the new fields to `notify.shop_alerts._LABELS`.
- **Levels:** `customer_level` returns guest for role ≠ customer; "Registered" = role customer + CustomerProfile name and mobile (plan-007 adds "≥ 1 address"). Staff services refuse confirm, record payment and deliver when `order.user_id == actor.pk`.
- **Cart and login:** the cart key is the random `cart_id` in session data. A `user_logged_in` receiver registered by `orders` merges (qty capped at min(available, `max_line_qty`); the account's gift note wins). `checkout_key` is server-issued, one-time, bound to `cart_id` or the user, checked under `pg_advisory_xact_lock(hashtext('ck:'||key))` before reserving.
- **Delete blocker** is a plain `EXISTS` on OrderLine with no `select_for_update` (locking Order after `lock_stock` would invert the lock order). The **reservation check** lives in `stock` (one SQL statement like `checks.py`).
- **`sale_out`:** the migration adds `StockMovement.order_line` and replaces `stk_move_shape` with a `sale_out` branch (`on_hand_delta < 0`, `damaged_delta = 0`, lot and order_line set); `movements.record()` gains `order_line_id=`; consume writes one `sale_out` movement and one `OrderLineLot` per lot taken.
- **Text fixes:** the WP table paths are those of V2 (`orders/` only, no `cart/*`, `payments/services/ledger.py`, `shop/tick_registry.py`) · T01 moves to Build B · F4 says Express ∩ COD (A6 / D1), add T28b: Standard shipping to a COD + Express CAP hides B and C · order numbers come from one global sequence that never resets (the year is display only) · until plan-009 consent versions come from a `LEGAL_VERSION` setting · the free-shipping bar uses `<progress>` (CSP blocks `style=`) · `OrderLineCost.cost_mixed_vat` flag · production checks: `ALLAUTH_TRUSTED_PROXY_COUNT ≥ 1` and gunicorn not reachable without Caddy.
- **T39:** migrate from the current plan-004 DB state with stock rows present (L9).

### Additional owner questions (defaults adopted unless the owner says otherwise)
| # | Question | Default |
|---|---|---|
| Q3 | Cap open C exposure per customer? | 1 open C order, total ≤ `pay_later_limit` |
| Q4 | May a cancel keep part of the money as a fee? | No |
| Q5 | Revive an Expired order when a late PayPal capture arrives? | No: the late money is refunded |

## Hand-off notes from plan-003 (storefront; Build B starts here)

- Product page block: `templates/storefront/partials/add_to_cart.html`. The form posts these field names: `variant_id`, `qty`, `gift_note` (max 200), `gift_wrap`. Keep them. Build B adds `hx-post` and the cart endpoint.
- Switch: `settings.STOREFRONT_CART_ENABLED` (default `False`). The context processor exposes it as `sf.cart_enabled`. While it is `False` the fieldset and the button are disabled and a Contact link shows.
- Header: `templates/storefront/partials/header.html` has a cart icon slot. It shows only when `sf.cart_enabled` is true. Build B fills the link and the count.
- Product card: the `.pc-add` button style exists in `static/storefront/css/cards.css` (44 px tap target). The card template `templates/catalogue/partials/product_card.html` has no `.pc-add` button yet. Build B adds it behind `sf.cart_enabled`.
- All new storefront strings are in `locale/it` and `locale/en` already. Build B adds only its own.

## Note 2026-12-26 (plan-024): store rows
"Store orders have no other transition except plan-012 returns" no longer holds for a PayPal QR counter sale. It starts in New (stock reserved, not sold) and can go: New → Delivered (system on a verified PayPal payment in full; staff or owner through "Pay another way" or Clear review), New → Expired (system), New → Cancelling → Cancelled. New → Confirmed stays online only. Cash, card and bank counter sales are still created already Delivered. See [plan-024](../plan-024/plan.md) section 4.
