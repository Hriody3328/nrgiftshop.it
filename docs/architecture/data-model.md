# Data model — all tables

_v0.2 · 2026-12-09 (after adversarial review) · source of truth for table names across plans. Each plan owns the tables marked with its number and may refine fields, but not rename or move them without updating this file._
_Updated 2026-12-16 (plan-006 build): §7 matches the built `payments` app (no `Payment.attempt` or `OrderCredit.refund_attempt` column, `related_payment`, four `payments` tables)._
_Updated 2026-12-16 (plan-007 build): §2 matches the built accounts tables (`WishlistItem` lives in `catalogue`; `CustomerProfile` fields as built; `User.session_epoch` / `erased_at`; `Address`, `ConsentRecord`; allauth `socialaccount_*`), §6 `Order.email` and `user_id` trigger rules and the `ord_user_created` index._
_Links: [D0003 FIFO](../decisions/0003-inventory-costing-fifo.md) · [D0004 ledger](../decisions/0004-payments-ledger.md) · [D0006 PayPal gate](../decisions/0006-paypal-verification-gate.md) · [D0007 variants](../decisions/0007-product-variants.md) · [plan-005](../plan-005/plan.md) · [plan-006](../plan-006/plan.md)_

## 0. Conventions (all tables)
- PostgreSQL. Primary key `id` (bigint) unless noted. Public ids that appear in URLs or at PayPal are separate `UUID`s.
- Money: `Decimal(10,2)`, EUR only, `ROUND_HALF_UP`. Never float.
- Translated text: `<field>_it` + `<field>_en` columns. EN may be empty → IT is shown (D0002).
- Time: `timestamptz`, shown in Europe/Rome.
- **Append-only** tables (no UPDATE / DELETE, enforced by service + DB trigger): `Payment`, `OrderCredit`, `StockMovement`, `OrderEvent`, `ActivityLog`, `PayPalWebhookEvent` (except `processed_at`, `result`, `error_text`, and the purge that blanks `raw_body` / `headers` after `purge_after`).
- **Computed, never stored by hand:** order balance and payment status, customer "Registered", offer status (scheduled / active / ended), coupon "expired".
- `PROTECT` on every FK that points at money or stock history (orders, lines, lots, payments). Products and variants are deactivated, never deleted once sold.

## 1. Django apps and who owns them
| App | Plan | Tables |
|---|---|---|
| `accounts` | 001, 007 | User, CustomerProfile, Address, ConsentRecord (+ allauth tables). _plan-007: `WishlistItem` moved to `catalogue`._ |
| `audit` | 001 | ActivityLog |
| `notify` | 001 | NotificationOutbox, TelegramLink |
| `core` | 001 | JobRun, WatchdogIncident (+ tick registry, healthz, watchdog, money helper, private media) |
| `catalogue` | 002, 007 | Category, Occasion, Recipient, Product, ProductImage, ProductOption, OptionValue, Variant; **WishlistItem** (plan-007) |
| `stock` | 004 (005 WP6 contract) | Supplier, SupplierCredit, Purchase, PurchaseLine, StockLot, VariantStock, StockReservation, StockMovement, OrderLineLot, DamagedLot |
| `shop` | 017 (tables, shop info, shipping, payments), 005 (remaining fields) | ShopSettings, ShippingMethod, CapZone |
| `cart` | 005 | Cart, CartItem |
| `orders` | 005, 008 | Order, OrderLine, **OrderLineCost** (owner-only), OrderEvent, **MoneyFormKey** (plan-008) |
| `payments` | 005 (base), 006 (PayPal) | Payment, OrderCredit, PaymentAttempt, RefundAttempt, PayPalWebhookEvent |
| `fulfilment` | 008 (A: Shipment; B: SendcloudWebhookEvent) | Shipment, SendcloudWebhookEvent |
| `content` | 003 (ContactMessage), 009 (rest) | ContactMessage (plan-003); Banner, Page, PageVersion, PageImage (plan-009; FAQ items live in the FAQ page JSON) |
| `offers` | 010 | Offer, OfferLine, OfferUse |
| `coupons` | 011 | Coupon, CouponTarget, CouponAllowedCustomer, CouponUse |
| `returns` | 012 | ReturnRequest, ReturnLine |
| `reviews` | 013 | Review, ReviewReply |
| `chat` | 016 | ChatSettings, HouseAnswer, ChatSession, ChatMessage, ChatUsageMonth |
| `reports` | 014 | no tables (read-only queries; materialised views only if needed for speed) |

Analytics (Umami / Plausible) runs in its **own database** on the VPS. It holds no customer data from this schema.

---

