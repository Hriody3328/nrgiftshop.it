# Process flows

_v0.2 · 2026-12-09 (after adversarial review) · every business process step by step. The plans are the detailed source; where this file and a plan differ, **the plan wins** and this file is fixed. Tables: [data-model.md](data-model.md) · data movement: [data-flow.md](data-flow.md)._

| # | Process | Plan |
|---|---|---|
| 1 | [Order status lifecycle](#1-order-status-lifecycle) | 005 |
| 2 | [Checkout and place order](#2-checkout-and-place-order) | 005 |
| 3 | [Option A: pay in full with PayPal](#3-option-a-pay-in-full-with-paypal) | 006 |
| 4 | [Option B: deposit + pay at delivery](#4-option-b-deposit--pay-at-delivery) | 005, 006, 008 |
| 5 | [Option C: order now, pay later](#5-option-c-order-now-pay-later) | 005, 008 |
| 6 | [Ship and deliver](#6-ship-and-deliver) | 005, 008 |
| 7 | [Cancel and delivery refused](#7-cancel-and-delivery-refused) | 005, 006, 008 |
| 8 | [Purchase entry (stock in)](#8-purchase-entry-stock-in) | 004 |
| 9 | [Return](#9-return) | 012 |
| 10 | [Offer lifecycle](#10-offer-lifecycle) | 010 |
| 11 | [Coupon at checkout](#11-coupon-at-checkout) | 011 |
| 12 | [Customer login and levels](#12-customer-login-and-levels) | 007 |
| 13 | [Review and moderation](#13-review-and-moderation) | 013 |
| 14 | [Content and banner publishing](#14-content-and-banner-publishing) | 009 |
| 15 | [AI chat request](#15-ai-chat-request) | 016 |
| 16 | [shop_tick periodic job](#16-shop_tick-periodic-job) | 005, 006 |
| 17 | [Counter sale](#17-counter-sale) | 008 |

---

## 1. Order status lifecycle
```mermaid
stateDiagram-v2
  [*] --> New: place_order
  New --> Confirmed: A/B verified PayPal ≥ required, or staff (C)
  New --> Rejected: staff (C), reason, no money, no review flag
  New --> Expired: job, no money, no review flag, nothing in flight
  New --> Cancelling: staff/owner
  Confirmed --> Cancelling: staff/owner
  Cancelling --> Cancelled: all refunds done
  Cancelling --> New: owner abort (was New)
  Cancelling --> Confirmed: owner abort (was Confirmed)
  Confirmed --> Shipped: staff, no review flag
  Confirmed --> ReadyForPickup: staff, no review flag
  [*] --> Delivered: counter sale (channel store), exact payment
  Shipped --> Delivered: balance 0, no review flag
  ReadyForPickup --> Delivered: balance 0, no review flag, PIN
  Shipped --> DeliveryRefused: staff, reason
  ReadyForPickup --> DeliveryRefused: staff, reason
  Delivered --> PartiallyReturned: return
  Delivered --> Returned: return (all)
  PartiallyReturned --> PartiallyReturned: another partial return
  PartiallyReturned --> Returned: return (rest)
  Rejected --> [*]
  Expired --> [*]
  Cancelled --> [*]
  DeliveryRefused --> [*]
  Returned --> [*]
```
- Every other move is **refused** (plan-005 transition table, tested over every pair).
- `needs_review` is a **flag**, not a status: while set, Ship, Ready and Deliver are blocked. Only the owner clears it, and clearing never writes money.
- Cancelling → back goes to the **previous** status (New or Confirmed).
- **Money never gets stuck:** Rejected and Expired are refused while `paid ≠ 0` or `needs_review` is set (the owner is flagged and uses the cancel flow to refund). Every final status (Cancelled, Expired, Rejected, Delivery refused) writes a **closing credit** so its balance is exactly 0.
- Rows still to add to the plan-005 table (v2.1): `Cancelling → New`, counter sale `— → Delivered (store)`, `PartiallyReturned → PartiallyReturned / Returned` (with plan-012).

## 2. Checkout and place order
```mermaid
flowchart TB
  A[Cart drawer] --> B[Checkout page]
  B --> C[Contact · delivery method · address · gift note/wrap]
  C --> D{"Payment options<br/>server decides"}
  D -->|Guest| DA[A only]
  D -->|Registered| DB[A, B]
  D -->|Verified| DC[A, B, C]
  DB & DC --> E{"B/C allowed?<br/>Express with COD-area CAP, or Pickup<br/>C: total ≤ 150"}
  E -->|no| H[Option hidden + reason shown]
  E -->|yes| F[Option shown]
  DA --> G
  F --> G
  G[Terms + privacy consent → Conferma ordine] --> P{"place_order() in one transaction"}
  P --> P1["re-quote, compare signed fingerprint<br/>differs → 409 notice, nothing created"]
  P1 --> P2[lock VariantStock rows by id<br/>reserve stock · offer qty · coupon use]
  P2 --> P3[create Order + lines with frozen prices<br/>deposit frozen · number · token · PIN]
  P3 --> P4[OrderEvent + outbox: email customer, Telegram shop]
  P4 --> X{option}
  X -->|A| PA[PayPal full payment → §3]
  X -->|B| PB[PayPal deposit → §4]
  X -->|C| PC["In attesa di conferma → §5"]
```
**D1 (decided):** B / C are offered only with **Express (own staff) or Pickup**. Standard courier → option A only.

## 3. Option A: pay in full with PayPal
```mermaid
sequenceDiagram
  autonumber
  participant C as Customer browser
  participant W as Our server
  participant P as PayPal
  C->>W: POST /api/paypal/attempts/ (order, purpose=full)
  W->>W: amount = frozen order.total, one open attempt per order
  W->>P: create order (amount, EUR, custom_id = attempt.public_id, Request-Id)
  P-->>W: paypal_order_id
  W-->>C: paypal_order_id
  C->>P: customer approves in the popup
  C->>W: POST .../{paypal_order_id}/capture/
  W->>P: capture (Request-Id = uuid5(attempt,"capture"))
  P-->>W: capture result
  W->>P: re-fetch order/capture
  W->>W: record_verified_capture(): status, amount, EUR, merchant, custom_id, attempt
  W->>W: Payment row (unique capture id) → on_payment_recorded
  alt amount, currency, merchant and attempt all fit
    W->>W: New → Confirmed
  else authentic but does not fit (late, wrong amount, order not New)
    W->>W: row kept + needs_review, owner alerted on Telegram, no confirm
  end
  W-->>C: thank-you page (status read from DB)
  P--)W: webhook PAYMENT.CAPTURE.COMPLETED (signed)
  W->>W: verify signature, dedupe event, re-fetch, same gate → no second row
```
- Browser closed after approval? The webhook or the reconcile job (§16) captures/records it. The order is never confirmed from the browser.

## 4. Option B: deposit + pay at delivery
```mermaid
flowchart LR
  A["Order New B<br/>deposit frozen: default 30 %, min € 10 (configurable, plan-017)"] --> B[PayPal deposit attempt<br/>same gate as §3]
  B --> V{"verified PayPal ≥ deposit<br/>and no review flag?"}
  V -->|no| NR["needs_review → owner"]
  V -->|yes| E[Partly paid, still New<br/>staff confirms<br/>guard: verified deposit]
  E --> F[Ready / out for delivery<br/>own staff · or pickup]
  F --> G{balance due?}
  G -->|yes| H["Collect € X and deliver<br/>cash / card terminal + ref<br/>or customer pays by QR via PayPal"]
  G -->|no| I[Deliver]
  H --> I
  I --> J[Delivered: FIFO consume, profit fixed,<br/>Verified hook]
```
- Staff cash on a **New** A/B order is refused. Only verified PayPal money confirms A/B.
- QR at the door opens the customer's own "pay balance" page → PayPal → same gate.

## 5. Option C: order now, pay later
```mermaid
flowchart LR
  A["Order New C<br/>Verified customer, ≤ € 150,<br/>COD CAP or pickup"] --> B{Staff checks<br/>call / WhatsApp}
  B -->|ok| C[Confirmed]
  B -->|no| R[Rejected, reason<br/>everything released]
  A -->|48 h no action, no money| X[Expired, released]
  A -->|48 h but money paid| OW["Owner flagged: confirm or cancel + refund"]
  C --> D["Customer may pay any time:<br/>PayPal Pay balance · bank transfer"]
  D --> E[Delivery: Collect & deliver<br/>balance must reach 0]
  E --> F[Delivered]
```

## 6. Ship and deliver
```mermaid
flowchart TB
  A[Confirmed order] --> M{delivery method}
  M -->|Standard Italy| S1[Portal: Create Sendcloud label<br/>or type tracking by hand]
  S1 --> S2[Shipped + email with tracking]
  S2 --> S3[Sendcloud webhook: delivered by carrier]
  S3 --> S4["Staff list: carrier delivered → Deliver<br/>balance must be 0"]
  M -->|Express Florence| E1["Today's deliveries list<br/>own staff, map, phone"]
  E1 --> E2["Shipped / out for delivery"]
  E2 --> E3[Collect & deliver at the door]
  M -->|Pickup| P1[Ready for pickup + email with PIN]
  P1 --> P2[Customer shows PIN → Collect & deliver]
  S4 & E3 & P2 --> D["deliver: lock, balance = 0, no review flag,<br/>consume FIFO → OrderLineLot, cost & profit,<br/>on_delivered → Verified (real money > 0)"]
```

**Shipping rules (plan-008).**
- **Express** (own staff): no shipment row; Ship means "Out for delivery". The mail says "out for delivery today".
- **Standard** needs a carrier and a tracking number typed by hand (Q6): `fulfilment.services.shipping.ship_order` creates a manual `in_transit` shipment and calls `lifecycle.ship` in one transaction. The ship check hook also enforces this, so no other path can reach Shipped without it. While Shipped, staff may replace a wrong number (`replace_tracking`: the old shipment is voided, a new one added, the customer gets a new mail). Sendcloud labels are Build B.
- **Pickup**: Ready (PIN mail).
- **Deliver** and **Collect & deliver** void every open PayPal attempt (`fire_void_open_attempts(order, "delivered")`) and expire the pay token in the same transaction, so a customer cannot pay by PayPal after cash was taken. Collect takes exactly the balance, by cash, card terminal or bank transfer, never PayPal.

## 7. Cancel and delivery refused
```mermaid
flowchart TB
  CR["Customer: Request cancellation<br/>New or Confirmed"] --> SA["Staff approves or declines in portal"]
  ST["Cancel: staff if nothing paid,<br/>owner if money paid (D2)"] --> G{PayPal attempt approved / pending?}
  SA -->|approve| G
  SA -->|decline| DC["Request closed as declined,<br/>neutral mail, order goes ahead"]
  G -->|yes| NO[Refused: wait]
  G -->|no| CG[Cancelling: physical steps blocked]
  CG --> P{money paid?}
  P -->|no| CC["Cancelled: stock, offer qty, coupon released<br/>closing credit, balance 0"]
  P -->|PayPal| RF[Owner refund via PayPal API<br/>RefundAttempt → Payment refund + OrderCredit]
  P -->|cash etc.| RC["record_manual_refund: owner,<br/>refund row + credit"]
  RF & RC --> CC
  DR[Delivery refused at the door] --> DRS["Delivery refused, reason<br/>stock released, Verified revoked"]
  DRS --> DP{deposit: owner choice}
  DP -->|"keep, default"| K["Credit total − paid → balance 0"]
  DP -->|refund| RR[Refund + credit]
```

**Cancel request (plan-008).**
- **Open** = requested AND not closed AND status New or Confirmed (`orders.selectors.open_cancel_request_q`). The filter, the Home card and the index use exactly this. Any other way out of New / Confirmed (ship, ready, expiry, reject) makes it not open without a column write.
- Staff or owner **approve** (= the normal cancel, same D2 rules; a note is optional) or **decline** (a reason is required). Both close the request: outcome `approved` or `declined`.
- A **plain cancel** (no request button) also closes an open request as `approved`. `abort_cancel` (owner) **reopens** it.
- The decline mail is neutral: "your order goes ahead, contact us". The staff reason stays in the order timeline only, never in the mail, and the customer's own request text is never copied into the timeline.
- While a request is open, Ship and Ready show a warning but are not blocked.
- A customer asks once: after a decline the request is not offered again.

**Money panel (owner, re-auth first).**
- The password is asked **before** the form (no `allow_get`). allauth saves a stale POST and replays it after the password, so every money form is replay safe.
- Each form carries `expected_balance`, `expected_paid` (and `expected_row_left` for a refund or reversal) plus a one-time `form_key`. Under the order lock a mismatch answers "The order changed, reopen the page" and writes nothing; a used key (`MoneyFormKey`) answers "already done".
- Manual (non-PayPal) refund needs a reason code: `cancel` (order is Cancelling), `refused` (Delivery refused), `late` (a final status), `correction` (only the overpaid part, never more). It is refused while a payment is in flight and cannot exceed what is left on the paid row. On a live Confirmed / Shipped / Ready order none is allowed. A reversal is allowed in any status but never while a payment is in flight.
- The same keys guard the PayPal refund form.


## 8. Purchase entry (stock in)
```mermaid
flowchart LR
  A[+ Purchase] --> B[Supplier optional · date today]
  B --> C["Line: search product → pick variant → qty → unit rate"]
  C -->|next line| C
  C --> D[Save in one transaction]
  D --> E[StockLot per line<br/>IVA mode from settings]
  E --> F[VariantStock.on_hand + · StockMovement purchase_in]
  F --> G{rate ≥ 10 % above last lot?}
  G -->|yes| H[Rate-jump flag for owner<br/>old vs new margin, suggested price]
```

**Edit and void (plan-004).** An edit is an in-place correction, not void + re-enter. Who: the owner at any time; the author within 24 h (`STOCK_PURCHASE_EDIT_HOURS`), re-checked under the purchase row lock. Order of locks: Purchase, then `lock_stock` for all variants (old and new), then the purchase lines and lots; only then "used" (`qty_in - qty_left`) is computed.

| Change | Rule |
|---|---|
| Header (supplier, invoice, note) | Always (within the permission rule) |
| Date | Only while no lot of the purchase is used |
| Line qty | New qty >= used qty. A decrease also needs `available >= decrease`. Writes a `purchase_fix` movement. |
| Line unit cost | Allowed on any non-voided lot. Changes future FIFO cost only; damaged lots and sold lots keep the cost copied earlier. |
| Remove a line / void the purchase | Only when the lots are unused **and** `available >= Σ qty_left` of the removed lots (units reserved by open orders block it). Soft: `voided_at`, `qty_left = 0`, `purchase_fix` movement. |
| Variant of a line | Never changed: remove the line and add a new one. |

Stale forms get 409 (`loaded_at`). Every edit writes one `ActivityLog` row (old to new); a no-op edit writes none.

## 9. Return
```mermaid
flowchart TB
  A["Customer: My orders → Request return<br/>delivered, inside 30 days, returnable items"] --> B
  A2["Staff: Order → New return"] --> B
  B[Requested] -->|owner/staff| C{approve?}
  C -->|no| RJ[Rejected, email with reason]
  C -->|yes| D[Approved]
  D --> E[Received & checked, per line]
  E -->|default| F[Back to stock: same FIFO lots<br/>StockMovement return_in]
  E --> G[Damaged: DamagedLot<br/>at risk until write-off (D5)]
  F & G --> H["Refund = price paid after offer + coupon share<br/>Payment refund + OrderCredit same amount"]
  H --> I[Order: Partially returned / Returned<br/>Verified kept]
```

## 10. Offer lifecycle
```mermaid
flowchart LR
  A["New offer: title IT/EN, start/end time"] --> B[Add product → all variants,<br/>same discount, untick any]
  B --> C[Per variant: offer qty ≤ available<br/>overlap with another offer refused]
  C --> D[Banners + live preview]
  D --> E[Scheduled]
  E -->|start time| F["Active: shop filter, strip banner,<br/>menu Offerte, badges"]
  F -->|order placed| G["OfferUse reserve → consume at delivery<br/>release on cancel, expire, reject, refused"]
  F -->|qty sold out| H["That variant back to normal price<br/>or hidden: owner option"]
  F -->|end time / End now| I["Ended: prices back automatically"]
```

## 11. Coupon at checkout
```mermaid
flowchart LR
  A["Code typed or ?coupon= link"] --> B{"server checks:<br/>active, dates, minimum, scope,<br/>skip offer items, total uses,<br/>per-customer uses, personal list"}
  B -->|fail| M["Clear message, e.g. ti mancano € 8"]
  B -->|ok| C["quote: offer → coupon → shipping → deposit"]
  C --> D[place_order: CouponUse reserved<br/>discount split per line]
  D -->|"cancel, expire, reject, refused"| R[use released]
  D -->|delivered| U[use consumed]
```

## 12. Customer login and levels
```mermaid
flowchart LR
  G["Guest: option A only"] -->|Login with Google| R0[Account created<br/>email fixed from Google]
  R0 --> P{profile complete?<br/>name, mobile, ≥ 1 address}
  P -->|no| R0
  P -->|yes| R["Registered: A, B"]
  R -->|first order Delivered<br/>with real money > 0| V["Verified ✔: A, B, C"]
  V -->|Delivery refused or a reversal| R
  R -. owner sets with note .-> V
  R0 --> L[Guest orders with the same email linked]
```

## 13. Review and moderation
```mermaid
flowchart LR
  D["Order Delivered"] -->|"+5 days"| E["Review request email"]
  E --> W["Customer writes: stars, comment"]
  W --> C{bought + received?}
  C -->|yes| B["Badge: Verified purchase"]
  C -->|no, setting allows| NB[No badge]
  B & NB --> P{pre-approval setting}
  P -->|off| PUB[Published → rating cache updated]
  P -->|on| PEN[Pending → owner approves]
  PUB -->|"abuse, spam, personal data"| H["Hidden with reason<br/>removed from average, logged"]
  H --> UH[Unhide]
  PUB --> RP[Shop reply IT/EN]
```

## 14. Content and banner publishing
```mermaid
flowchart LR
  A["Edit page / banner IT + EN"] --> B["Live preview: real templates,<br/>desktop + mobile"]
  B --> C[Save draft]
  C --> D{publish now or scheduled?}
  D --> E[Published version_no + 1<br/>old version kept]
  E --> F[Checkout and sign-up store the<br/>accepted version]
```

## 15. AI chat request
```mermaid
sequenceDiagram
  autonumber
  participant C as Customer
  participant W as Our server
  participant AI as AI provider
  C->>W: message (session, language)
  W->>W: bot on? rate limit + monthly cap ok?
  W->>AI: system prompt + message + allowed tools
  Note over W,AI: tools: search_products, get_faq,<br/>get_my_orders (only if logged in)
  AI-->>W: tool call
  W->>W: run tool read-only, scoped to the session user<br/>(never trusts ids from the model)
  W->>AI: tool result
  AI-->>W: answer
  W-->>C: answer + product cards / order status
  W->>W: ChatMessage saved (30 days), cost added to month
```
- Over the cap, or the bot is off → contact options (phone, WhatsApp, form) instead.

## 16. shop_tick periodic job
Runs every minute from a loop container, under a PostgreSQL advisory lock. Each task is idempotent, has its own `max_age`, and writes one `JobRun` row. A **separate watchdog container** (not `shop_tick` itself) alerts the owner on Telegram + email, calling the adapters directly (not the outbox), when a task has no ok run within its `max_age` (default **10 min**; PayPal reconcile 30 min, plan-006 S19). `/healthz` returns 503 for an outside uptime monitor.

| Task | Does |
|---|---|
| Send outbox | Emails and Telegram messages, retries, email fallback |
| Expire orders | A/B after 30 min, C after 48 h. Skips orders with a PayPal attempt in flight, money paid or a review flag (those go to the owner) |
| Reconcile PayPal | Re-fetches open attempts; records captures through the gate; voids stale ones |
| Process webhooks | Queued verified events not yet processed |
| End offers / coupons | Nothing to write (status is computed), only cache refresh |
| Low-stock digest | Every 5 min (`max_age` 30 min); returns early before `STOCK_DIGEST_HOUR` (08:00 Rome); then one Telegram message per active portal user (owner and staff) per day, dedupe key `low-stock:<date>:<user_id>`; nothing when nothing is low; never backfills a missed day (plan-004) |
| Review request emails | N days after delivery |
| Purge | Chat sessions > 30 days, webhook raw bodies after `purge_after`, expired guest tokens |
| Stock check | Hourly (`max_age` 3 h): counters vs Σ lots, Σ damaged lots and Σ movement deltas per variant; per-lot `qty_left` vs movements; purchase lots vs their lines (plan-004). plan-005 adds `reserved = Σ active StockReservation` and offer `reserved_qty / sold_qty = Σ OfferUse` through `register_check`. Any drift → one alert per day to the active owners |

## 17. Counter sale
```mermaid
flowchart LR
  A["Portal + → Counter sale"] --> B[Pick variants, qty]
  B --> B2["Optional: coupon, customer by phone / email (D6)"]
  B2 --> C["Server price with active offers · exact amount"]
  C --> D[Payment: cash / card terminal + ref<br/>never PayPal]
  D --> E["One transaction: Order channel=store,<br/>no email/address/option needed,<br/>lock stock → consume FIFO → Delivered"]
  E --> F["Delivered + paid · reports channel Store<br/>no Verified grant without a customer account"]
```