## 2. Accounts and people (`accounts`, `audit`, `notify`)
| Table | Key fields | Rules |
|---|---|---|
| **User** | email (unique, lower-cased; constraint on `Lower(email)`), username (null, unique), full_name, role `owner\|staff\|customer`, password (unusable until set), language `it\|en`, is_active, date_joined, last_login; **plan-007:** `session_epoch` (PositiveInteger, default 0), `erased_at` (null) | Custom user from the **first migration** (D0005). Customer email comes from Google and never changes. Staff log in with password (+ optional 2FA for owner). `session_epoch` is mixed into the session auth hash (epoch 0 = Django's default hash); bumping it ends every session of the user ("Log out of all devices", erasure). CHECK `acc_user_erased_inactive`: `erased_at IS NULL OR is_active = false`. An erased user keeps the row (FK target) with email `erased-<user_id>@erased.invalid`. |
| **CustomerProfile** | user (1:1), **phone** (mobile, ≤ 20, normalised `+39…` or international `+…`), **verified** (bool), verified_at, verified_source `delivery\|owner`, **newsletter_opt_in** (bool, default false), **newsletter_changed_at** (null) | "Registered" is computed: name + phone + ≥ 1 address (`customer_level`). `verified` is set only by the `on_delivered` hook (real money > 0), by guest-order linking under the R2 conditions (plan-007 §2.14), or by the owner; cleared by Delivery refused or a reversal (plan-005 O15). CHECK `accounts_profile_verified_has_source`. **No `date_of_birth` and no `verified_note` yet**: the date of birth waits for the birthday coupon (follow-up after plan-011, plan-007 Q3); the owner's reason for a manual grant is in the ActivityLog. |
| **Address** (plan-007) | user (FK, CASCADE, `related_name=addresses`), label (≤ 40, blank), recipient_name (≤ 150), street (≤ 150), cap (5), city (≤ 80), province (2), phone (≤ 30, blank), notes (≤ 300, blank), is_default, created_at, updated_at | Belongs to the user (IDOR check: every lookup filters by `user_id`). At most 10 per customer (service), exactly one default (partial UNIQUE `acc_addr_one_default` on user WHERE is_default), the last one cannot be deleted (service). CHECKs `acc_addr_cap` (`^[0-9]{5}$`), `acc_addr_province` (`^[A-Z]{2}$`), `acc_addr_required` (recipient, street, city not blank). Sizes mirror `Order.addr_*`: orders copy it as a snapshot. Deleted on erasure. |
| **ConsentRecord** (plan-007) | user (FK, **PROTECT**, `related_name=consents`), kind `privacy_ack\|newsletter`, granted (bool), **version** (≤ 20; the `LEGAL_VERSION` string, e.g. `legal-2026-12-v0`), source (≤ 30, e.g. `google_signup`, `settings`), created_at | **Append-only** (trigger `accounts_consentrecord_no_update_delete`: UPDATE and DELETE raise). Proof of what was accepted and when. Index (user, kind, -created_at). The earlier idea of a `page_version` FK, `ip_hash`, a null user and the kinds `terms` / `contact` is **not built**: the legal-page FK waits for plan-009 (`PageVersion`), then `version` can be replaced or complemented. Never erased; erasure adds a newsletter withdrawal row if the opt-in was on. |
| **WishlistItem** (plan-007, app **`catalogue`**) | user (FK, CASCADE, `related_name=wishlist_items`), product (FK Product, CASCADE), added_at | UNIQUE (user, product) `cat_wish_unique`; index (user, -added_at). Lives in `catalogue` because `accounts` sits below `catalogue` and must not reference a product (layer rule). Guests keep the list in localStorage; it is merged into the server list at the first login. Max 100 per customer, public products only (service). Deleted on erasure. |
| allauth tables | `account_emailaddress`, `socialaccount_socialaccount`, `socialaccount_socialapp`, `socialaccount_socialapp_sites`, `socialaccount_socialtoken`, `mfa_authenticator` (owner / staff only) | Library-owned. **Google is the only provider.** `socialaccount_socialaccount`: one row per Google link; `extra_data` is trimmed to `{"email", "email_verified"}` (no sub, photo, locale or profile link). **Tokens are not stored** (`SOCIALACCOUNT_STORE_TOKENS=False`, so `socialaccount_socialtoken` stays empty). The Google client id and secret come from settings, not the database: `socialaccount_socialapp` stays **empty** and `SocialApp` / `SocialToken` are unregistered in the admin (a second app would make `get_app` fail). A SocialAccount is linked only to an active, non-erased **customer**. A verified, primary `EmailAddress` row is created for every Google customer (linking guest orders needs it). Rows of an erased user are deleted. |
| **ActivityLog** | actor (null = system), action, object_type, object_id, data (json, no PII), ip_hash, at | Append-only. Every money, stock, price, status and settings change. |
| **TelegramLink** | user (1:1), chat_id (unique), link_code_hash, link_code_expires_at (10 min), linked_at, active | Only linked **portal users** get alerts. |
| **NotificationOutbox** | channel `email\|telegram`, to (user or address), template, context (json), language, status `pending\|sending\|sent\|failed`, **dedupe_key** (unique), attempts, next_try_at, locked_at, sent_at, fallback_of (FK self) | Written in the same transaction as the event, sent **after commit** by `shop_tick`, rows claimed with `SELECT … FOR UPDATE SKIP LOCKED` so two runs never double-send. Telegram failure → an email row (`fallback_of`). |

## 3. Catalogue (`catalogue`, plan-002)
| Table | Key fields | Rules |
|---|---|---|
| **Category** | slug (unique, language-neutral), name_it/en, image (WebP, null), sort, active | Same list and order as the demo shop page. "Box Regalo" is one of them. CHECK `name_it` not blank. Index (active, sort). Deleted only when it has no products (PROTECT). |
| **Occasion** | slug, name_it/en, **image** (null), sort | Shop filter and homepage tile. CHECK `name_it` not blank. |
| **Recipient** | slug, name_it/en, sort | Shop filter. CHECK `name_it` not blank. |
| **Product** | slug_it, slug_en, name_it/en, short_it/en, description_it/en, contents_it/en (one item per line), **origin_it/en** (≤ 120), category (PROTECT), occasions (M2M), recipients (M2M), is_new, is_bestseller_pin, returnable, active (default false), **is_demo**, created_at (default now, seed may set it), **updated_at** (auto; stale-edit check), **rating_avg, rating_count** (cache) | Shared texts and images. Never holds price or stock. Rating cache updated by the reviews service. CHECK `name_it` not blank, `rating_avg` 0–5. Indexes (active, category), (created_at). |
| **ProductImage** | product (CASCADE), image (WebP ≤ 1600 px), **thumb** (480×600 WebP), **width, height**, alt_it/en, sort, created_at | ≤ 6 per product (service, product row lock). Random file names `catalogue/products/<product_id>/<uuid4>.webp` (+ `_card.webp`). Index (product, sort). srcset / AVIF later (plan-015). |
| **ProductOption** | product, position `1\|2`, name_it/en | UNIQUE (product, position); CHECK position IN (1, 2). Max 2 (D0007). |
| **OptionValue** | option (CASCADE), value_it/en, sort | e.g. Small / Large. UNIQUE (option, value_it); CHECK `value_it` not blank. |
| **Variant** | product, **sku** (unique), value1 (null), value2 (null), **price**, compare_at_price (null), weight_g, image (null), low_stock_threshold (3), is_default, active | `price` is null until the owner sets it; value1 / value2 are FK OptionValue with `RESTRICT`. CHECKs: price null or > 0; compare_at null or (price set and compare_at > price); active ⇒ price set; value2 ⇒ value1; SKU matches `^[A-Z0-9][A-Z0-9-]{2,31}$`. UNIQUE (product, value1, value2) **NULLS NOT DISTINCT**; partial UNIQUE (product) WHERE is_default (at most one; at least one by services). Index (product, active). A product without options has exactly one `is_default` variant. **Everything about money and stock points here.** |

## 4. Stock and purchases (`stock`, plan-004; contract from plan-005 WP6)
Refined by [plan-004](../plan-004/plan.md) (v2, 2026-12-12). Lots are **per variant** (D0003 update). plan-004 builds the rows marked A/B; plan-005 WP6 adds `StockReservation`, `OrderLineLot`, `StockMovement.order_line` and the `sale_out` kind.
| Table | Key fields | Rules |
|---|---|---|
| **Supplier** | name (≤ 120), phone, email, vat_no (≤ 20), notes (≤ 500), active, created_by (null = SYSTEM), created_at, updated_at (stale stamp) | UNIQUE `Lower(name)`; CHECK name not blank. |
| **SupplierCredit** | supplier, amount (CHECK 0 ≤ x < 10^8), note, created_by, created_at | A note of what a supplier owes back (BRD 09 §4), not a ledger entry. The movements that caused it point at it (`StockMovement.supplier_credit`); `SupplierCredit.damaged_lot` is dropped. |
| **Purchase** | supplier (null), date, invoice_ref (≤ 60), note (≤ 500), rates_include_vat, entry_key (UUID, unique), created_by, created_at, updated_at (stale stamp), voided_at / voided_by / void_reason | IVA mode copied from ShopSettings at entry (Q23), frozen, never edited. CHECK `voided_at` set ⇔ `voided_by` set; void reason not blank. No delete (trigger). |
| **PurchaseLine** | purchase, variant (PROTECT), position, qty (1..99,999), unit_cost (0 ≤ x < 100,000), voided_at | Each line creates one lot. Partial UNIQUE (purchase, variant) WHERE not voided. No delete (trigger). |
| **StockLot** | variant (PROTECT), purchase_line (1:1, null), source `purchase\|adjustment`, **received_on (date)**, qty_in, **qty_left**, unit_cost, cost_includes_vat, voided_at, created_at | FIFO order is `(received_on, id)`; `received_on` = purchase date, so a backdated purchase is older stock. CHECK 0 ≤ qty_left ≤ qty_in; `source = purchase` ⇔ purchase_line set; voided ⇒ qty_left = 0. Never deleted (trigger). Identity fields cannot be updated (trigger). The `repair` source is dropped: a repair goes back into the origin lot. |
| **VariantStock** | variant (1:1, primary key, CASCADE, **lock row**), on_hand, reserved, damaged, updated_at | CHECK all ≥ 0, reserved ≤ on_hand. Invariant: on_hand = Σ lot.qty_left; damaged = Σ DamagedLot.qty_left. Enforced by services, a **deferred constraint trigger** (checks only, never maintains) and the stock check job. `available = on_hand − reserved`. `reserved` stays 0 until plan-005. _(plan-005 v2 called it `ProductStock`; v2.1 renames it.)_ |
| **StockReservation** (plan-005) | order_line (**unique**), variant, qty > 0, status `active\|released\|consumed`, changed_at | Status changes once (idempotent). |
| **OrderLineLot** (plan-005) | order_line, lot, qty > 0, unit_cost, **returned_qty** (CHECK 0 ≤ returned_qty ≤ qty) | FIFO parts of a delivered line (D0003). Returns go back to these lots; `returned_qty` stops a double restock. Owner-only (cost). `unit_cost` is copied at consumption. |
| **DamagedLot** | variant, lot (origin, NOT NULL), source `stock\|return`, qty_in, qty_left, unit_cost (copied), cost_includes_vat (copied), note, created_by, created_at; plan-012 adds return_line (null) | Never sold. Write-off or repair moves it out; repair puts units back into the origin lot (same cost, same age). Never deleted (trigger); identity and cost fields cannot be updated (trigger). |
| **StockMovement** | variant, kind, **on_hand_delta, damaged_delta** (two signed deltas), lot / damaged_lot / purchase_line / supplier_credit (all null), batch (UUID), reason, note, user (null = SYSTEM), at; plan-005 adds order_line, plan-012 return_line | Append-only (trigger). One row per lot touched; `batch` groups one action. CHECK `stk_move_shape` fixes the shape per kind. Kinds (plan-004): `purchase_in, purchase_fix, adjust_in, adjust_out, damaged_in, write_off, repair_in, supplier_return`. plan-005 adds `sale_out`; plan-012 adds `return_in, return_damaged` (each replaces the CHECK). Reservations are **not** movements. Σ on_hand_delta = on_hand and Σ damaged_delta = damaged per variant. |

DB guards (migration `stock/0002_db_guards`): append-only `StockMovement`; no DELETE on lots, damaged lots, purchases, purchase lines and credits; no UPDATE of identity fields on lots and damaged lots; the deferred constraint trigger above. Migration `0003` backfills one zero `VariantStock` row per existing variant. A variant with stock history cannot be deleted (delete blocker + PROTECT FKs).

## 5. Shop settings and jobs (`shop`, plan-017 + plan-005)
plan-017 builds the three tables and the owner screens. plan-005 later adds its own fields with additive migrations (marked *plan-005* below).
| Table | Key fields |
|---|---|
| **ShopSettings** (singleton, `id = 1`, CHECK `id = 1`) | *plan-017:* free_shipping_threshold (60; empty = never free), deposit_pct (30), deposit_min (10; CHECK ≥ 1.00 when option B is on), deposit_full_below (0 = off), pay_later_limit (150), **option_a_enabled / option_b_enabled / option_c_enabled** (replace `options_enabled`; A cannot be off in v1), **purchase_rates_include_vat** (true), shop info (shop_name, legal_name, vat_number, address_street / cap / city / province, phone, email, opening_hours_it/en, logo, **whatsapp** (≤ 16, optional; digits with an optional leading `+`, 8–15 digits; CHECK), **instagram_url** and **facebook_url** (≤ 200, optional; full https link to the network; added in plan-003), **one stamp per settings page: shop_info_updated_at, shipping_updated_at, payments_updated_at** (stale-edit check, a save of one page never blocks another). *plan-005:* ab_expiry_minutes (30), c_expiry_hours (48), max_open_unpaid (3), refused_deposit_default `keep\|refund`, return_window_days (30), return_shipping_payer, review_requires_purchase (true), review_pre_approval (false), review_request_days (5), staff_can_hide_reviews (false) |
| **ShippingMethod** | code `standard\|express\|pickup` (3 fixed rows, unique), name_it/en, fee (5.90 / 9.90 / 0), cutoff_time, active, sort, updated_at (plan-017); cost_to_shop, carrier `sendcloud\|own_staff\|none` (plan-005) |
| **CapZone** | kind `express\|cod`, cap (5 digits); UNIQUE (kind, cap). An empty list is fail-closed. |
| **JobRun** (`core`, plan-001) | task (registry name), started_at, finished_at, ok, detail | One row per task run; each registry task has its own `max_age` (default 10 min; PayPal reconcile 30 min). Pruned after 14 days. `shop_tick` holds a PostgreSQL advisory lock so runs never overlap. |
| **WatchdogIncident** (`core`, plan-001) | task, opened_at, alerted_at, closed_at | Partial unique: one open incident per task. The **watchdog container** alerts the owner by calling the mail and Telegram adapters **directly** (not the outbox, which needs the tick). `/healthz` returns 503 for an outside uptime monitor. |

## 6. Cart and orders (`cart`, `orders`, plan-005)
| Table | Key fields | Rules |
|---|---|---|
| **Cart** | user (null), session_key_hash, coupon_code (null), updated_at | One per session or user, merged on login. |
| **CartItem** | cart, **variant**, qty, gift_note (≤ 200), gift_wrap | Qty capped at available. No prices stored. |
| **Order** | number (Postgres sequence → `NR-2026-000123`), **channel `online\|store`**, user (null; **plan-007:** NULL → X only, never X → Y), email (null for store; **plan-007:** changes only to the erasure placeholder, see below), name, phone, language, address snapshot + address (null), delivery_method (null for store), payment_option `A\|B\|C` (null for store), status, previous_status, needs_review + review_reason, subtotal, savings, coupon (null), coupon_code (snapshot), coupon_discount, shipping_fee, shipping_cost_to_shop (owner-only), **total**, **deposit_amount** (frozen), access_token_hash, token_expires_at, **pay_token_hash, pay_token_expires_at (15 min), pay_token_used_at** (QR at the door, plan-006 F9), pickup_pin_hash, checkout_key (unique, null for store), cancel_requested_at, cancel_request_reason, **cancel_request_closed_at, cancel_request_outcome** (plan-008, see below), terms_version, privacy_version, expires_at, timestamps per status | Totals and deposit are **frozen** at placement. No one edits them; a correction is an owner credit. CHECK `total > 0` (PayPal cannot charge € 0; the coupon engine keeps ≥ € 0.01), CHECK `0 ≤ deposit_amount ≤ total`. Online orders: CHECK email, delivery_method, payment_option NOT NULL. **plan-007 (`orders/0006_customer_accounts`):** the trigger `orders_order_frozen()` no longer freezes `email` outright. `email` may change **only** to `erased-<order_id>@erased.invalid` (GDPR erasure), only on a finished order (`delivered, cancelled, expired, rejected, delivery_refused, returned, partially_returned`) whose status is unchanged, and never from or to NULL (a store order never gets a placeholder; a final order's email is never blanked). `user_id` may go NULL → X (a guest order linked to an account) but never X → Y. New index `ord_user_created` on (user, -created_at) WHERE user_id IS NOT NULL (My orders). The domain `@erased.invalid` is reserved: checkout rejects it, `notify()` and the order emails skip it. Erasure also blanks `name`, `phone`, `addr_recipient / street / city / phone / notes`, token hashes, `cancel_request_reason`, `placed_ip_key`, `placed_session_hash` (the money columns, `addr_cap`, `addr_province`, lines, payments and events stay). |
| **Cancel request columns** (plan-008, `orders/0007_portal_ops`) | `cancel_request_closed_at` (null), `cancel_request_outcome` (`""` / `approved` / `declined`) | CHECK `ord_cancel_req_outcome`: outcome in the three values AND (`closed_at` IS NULL) = (outcome = `""`) AND a closed request has `cancel_requested_at` set. **"Open"** = `cancel_requested_at` set AND `cancel_request_closed_at` IS NULL AND status in (New, Confirmed); defined once in `orders.selectors.open_cancel_request_q`. A request left behind by a status change (ship, expiry, reject) needs no column write: the status clause makes it not open. A plain cancel or an approve closes it as `approved`, a decline as `declined`, `abort_cancel` reopens it. Partial index `ord_cancel_open` (`cancel_requested_at`) with the same predicate. The `orders_order_frozen()` trigger names its frozen columns, so these two stay writable. |
| **MoneyFormKey** | `key` (UUID, **primary key**, the one-time `form_key` of a money-panel form), order (PROTECT), action `credit\|manual_refund\|reverse\|paypal_refund`, created_at | Inserted in the same transaction as the money row, inside the order lock. A second use fails on the primary key (`IntegrityError` → `StaleOrder`, whole transaction rolled back), which makes a stale POST replayed after re-auth safe. Append-only: trigger `orders_moneyformkey_append_only` refuses UPDATE and DELETE. Index `ord_formkey_order` (order). |
| **OrderLine** | order, **variant** (PROTECT), snapshot product_name_it/en + variant_label + sku, qty > 0, list_price, unit_price, offer_line (null), coupon_share ≥ 0, gift_note, gift_wrap | CHECK `unit_price × qty − coupon_share ≥ 0`. An offer line and a normal line for the same variant may coexist. **No cost columns here**: staff screens, the AI bot and exports read this table. |
| **OrderLineCost** | order_line (1:1), cost_total, profit, computed_at | **Owner-only.** Filled at delivery from `OrderLineLot`, adjusted by returns. Staff code paths never import it, so cost cannot leak by accident. |
| **OrderEvent** | order, type, from_status, to_status, user (null), reason, data (json), at | Append-only timeline. |

**plan-008 indexes on `Order`** (partial, additive): `ord_review` (`-id`) WHERE `needs_review`; `ord_cancel_open` (above); `ord_open_delivery` (`delivery_method`, `status`) WHERE status in (confirmed, shipped, ready_for_pickup); `ord_delivered_at` (`-delivered_at`) WHERE `delivered_at` IS NOT NULL.

Statuses: `new, confirmed, shipped, ready_for_pickup, delivered, rejected, expired, cancelling, cancelled, delivery_refused, partially_returned, returned` (transition table in plan-005).

**Closing rule:** when an order reaches **Cancelled, Expired, Rejected or Delivery refused**, the service writes a **closing `OrderCredit`** for `amount_due − paid`, so its balance is exactly 0 and it never shows up in R3 or with a "Pay balance" button. `expire_due` and `reject` **refuse** (and flag the owner) while `paid ≠ 0` or `needs_review` is set; money must first be refunded through the cancel flow.

## 7. Payments (`payments`, plan-005 base + plan-006 PayPal)
| Table | Key fields | Rules |
|---|---|---|
| **Payment** (ledger) | order, kind `payment\|refund\|reversal\|reinstatement`, method `paypal\|cash\|card_terminal\|bank_transfer`, amount > 0, reference (required for card / bank, optional for cash), **related_payment** (FK self, null), paypal_capture_id, paypal_refund_id, paypal_event_key, paypal_fee, paypal_net, verified_at, recorded_by (staff, null), initiated_by (owner, null), note, created_at | Append-only. **CHECK** `method='paypal'` ⇒ `recorded_by IS NULL` and a PayPal id is set; non-PayPal ⇒ all PayPal ids NULL. CHECK `kind='payment' AND method='paypal'` ⇒ `paypal_capture_id NOT NULL`; CHECK `kind='refund' AND method='paypal'` ⇒ `paypal_refund_id NOT NULL`. Unique `paypal_capture_id WHERE kind='payment'`, unique `paypal_refund_id`, unique `paypal_event_key`. PayPal rows only via the writers in `orders.services.ledger_paypal`, called only by `payments.services.gate` (D0006). The link to the attempt that produced a row is a reverse FK owned by `payments` (`PaymentAttempt.payment`, `RefundAttempt.payment`), not a column here. Non-PayPal refunds only via `record_manual_refund` (owner, amount ≤ non-PayPal paid − earlier refunds, always with a credit). |
| **OrderCredit** | order, amount > 0, reason, return_request (null), created_by, created_at | Append-only. Σ credits ≤ total. Owner or cancel / refuse / return services only. A PayPal refund's credit is linked from `RefundAttempt.credit` (reverse FK). |
| **PaymentAttempt** | public_id (UUID → PayPal `custom_id`), order, purpose `full\|deposit\|balance`, amount (CHECK > 0), currency (CHECK EUR), seq (per order), invoice_id (unique), paypal_order_id (unique), paypal_capture_id, status `created\|capturing\|pending\|captured\|declined\|voided\|expired\|failed\|needs_owner`, status_reason, capture_try, capture_request_id, last_paypal_status, last_checked_at, check_count, final_check_at, created_by, session_hash, via_pay_token, created_at, expires_at, capture_started_at, finished_at, payment (OneToOne `orders.Payment`, null) | CHECK `captured` ⇒ payment set. Partial unique: one open attempt (`created`, `capturing`, `pending`) per order. `capturing` and `pending` count as **payment in flight**. |
| **RefundAttempt** | request_id (UUID, unique, saved before the call; also the refund `custom_id`), order, capture (FK Payment), amount, reason `return\|cancel\|refused\|late\|correction\|dashboard`, status `pending\|completed\|failed\|unknown`, paypal_refund_id (unique), error_text, initiated_by (null only for `dashboard`), created_at, first_call_at, finished_at, payment (OneToOne, null), credit (OneToOne `OrderCredit`, null) | CHECK `completed` ⇒ payment set. `pending` counts as payment in flight. |
| **PayPalWebhookEvent** | event_id (unique), event_type, resource_type, resource_id, raw_body, headers, status `received\|ok\|ignored\|error\|failed`, tries, next_try_at, received_at, processed_at, error_text | Stored only after the signature check on the raw body; processed later by a tick task, always by re-fetching the resource. `raw_body` and `headers` are blanked after 90 days. |
| **PayPalCheck** | mode, client_id_hash, webhook_id, merchant_id_hash, ok, detail, checked_at | One row per `manage.py paypal_check` run. Go-live accepts the newest run only if it matches the current settings. |

**Computed** (D0004): `amount_due = total − Σ credits` · `paid = Σ payment + Σ reinstatement − Σ refund − Σ reversal` · `balance = amount_due − paid`.

## 8. Fulfilment (`fulfilment`, plan-008)
`fulfilment` is its own layer, **between `payments` and `orders`** (`.importlinter`): it may import `orders`; `orders` never imports it. `orders` reaches it only through hooks: the **ship check** (`orders.hooks.register_ship_check`, enforces "a Standard order ships only with a live shipment that has a tracking number or a Sendcloud label", so every path to Shipped obeys it) and the **mail extras** (`register_mail_extras`, adds carrier name, number and link to the "shipped" mail). Both are registered in `FulfilmentConfig.ready()`. Only `fulfilment` writes `Shipment`. Build A (`fulfilment/0001_initial`) creates `Shipment` in full with manual tracking only; Build B part 2 (`fulfilment/0002_sendcloudwebhookevent`) adds `SendcloudWebhookEvent` and fills the Sendcloud columns. Privacy section `fulfilment` (rank 15, between orders and payments): blocker `label_open`, export carrier + tracking, erase deletes label files and blanks webhook bodies and staff void reasons.

| Table | Key fields | Rules |
|---|---|---|
| **Shipment** | order (PROTECT, `related_name=shipments`), source `manual\|sendcloud`, status `label_pending\|label_created\|in_transit\|delivered_by_carrier\|problem\|voided`, **external_ref** (UUID, unique; sent to Sendcloud as `external_reference`, so a lost answer can be looked up), carrier_code (20), carrier_name (60), tracking_number (≤ 40), tracking_url (≤ 300), sendcloud_parcel_id (BigInt, unique, null), **sendcloud_shipment_id** (≤ 64, string; the cancel call needs it), label_file (private storage, null), weight_g (null), carrier_status_code / carrier_status_text / carrier_status_at (last webhook), created_by, created_at, voided_at, voided_by, void_reason (≤ 200) | A manual shipment is created as `in_transit` (there is no label stage). `label_pending` = a Sendcloud request was started and its outcome is not known yet ("Check again" after 10 minutes). A refused label becomes `voided` with a fixed `void_reason`. The label PDF is deleted 30 days after shipping, when the order is final, or when the shipment is voided. A replaced shipment stays as `voided`. **Carrier "delivered" never marks the order Delivered by itself.** Staff confirm it through `deliver()`, which still needs balance = 0. |

Constraints on `Shipment`:
| Name | Rule |
|---|---|
| `ful_one_live` | partial unique (order) WHERE status ≠ `voided`: one live shipment per order |
| `ful_manual_shape` | source = `manual` ⇒ `sendcloud_parcel_id` IS NULL AND `tracking_number` ≠ `""` |
| `ful_sendcloud_shape` | source = `sendcloud` ⇒ status in (`label_pending`, `voided`) OR `sendcloud_parcel_id` IS NOT NULL |
| `ful_voided` | (status = `voided`) = (`voided_at` IS NOT NULL) |
| `ful_tracking_format` | `tracking_number` = `""` OR matches `^[A-Z0-9-]{4,40}$` (the service upper-cases first) |
| `ful_tracking_url_https` | `tracking_url` = `""` OR starts with `https://` |
| index `ful_carrier_delivered` | (`status`, `-carrier_status_at`) WHERE status = `delivered_by_carrier` (the "carrier delivered" list, Build B) |

**SendcloudWebhookEvent** (Build B part 2, `fulfilment/0002_sendcloudwebhookevent`): one row per delivery with a valid signature (a bad signature stores nothing).
| Column | Rules |
|---|---|
| event_key (64) | sha256 of the raw body, unique: a retry is a duplicate |
| action (≤ 60), parcel_id (BigInt, indexed, null), status_code (≤ 20), event_at (null) | parsed from the body; `event_at` is the carrier's change time, else Sendcloud's processing time |
| raw_body (binary, null) | blanked after 90 days (the only column that can hold personal data); also blanked on erasure |
| received_at, processed_at | |
| result | `ok\|ignored\|unknown_parcel\|stale\|error` (`ignored`: other action or a voided shipment; `stale`: older than the stored carrier status) |
| error_text (≤ 200) | short reason, never body content |

Signature checked first, deduped, ordered by `carrier_status_change_timestamp`, feeds the `Shipment` carrier status only (never `Order.status` or money). Runbook: [docs/ops/sendcloud.md](../ops/sendcloud.md).

Carrier keys and tracking links live in one table, `apps/fulfilment/carriers.py` (`brt, gls, poste, sda, dhl, ups, other`; `https://` templates only, the number is URL-quoted; `other` has no link).

## 9. Marketing (`offers` plan-010, `coupons` plan-011, `content` plan-009)

The `content` app starts in plan-003 with one table. plan-009 adds the rest.

| Table | Key fields | Rules |
|---|---|---|
| **ContactMessage** (plan-003) | name (≤ 100), email (≤ 254), phone (≤ 20, optional), message (10–2000 characters), language `it\|en`, privacy_version (≤ 40), ip_key (≤ 64, salted hash, never the raw IP), created_at, handled_by (FK user, null, SET_NULL), handled_at (null) | Holds personal data: purged after the retention window (24 months). CHECK name not blank, message length 10–2000, language in it / en. Index on created_at. |
| Table | Key fields | Rules |
|---|---|---|
| **Offer** | slug, title_it/en, starts_at, ends_at, priority, max_qty_per_order (null), hide_when_sold_out, strip_banner (FK Banner), shop_banner (FK Banner), created_by | Status computed from the time. |
| **OfferLine** | offer, **variant**, discount_type `pct\|amount\|fixed`, value, offer_qty, sold_qty, reserved_qty (CHECK `0 ≤ sold_qty + reserved_qty ≤ offer_qty`), starts_at, ends_at (copied from the offer) | `offer_qty ≤ available` at save. Exclusion constraint (btree_gist): one variant in only one offer for overlapping times. |
| **OfferUse** | offer_line, order_line (**unique**), qty > 0, status `active\|released\|consumed` | The offer-qty reservation (plan-005 O4). Idempotent like StockReservation. Released on cancel, expire, reject and delivery refused. |
| **Coupon** | code (unique, upper), internal_name, text_it/en, kind `pct\|amount\|free_shipping`, value, max_discount, starts_at, ends_at, min_subtotal, scope `all\|categories\|products`, skip_offer_items (true), total_limit, per_customer_limit (1), personal, paused, created_by | |
| **CouponTarget** | coupon, mode `include\|exclude`, category (null), product (null) | CHECK exactly one of category / product. A product includes all its variants. |
| **CouponAllowedCustomer** | coupon, user | For personal coupons. |
| **CouponUse** | coupon, order (**unique**), user (null), email_norm, status `active\|released\|consumed` | Reserved at placement; released on cancel, expire, reject and delivery refused. |
| **Page** (plan-009 slice B, built 2026-12-27) | kind `system\|custom`, key (system: privacy, cookie, terms, returns, shipping, faq, about, corporate; "" for custom), slug (custom only), in_footer, the **draft**: title_it/en, meta_it/en, body_it/en (sanitised HTML), faq (JSON, FAQ page only), lead_image (FK PageImage, PROTECT, About only), draft_image_ids (array), draft_digest, published_digest, first_published_at, created_by, created_at, updated_at | The draft lives on the page. Migration `content.0003_pages` seeds the 8 system pages. Trigger `content_page_guard`: a system page cannot be deleted and its kind/key cannot change. CHECK kind, shape (system has a key and no slug, custom the reverse), faq only on the FAQ page, lead image only on About; partial uniques on key (system) and slug (custom). |
| **PageVersion** (plan-009 slice B) | page (FK, PROTECT), number (≥ 1, unique per page), **code** (≤ 20, unique: `<key>-v<n>`, custom `p<id>-v<n>`), title_it/en, meta_it/en, body_it/en, faq, lead_image, image_ids, digest, effective_from, published_at, published_by, withdrawn_at | **Immutable** (trigger `content_pageversion_guard`: only `withdrawn_at` NULL → a value may change; a system page's versions cannot be deleted). The live version = the latest `effective_from ≤ now`, not withdrawn (tie: the higher number). Orders store `terms_version` / `privacy_version`, contact messages and Google sign-up consents store the privacy code: the live code at that moment. No built-in version yet = `settings.LEGAL_VERSION` (`legal-2026-12-v0`) / `contact-2026-12-v0`. **Legal evidence** = the version code + the `shop.settings_changed` audit at that time, because live fields (`[pay_later_limit]`…) render from the current shop settings. |
| **PageImage** (plan-009 slice B) | file (`pages/<uuid>.webp`, long side ≤ 1600 px), width, height, created_by, created_at | Uploaded by the owner from the editor. Daily task `content.purge_page_images` deletes images older than 2 days that no draft or version uses (advisory lock `IMAGE_LOCK`, also taken by every write that references images). |
| **Banner** (plan-009 slice A, built 2026-12-26) | slot `hero\|promo_a\|promo_b`, name, status `draft\|published`, starts_at, ends_at, published_at, eyebrow_it/en, headline_it/en, accent_it/en, text_it/en, cta_text_it/en, cta_kind, cta_ref, cta2_* (hero only), position, tone, focus (3x3 grid), image, image_small, image_mobile, image_w/h, mobile_w/h, image_luma, mobile_luma, created_by, created_at, updated_at | Status (live / scheduled / waiting / ended) is derived. Per slot the latest start in window wins; no live banner = the built-in default. Offers keep their own banner images (plan-010), so there is no offer_strip / offer_shop kind and no FK from Offer. Previewed with the real partials in an iframe. |
| **ContactMessage** | name, email, phone, message, privacy_version, created_at, handled_by, handled_at | |

## 10. After-sales (`returns` plan-012, `reviews` plan-013)
| Table | Key fields | Rules |
|---|---|---|
| **ReturnRequest** | number, order, status `requested\|approved\|rejected\|received\|refunded\|closed`, reason, created_by (customer or staff), photo, refund_shipping, refund_amount (CHECK ≥ 0), note | Only Delivered / Partially returned orders inside the window, returnable products only. Service under the order lock: Σ ReturnLine.qty (not rejected) ≤ OrderLine.qty, and refund ≤ still refundable. |
| **ReturnLine** | return_request, order_line, qty > 0, reason, outcome `stock\|damaged` (default stock), refund_amount, cost_amount (owner-only), received_by, received_at | Stock goes back to the **same lots** (via OrderLineLot) or into DamagedLot. Refund = Payment(refund) + OrderCredit of the same amount. |
| **Review** | product, user, order_line (null → no "verified purchase" badge), stars 1–5, title, comment, language, status `published\|pending\|hidden`, hidden_reason, hidden_by, hidden_at, returned_flag, created_at, updated_at | unique (product, user). Only published reviews count in the rating. |
| **ReviewReply** | review (1:1), text_it/en, author, created_at | |

## 11. AI chat bot (`chat`, plan-016)
| Table | Key fields | Rules |
|---|---|---|
| **ChatSettings** (singleton) | enabled, welcome_it/en, monthly_cap_eur, provider, model, system_prompt_version | API key only in `.env`. |
| **HouseAnswer** | question_it/en, answer_it/en, active | Owner-written extra answers. |
| **ChatSession** | public_id (UUID), user (null), session_key_hash, language, started_at, purge_after (30 days) | |
| **ChatMessage** | session, role `user\|assistant\|tool`, content, tool_name, unanswered (bool), tokens_in, tokens_out, cost, created_at | Deleted with the session after 30 days. |
| **ChatUsageMonth** | month, tokens, cost | Stops the bot at the spend cap. |

---

## 12. Diagrams (core relations)

### 12.1 Catalogue and stock
```mermaid
erDiagram
  Category ||--o{ Product : has
  Product ||--o{ ProductImage : shows
  Product ||--o{ ProductOption : "max 2"
  ProductOption ||--o{ OptionValue : has
  Product ||--|{ Variant : "sold as"
  Variant ||--|| VariantStock : "lock row"
  Supplier ||--o{ Purchase : from
  Purchase ||--|{ PurchaseLine : lines
  PurchaseLine ||--|| StockLot : creates
  Variant ||--o{ StockLot : "FIFO lots"
  Variant ||--o{ DamagedLot : damaged
  Variant ||--o{ StockMovement : history
```

### 12.2 Orders, stock use and money
```mermaid
erDiagram
  User ||--o| CustomerProfile : has
  User ||--o{ Address : saves
  User ||--o{ Order : places
  Order ||--|{ OrderLine : lines
  Variant ||--o{ OrderLine : sold
  OrderLine ||--o{ StockReservation : reserves
  OrderLine ||--o| OrderLineCost : "owner-only cost"
  OrderLine ||--o{ OrderLineLot : "FIFO parts"
  StockLot ||--o{ OrderLineLot : "used by"
  Order ||--o{ OrderEvent : timeline
  Order ||--o{ PaymentAttempt : "PayPal tries"
  PaymentAttempt ||--o| Payment : "verified capture"
  Order ||--o{ Payment : ledger
  Order ||--o{ OrderCredit : credits
  Payment ||--o{ RefundAttempt : refunds
  Order ||--o{ Shipment : ships
```

### 12.3 Marketing and after-sales
```mermaid
erDiagram
  Offer ||--|{ OfferLine : lines
  Variant ||--o{ OfferLine : "on offer"
  OfferLine ||--o{ OfferUse : reserves
  OrderLine ||--o| OfferUse : uses
  Coupon ||--o{ CouponTarget : scope
  Coupon ||--o{ CouponUse : uses
  Order ||--o| CouponUse : applies
  Order ||--o{ ReturnRequest : returns
  ReturnRequest ||--|{ ReturnLine : items
  OrderLine ||--o{ ReturnLine : returned
  Product ||--o{ Review : reviews
  Review ||--o| ReviewReply : reply
  Page ||--|{ PageVersion : versions
  Order }o..|| PageVersion : "terms_version code"
```

## 13. Open points for the plans
- **plan-005 v2.1** (from this review): rename `ProductStock` → `VariantStock` and `product` → `variant`; `Order.channel` + counter-sale transition row; closing credit on final statuses; `expire_due` / `reject` refuse while money or review is present; `record_manual_refund`; `Cancelling → New` abort; `PartiallyReturned → PartiallyReturned / Returned` rows (or plan-012 adds them); `related_payment` name; `total > 0`; cost moved to `OrderLineCost`; pay-token fields; cancel-request fields; release on reject and refused.
- **plan-006**: done in the build (`related_capture` → `related_payment`, attempt links as reverse FKs).
- plan-004 (answered 2026-12-12): `on_hand = Σ lot.qty_left` is enforced by services **and** a deferred DB constraint trigger, plus the `stock_check` job (see §4). The job also compares movements and lot rows. plan-005 registers its own check with `stock.checks.register_check` for `reserved = Σ active StockReservation` and `OfferLine.reserved_qty / sold_qty = Σ OfferUse`.
- plan-008: does the Sendcloud webhook feed `Shipment.status` (yes, signature-checked), and who confirms Delivered for Standard orders (staff, one tap from the "carrier delivered" list).
- Owner decisions D1–D8 are recorded in [BRD 00 §6.2](../BRD/00-overview.md): B / C only with Express or Pickup; staff cancel only unpaid orders; staff see own purchase rates for 24 h; coupon / offer qty back on refused, not on return; damage loss at write-off (`DamagedLot` shows "at risk" until then); counter sale applies offers, optional coupon and customer; owner may override C rules with a reason; owner 2FA optional.
- plan-016: provider adapter fields in `ChatSettings` once the owner gives the API.
