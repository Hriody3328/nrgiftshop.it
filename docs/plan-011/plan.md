# Plan 011 — Coupons
Status: **built 2026-12-18** (C1–C5, reviewer + security-auditor, fix round 1; not committed yet) · approved for building 2026-12-18 (owner accepted the recommended defaults for Q1–Q7; Q6 as amended by the 2026-12-17 change log note) · **v1.1** (adversarial review 2026-12-15: approve with amendments; the section "Review amendments v1.1" at the end overrides everything above it) · Created: 2026-12-15 · Requirement: [BRD 12](../BRD/12-coupons.md) (+ [BRD 04 §3, §6](../BRD/04-portal.md), [BRD 01 §5](../BRD/01-storefront.md), [BRD 09](../BRD/09-returns.md)) · Builds on: [plan-005](../plan-005/plan.md) (O2, O3, O4, O13, O14, V25, V26, V27, V30) · Decisions: [0006](../decisions/0006-paypal-verification-gate.md), [0008](../decisions/0008-solid-coding-principles.md), [0009](../decisions/0009-mobile-first.md)

> **What this plan owns:** the coupon rules, the coupon pricing provider, coupon-use reservation, the shopper "apply code" flow (cart drawer, cart page, checkout, `?coupon=` link), and the owner portal screens Marketing → Coupons.
> **Payment bypass rule (D0006):** a coupon only lowers `coupon_discount` (or waives shipping) inside `quote()`. It never writes a Payment or a credit and never confirms an order. `total > 0` stays enforced in the DB, so an order is never "free" and never skips PayPal.
> **Out of scope (later plans):** automatic coupons (birthday plan-007, review plan-013, newsletter), the "Send sorry coupon" button and its staff permission (plan-008, using the K30 service built here), R20 report (plan-014), bulk codes (phase 2), return refunds (plan-012 reads `OrderLine.coupon_share`).

## Goal and acceptance criteria

### Functional
| # | Criterion |
|---|---|
| F1 | The owner creates a coupon in the portal with: code, internal name, customer text IT/EN, Active/Paused, type (% / € / free shipping), value, max discount (for %), start/end (Europe/Rome), minimum order, scope (whole cart / categories / products) + exclusions, total uses, uses per customer, personal recipients. A live preview shows the cart line the customer will see. |
| F2 | A shopper applies one code in the cart drawer, on the cart page, at checkout, or through a `…?coupon=CODE` link on any storefront page. The code is kept for the session and can be removed. |
| F3 | Cart and checkout summaries show the coupon as its own line ("NATALE10 −€ 6,00") plus the customer text. "You save" = offer savings + coupon discount. |
| F4 | Calculation order: offer prices → coupon → shipping (free-shipping threshold uses subtotal − discount) → deposit (on the final total). |
| F5 | The server re-checks every rule at placement. The order stores `coupon_code`, `coupon_discount` and a pro-rata `coupon_share` per line, spread over eligible lines only. |
| F6 | A coupon use is reserved at placement, released on cancel / expire / reject / delivery refused, consumed on deliver. A return does not give the use back. |
| F7 | Clear messages: invalid, expired, "minimum € 40, you need € 8 more", not valid on offer items, does not apply to these items, already used, used up, nothing to waive (free shipping). |
| F8 | Counter sale (service only): an optional coupon is reserved and consumed in the same transaction. |
| F9 | Portal list: code, type, value, dates, uses / limit, discount given, status. Actions: New, Pause / Resume, Duplicate, End now. Owner-only writes; staff read-only. Every write is audit-logged. |
| F10 | IT/EN everywhere. The tracking page, the "placed" email and the shop's new-order alert show the coupon line / code. |

### Rules (each has a test; the reviewer cites them as K-numbers)
| # | Rule |
|---|---|
| K1 | **Code.** Normalise `strip().upper()`. Format `^[A-Z0-9][A-Z0-9-]{2,39}$`. Stored upper-case, unique (CHECK `code = upper(code)` + UNIQUE). Anything failing the format is refused **without a DB lookup**. |
| K2 | **Usable window.** Usable only when `status = active` and `starts_at ≤ now < ends_at` (`ends_at` NULL = no end). Display status is derived: Scheduled / Active / Paused / Expired / Used up. |
| K3 | **Kinds.** `percent`: value 0.01–100, optional `max_discount > 0`. `amount`: value > 0, no max. `free_shipping`: value 0, no max. DB CHECKs. |
| K4 | **Eligible line** = (a) **not on offer** (`QuoteLine.on_offer`; fixed rule, no toggle, BRD 12 §1 default) and (b) in scope (whole cart, or its category included, or its product included; product = all variants) and (c) neither its product nor category excluded. A "categories" / "products" scope with an empty include list matches nothing. |
| K5 | **Minimum** compared with `q.subtotal` (whole cart after offer prices, before coupon; BRD wording). Below: soft error with the missing amount. |
| K6 | **Discount maths.** `E` = Σ line_total of eligible lines. Percent: `d = round_half_up(E × v / 100)`, capped at `max_discount`. Amount: `d = min(v, E)`. Then `d = min(d, subtotal − 0.01)` (existing `apply_discount`). If `d = 0` the coupon is not applied. Decimal, 2 places, ROUND_HALF_UP. |
| K7 | **Allocation.** `coupon_share` spread over **eligible lines only** with the existing `pricing.coupon_share()` largest remainder; ineligible lines get 0. Σ shares = `coupon_discount`; each share ≤ its line_total (DB CHECK `ord_line_share_le_line` still holds). Shares are computed in `quote()` (`QuoteLine.coupon_share`), not in `create_lines`. |
| K8 | **Free shipping** applies only when delivery ≠ pickup, the method is active with fee > 0, and shipping is not already free by threshold. It sets `state.shipping_waived = True` (discount 0); the use records `shipping_waived = fee`. Otherwise soft error `nothing_to_waive` (use not wasted). Express included by default (Q2). Not allowed at the counter. |
| K9 | **Provider order** stays base → offer → coupon → shipping → deposit. `ShippingProvider` already compares `subtotal − coupon_discount`; the cart free-shipping bar and `free_ship_left` must use the same value (bug fix: today `q.subtotal`). |
| K10 | **Use counting.** A use counts while `state IN (reserved, consumed)`. Total limit `max_uses`; per-customer limit `max_uses_per_customer` (default 1, NULL = unlimited). A use belongs to a customer when it has the **same user_id OR the same email_key**. `email_key` = lower-case, trimmed, `+tag` removed from the local part. |
| K11 | **Personal coupon** has recipients (user and/or email_key); it matches by user_id, or by the email_key of the account email (logged in) or the checkout email (guest). |
| K12 | **Identity availability.** Logged in: checked everywhere. Guest drawer / cart: per-customer and personal checks are *pending*; the line shows "Checked at checkout". Checkout page with a valid typed email: checked. Placement and counter: always checked. |
| K13 | **One coupon per order.** The session holds one code; applying another replaces it. DB: `CouponUse.order` unique. |
| K14 | **What placement stores.** `Quote.coupon_code` is set only when the coupon **applied**. `Order.coupon_code = q.coupon_code` (today never written). A code entered but not applied is ignored (the customer saw it not applied; the fingerprint proves it). The fingerprint also covers `coupon_code`, `coupon_stamp` and the per-line shares. |
| K15 | **Specific refusal.** When the fingerprint mismatches and `q.coupon_error` is set, `place_order` raises `CouponRefused(q.coupon_error)` (409) instead of the generic `PriceChanged`. |
| K16 | **Reserve under lock** (lock step 5, after VariantStock and offer lines): `select_for_update` the Coupon row by id, then re-check: `updated_at` equals the quote's `coupon_stamp` (else `PriceChanged`), status and window at `now()`, total uses, per-customer uses, personal match. Insert `CouponUse(reserved, discount, shipping_waived, user, email_key)`. Any failure raises `CouponRefused`; the whole placement rolls back. |
| K17 | **Release** flips `reserved → released` for the order: one UPDATE, idempotent, no Coupon lock. Runs from the existing `release_stock` (expire, reject, refuse, finish cancel). |
| K18 | **Consume** flips `reserved → consumed` on deliver (idempotent), even if the coupon was paused / ended / edited after placement. A missing reserved row is logged (`marketing.coupon_use_missing`) and never blocks delivery. |
| K19 | **Returns** never release a consumed use (BRD 12 §3, D4). |
| K20 | **Counter sale.** `coupon_code: str = ""` replaces `coupon: object`. Identity = `customer` if given; per-customer and personal checks only with a customer; a personal coupon without a customer is refused. Reserve and consume in the same transaction. Any coupon error raises `CouponRefused`. |
| K21 | **DB guards.** `Order.coupon_code` added to the frozen-columns trigger. New CHECK `coupon_discount = 0 OR coupon_code <> ''`. CouponUse: unique(order), state CHECK, timestamp-per-state CHECK. Coupon / CouponUse FKs PROTECT (a used coupon cannot be deleted). |
| K22 | **Messages** (`marketing/messages.py`, msgids translated in the view). One generic "This code is not valid." for unknown, paused, not started and personal mismatch (no enumeration, Q3). Specific: expired, used up, already used, minimum (with missing amount), offer items only, not applicable, nothing to waive, checked at checkout. |
| K23 | **Rate limits** (`apps.core.ratelimit.check_all`, outside transactions): apply + link capture share `cpn:ip` 20 / 10 min, `cpn:ses` 10 / 10 min, `cpn:usr` 10 / 10 min. Over the limit: apply → 429, link param silently ignored. Cart GET, drawer, `checkout/quote/` and placement only re-evaluate the stored code. |
| K24 | **Hard vs soft.** Hard errors (invalid, expired, used up, already used) remove the code from the session. Soft errors (minimum, offer only, not applicable, nothing to waive, pending identity) keep it. |
| K25 | **Portal permissions.** List and detail for owner and staff (staff read-only, see recipient count, not emails). Writes owner-only: `require_role(OWNER)` + service re-check (`require_owner` on a fresh actor). allauth `reauthentication_required(allow_get=True)` on create, edit, resume. Pause and End now need no re-auth. Stale guard `loaded_at` vs `Coupon.updated_at` under the row lock (409). |
| K26 | **After the first use** (any CouponUse row) `code`, `kind`, `value`, `max_discount` are locked (use Duplicate). `max_uses` cannot go below the used count. No delete in v1. Duplicate = pre-filled New form, empty code, status Paused, same scope and recipients. End now sets `ends_at = now`; refused before start (use Pause). |
| K27 | **Audit.** `log_activity` actions `marketing.coupon.created / updated / paused / resumed / ended / personal_created`. Data: coupon id, code, changed field names; recipients as a count (no PII). |
| K28 | **Live preview** is an owner POST that writes nothing. It renders the **same** partial the storefront uses (`storefront/cart/_coupon_line.html`) for a sample cart (default € 60, editable), IT and EN. |
| K29 | **Display.** `Quote.total_savings = savings + coupon_discount` for "You save". Coupon line shows `−coupon_discount`, or "Free shipping" for K8. |
| K30 | **Personal coupon service** `create_personal_coupon(*, actor, recipient_user=None, recipient_email="", kind, value, valid_days, source)`. Owner-only now. Code `NR-XXXXXXXX` (Crockford alphabet, 8 chars, `secrets`), max_uses 1, per-customer 1, personal. Plans 007, 008, 013 call it; plan-008 decides staff access. |
| K31 | **Offer seam for plan-010.** `QuoteLine.on_offer: bool = False`, filled by the offer provider. Until plan-010 nothing is on offer. plan-010 must set it on every split offer line. |

## Approach (and rejected alternative)
- **New app `apps.marketing`**, layered `portal | storefront > marketing > orders`. It owns `Coupon`, `CouponTarget`, `CouponRecipient`, `CouponUse` (`CouponUse.order` OneToOne to `orders.Order`, following V26). plan-010 offers can live in the same app. `orders` never imports `marketing`.
- **Provider registry in `orders`.** `pricing_providers.py` gains fixed slots `base, offer, coupon, shipping, deposit` plus `register_provider(slot, provider)` (only `offer` and `coupon`), `get_providers()` (the only accessor) and `register_facts_loader(slot, fn)`. `MarketingConfig.ready()` registers `CouponProvider` and the coupon facts loader. The direct users of `DEFAULT_PROVIDERS` (`pricing.quote`, `placement.py:337`, `_common.release_stock:121`, `lifecycle._deliver_locked:225`, `counter.py:30`) switch to `get_providers()` at call time. `DEFAULT_PROVIDERS` stays as the no-op fallback. A marketing system check fails if `apps.marketing` is installed and the slot holds the no-op.
- **`quote()` stays pure.** `build_context` calls the registered facts loaders and stores their frozen results in `QuoteContext.facts["coupon"]` (coupon row, include/exclude ids, recipient match, use counts for this identity). The provider reads only those facts. `reserve` re-checks under lock (K16) and compares `coupon_stamp`.
- **Shopper code lives in the session** (`session["coupon_code"]`, helper `marketing/session.py`). Session data survives `cycle_key()` at login; no Cart migration, no Cart rows for link clickers or bots. Cleared after a successful placement.
- **`?coupon=` capture by middleware** `apps.marketing.middleware.CouponLinkMiddleware` after Session and Auth: GET/HEAD only, non-portal / non-admin / non-static paths, only when `coupon` is in the query. Format check, rate limit, store, then 302 to the same URL without `coupon` (keeps the code out of Referer, analytics, caches). No inline script.
- **Rejected:**
  - coupons inside `orders` (puts marketing admin and recipients in the money core, breaks V26: `Order.coupon` was dropped on purpose);
  - a `Cart.coupon_code` column (migration, merge rule, a Cart row per link click);
  - a view decorator for `?coupon=` (misses pages, duplicates code);
  - an impure provider querying the DB inside `quote()` (breaks O13 property tests and "same numbers everywhere").

## Work packages (non-overlapping files)
Build order: **C1 → C2 → (C3 ∥ C4) → C5.**

| WP | Owner files | Content |
|---|---|---|
| **C1 Orders seams** | `apps/orders/pricing.py`, `pricing_providers.py`, `fingerprint.py`, `selectors.py`, `errors.py`, `emails.py`, `cart/selectors.py`, `services/placement.py`, `services/_lines.py`, `services/_common.py`, `services/lifecycle.py`, `services/counter.py`, `migrations/0006_coupon_guards.py`, `apps/orders/tests/{test_pricing,test_fingerprint,test_place_order,test_counter_access,test_db_guards,test_selectors,pricing_helpers}.py` | `VariantInfo.product_id / category_id`; `CustomerRef(user_id, email)`; `QuoteContext.coupon_code / customer / facts`; `QuoteLine.on_offer / coupon_share`; `QuoteState` / `Quote`: `coupon_code`, `coupon_stamp`, `coupon_error`, `notes`, `total_savings`; registry (slots, `register_provider`, `get_providers`, `register_facts_loader`, `load_facts`, test snapshot/restore); Protocol `reserve(order, quote)`; fingerprint fields (K14); `build_context(..., coupon_code="", customer=None)`; `cart_view(..., coupon_code="", customer=None)` + `free_ship_left` fix (K9); `PlaceOrderInput.coupon_code`, `Order.coupon_code` written, K15; `create_lines(order, qlines)` uses `ql.coupon_share` and asserts Σ = discount; `CouponRefused(OrderError)` (409); counter `coupon_code` (K20); `tracking_view` adds subtotal / coupon / shipping; email contexts add `coupon_code, coupon_discount`; migration (frozen trigger + CHECK `ord_coupon_needs_code`). |
| **C2 Marketing app** | `apps/marketing/{__init__,apps,models,identity,rules,facts,provider,messages,session,middleware,checks,selectors}.py`, `apps/marketing/services/{__init__,_common,coupons,uses,personal}.py`, `apps/marketing/migrations/0001_initial.py`, `apps/marketing/tests/*`, `config/settings/base.py` (INSTALLED_APPS after `apps.orders`; MIDDLEWARE after `AuthenticationMiddleware`), `.importlinter` (marketing layer under portal / storefront), `pyproject.toml` (mypy files `apps/marketing`) | `identity.normalize_code`, `email_key`; `rules.evaluate(facts, lines, subtotal, ctx) -> CouponOutcome` (pure, K2–K8, K10–K12, precedence below); `facts.load_coupon_facts` (≤ 4 queries); `provider.CouponProvider` (quote via `rules`, reserve / release / consume via `services.uses`); `services.coupons`: `create_coupon`, `update_coupon`, `pause`, `resume`, `end_now`, `generate_code`; `services.personal.create_personal_coupon` (K30); selectors `coupon_list`, `coupon_detail`, `product_choices`, `category_choices`; session helpers, middleware (K23), `messages.COUPON_TEXTS`, system check. |
| **C3 Storefront** | `apps/storefront/views/coupon.py` (new), `views/cart.py`, `views/checkout.py`, `urls.py`, `forms_coupon.py` (new), `forms_checkout.py` (QuoteForm + optional `email`), `context_processors.py` (`sf.coupon_code`), `templates/storefront/cart/{_summary,_coupon,_coupon_line,drawer,page}.html`, `templates/storefront/checkout/{_summary,checkout}.html`, `templates/storefront/orders/tracking.html`, `templates/storefront/partials/coupon_banner.html`, `templates/storefront/base.html`, `templates/notify/order_placed/*`, `templates/notify/order_new_alert/*`, `static/storefront/css/{cart,checkout}.css`, `apps/storefront/tests/{test_coupon_views,test_coupon_link,test_checkout_views,test_cart_views,test_tracking_views}.py`, `tests/e2e/test_coupon_storefront_ui.py` | Apply / remove endpoints; coupon block in drawer, cart page and checkout; K24 session handling; K15 / `CouponRefused` mapping (409 + notice); clear code after placement; coupon line and "You save" (K29); progress bar on `subtotal − coupon_discount`; tracking / email lines. |
| **C4 Portal** | `apps/portal/marketing/{__init__,urls,views,views_preview,forms,texts}.py`, `apps/portal/urls.py`, `apps/portal/menu.py`, `templates/portal/coupons/{list,_rows,form,_preview,_code_field,_product_picks}.html`, `static/portal/marketing.css`, `apps/portal/tests/test_coupon_pages.py`, `tests/e2e/test_coupon_portal_ui.py` | List, New (+ `?from=` duplicate), Edit / read-only, Pause, Resume, End now, preview, generate code, product search picker. Menu: `coupons` → roles ALL, `path="/portal/coupons/"`; `new-coupon` → `path="/portal/coupons/new/"`. |
| **C5 i18n, mobile, docs** | `locale/{it,en}/LC_MESSAGES/django.po` (+ `.mo`), `tests/e2e/test_mobile_layout.py`, `docs/ROADMAP.md` | Merge msgids (repo merge workflow), IT translations, compile, new pages in the mobile matrix, ROADMAP status. |

**Error precedence in `rules.evaluate`** (first match wins):
1. Format / unknown / paused / not started / personal mismatch → `invalid` (generic, hard).
2. Expired → `expired` (hard).
3. Total uses reached → `used_up` (hard).
4. Per-customer reached → `already_used` (hard).
5. `subtotal < minimum` → `minimum` (soft, `missing=`).
6. No eligible line: all in-scope lines on offer → `offer_only`, else `not_applicable` (soft).
7. Free shipping with nothing to waive → `nothing_to_waive` (soft).
8. Identity unknown and coupon personal or per-customer limited → applied with the `pending` note.

## Data / migrations
```text
marketing.Coupon
  code char(40) UNIQUE, CHECK code = upper(code) and the K1 regex · name char(120) · text_it, text_en char(160)
  status active|paused · kind percent|amount|free_shipping · value dec(10,2) · max_discount dec(10,2) NULL
  starts_at timestamptz · ends_at timestamptz NULL (CHECK ends_at > starts_at)
  min_subtotal dec(10,2) NULL (≥ 0) · applies_to all|categories|products
  max_uses int NULL (≥ 1) · max_uses_per_customer int NULL default 1 (≥ 1) · personal bool
  created_by FK User PROTECT NULL · created_at · updated_at (stamp; K16, K25)
  CHECKs per K3. Index (status, ends_at).
marketing.CouponTarget   coupon FK CASCADE · mode include|exclude · category FK NULL CASCADE · product FK NULL CASCADE
  CHECK exactly one of category/product · partial UNIQUE (coupon, mode, category) / (coupon, mode, product)
marketing.CouponRecipient coupon FK CASCADE · user FK NULL CASCADE · email_key char(254) blank
  CHECK user IS NOT NULL OR email_key <> '' · UNIQUE (coupon, email_key) WHERE email_key<>'' · index (coupon, user)
marketing.CouponUse   coupon FK PROTECT · order OneToOne orders.Order PROTECT (K13) · user FK NULL PROTECT · email_key char(254)
  state reserved|released|consumed · discount dec(10,2) ≥ 0 · shipping_waived dec(10,2) ≥ 0
  reserved_at · released_at NULL · consumed_at NULL (CHECK timestamps match the state)
  indexes (coupon, state), (coupon, user) WHERE state IN (reserved, consumed), (coupon, email_key) WHERE state IN (…)
orders 0006_coupon_guards: CREATE OR REPLACE orders_order_frozen() adds coupon_code; reverse restores the 0003 body.
  AddConstraint ord_coupon_needs_code: coupon_discount = 0 OR coupon_code <> ''.
```
- All migrations are **additive**. No backfill: every existing order has `coupon_discount = 0`, so the new CHECK passes. Run `0006` on a copy of the dev DB with orders present.
- `marketing.0001` depends on `orders.0006`, the latest `catalogue` migration and `accounts`.
- No admin registration: the portal is the only UI.

## API contract (endpoints, request/response)
Storefront paths are translated (`i18n_patterns`). Every response sets `Cache-Control: no-store`. CSRF on every POST.

| Method & path | Who | Request | Response |
|---|---|---|---|
| `GET <any storefront page>?coupon=CODE` | anyone | query `coupon` | **302** to the same URL without `coupon`. Session stores the code only if K1 format and K23 limits pass; otherwise dropped silently. Portal, admin, static, media skipped. |
| `POST /cart/coupon/` | cart enabled (404 otherwise) | `code` (≤ 40) | HTMX: drawer partial **200** with coupon state / message + `HX-Trigger cart:count`. No JS: **303** → cart page, or cart page with **422** (bad format) / **429**. |
| `POST /cart/coupon/remove/` | same | — | Drawer **200** / **303**. |
| `POST /checkout/coupon/` | checkout open (403 otherwise) | `code`, `delivery_method`, `cap`, `payment_option`, `email?` | `checkout/_summary.html` **200** (OOB: new `quote_fingerprint`, options, coupon block) · **429**. |
| `POST /checkout/coupon/remove/` | same | same minus `code` | Summary **200**. |
| `POST /checkout/quote/` (changed) | same | + optional `email` (K12) | Unchanged shape. |
| `POST /checkout/` (changed) | same | unchanged; the coupon comes from the session, **never from the form** | As before + **409** `CouponRefused` notice (code dropped if hard). Price fields still ignored (O1). |
| `GET /portal/coupons/` | owner, staff | `q`, `status=active\|scheduled\|paused\|expired\|used_up`, `page` | List / `_rows.html` for HTMX paging. |
| `GET, POST /portal/coupons/new/` | owner (POST re-auth) | `?from=<id>` pre-fills; form fields + `loaded_at` | **303** → list · **422**. |
| `GET, POST /portal/coupons/<id>/` | GET owner + staff (staff read-only); POST owner + re-auth | form + `loaded_at` | **303** · **422** · **409** stale / locked fields (K26) · **404**. |
| `POST /portal/coupons/<id>/pause/` · `/end/` | owner | — | **303** + message · **409** (End now before start). |
| `POST /portal/coupons/<id>/resume/` | owner + re-auth | — | **303**. |
| `POST /portal/coupons/preview/` | owner | form fields + `sample_subtotal` | `_preview.html` **200** (errors inside). |
| `GET /portal/coupons/generate-code/` | owner | — | `_code_field.html` with a fresh random code. |
| `GET /portal/coupons/products/` | owner | `q` | `_product_picks.html` (≤ 20 checkboxes). |

Portal form fields: `code, name, text_it, text_en, status, kind, value, max_discount, starts_at, ends_at` (datetime-local, Europe/Rome), `min_subtotal, applies_to, include_categories[], include_products[], exclude_categories[], exclude_products[], max_uses, max_uses_per_customer, personal, recipients` (textarea, one email per line, ≤ 50; matched to accounts by email at save).

**Service signatures** (C2):
```python
create_coupon(*, actor: User, data: CouponInput) -> Coupon
update_coupon(coupon_id: int, *, actor: User, loaded_at: datetime, data: CouponInput) -> Coupon
pause(coupon_id, *, actor) / resume(coupon_id, *, actor) / end_now(coupon_id, *, actor) -> Coupon
create_personal_coupon(*, actor, recipient_user=None, recipient_email="", kind, value, valid_days, source) -> Coupon
uses.reserve(order: Order, quote: Quote) -> None   # K16
uses.release(order) -> int ; uses.consume(order) -> int   # K17, K18
```

## UI (pages, states)
Phone first (360 px). Inputs ≥ 16 px; code field `autocapitalize="characters" autocomplete="off" spellcheck="false"`. Taps ≥ 44 px. HTMX attributes only: no `hx-on`, no inline script, no `style=`.

- **Cart drawer and cart page (360).** Below the lines, a `<details>` "Hai un codice sconto? / Have a discount code?" opens one row: code input (flex 1, `min-width: 0`) + **Apply** button (44 px).
  - Applied: chip "NATALE10 · 10 % di sconto…" with ✕ remove (44 × 44).
  - Summary: Subtotal · **NATALE10 −€ 6,00** · You save (K29) · free-shipping bar (K9) · Checkout.
  - States: empty (closed) · loading (`hx-indicator`, button disabled) · applied · pending identity (muted "Checked at checkout") · soft error (code kept, message under input) · hard error (code cleared, `role="alert"`) · 429 ("Too many attempts, try again in a few minutes").
- **Checkout (360).** Same block inside Summary, above the totals: a separate small form (`hx-post` `/checkout/coupon/`, `hx-include` delivery, cap, option, email) so it never submits the main form. After a 409 `CouponRefused` the page re-renders with a notice at the top; the sticky "Conferma ordine" button still works.
- **Link banner (all storefront pages).** If `sf.coupon_code` is set, a slim strip under the header: "Codice NATALE10 salvato: lo vedi nel carrello". No DB check (no oracle). Wraps on 360 px.
- **Tracking page and emails.** Rows Subtotal · Coupon CODE −€ X (only when stored) · Shipping · Total. Placed email: one extra line; shop alert shows the code.
- **Portal list (360).**
  - Card per coupon: **code** + status badge, "10 % max € 20" / "€ 5" / "Free shipping", dates in one line, "Uses 12 / 100", "Discount € 84,00".
  - Status filter chips scroll in their own row.
  - Owner only: sticky "+ New" in thumb reach; per-card actions (Pause / Resume, Duplicate, End now) behind a 44 px "⋯" `<details>` menu.
  - From 768: a table with the same columns.
  - States: empty ("No coupons yet" + New for owner) · no results · paged · staff without action buttons.
- **Portal form (360).**
  - One column: Basics (code + Generate, name, texts IT/EN) → Discount (type radios as 44 px cards, value, max) → Validity (start, end, minimum) → Applies to (radios; category checkboxes; product search picker with chips) → Exclusions → Who and how often (total, per customer, personal + recipients).
  - **Preview** in a `<details open>` card at the top on phone, sticky right column from 1024 px; storefront coupon line in IT and EN tabs for the sample subtotal; updates on `input changed delay:400ms from:closest form` (products pattern).
  - Sticky Save bar.
  - States: locked fields (disabled, "Locked after the first use: duplicate instead") · stale 409 (banner + reload, typed values kept) · validation 422 · staff read-only (all disabled, no Save, recipients as a count) · re-auth (allauth page, then the POST replays).

## Risks
| Risk | Mitigation |
|---|---|
| Two buyers racing for the last use / per-customer use | K16 count under the Coupon row lock (step 5). Concurrency tests on PostgreSQL. |
| Deadlocks | Coupon lock only at step 5 (after stock). Edits lock only the coupon. Release / consume never lock the coupon. Counter keeps the same order. |
| Owner edits a coupon between quote and placement | `coupon_stamp` in the fingerprint and re-checked in reserve → 409 re-price. |
| Brute force / enumeration of personal codes | K1 format, K23 limits, generic K22 message, random 8-char personal codes (32⁸). Link capture does no DB lookup. |
| Per-customer bypass with email aliases | `email_key` strips `+tag`. Gmail dots not stripped (accepted). Guest emails are unverified: a personal coupon works for anyone with the code + the recipient's email (accepted: the code is the secret). |
| Shares break `ord_line_share_le_line` | K6 caps at E; largest remainder never exceeds a line; hypothesis test. |
| `total > 0` broken | `apply_discount` cap `subtotal − 0.01` kept; property test. |
| N+1 on the list / drawer | List: one query with `Count(filter=…)` / `Sum(filter=…)`, paginated, `django_assert_num_queries`. Facts loader ≤ 4 queries per quote. |
| Backwards compatibility | `reserve` signature changes (all current providers no-op). New fingerprint fields invalidate open checkout pages once at deploy (one 409). `create_lines` loses `discount` (two callers, both C1). The `DEFAULT_PROVIDERS` names test moves to `get_providers()`. |
| plan-010 not built | K31 seam. CHECK `ord_coupon_needs_code` assumes offers never write `coupon_discount` (offers change `unit_price`); plan-010 must keep that. |
| Cache / CSP | Code stored only via the redirect; responses `no-store`; no inline JS/CSS. |
| Payment bypass | A coupon cannot make total ≤ 0, cannot write ledger rows; checkout stays closed until plan-006 + plan-008 (gate unchanged). |

## Verification (exact commands, UI checks)
```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py check
TEST_DB_NAME=test_nrgift_main uv run pytest apps tests --ignore=tests/e2e -q -p no:randomly
uv run pytest tests/e2e -q
```

| Test | Proves |
|---|---|
| CT01 `rules.evaluate` table tests: each kind, minimum, scope, exclusion, offer line, max cap, precedence | K3–K8, K22 |
| CT02 Hypothesis over random carts and coupons: 0 ≤ discount ≤ min(E, subtotal − 0.01); Σ shares = discount; share ≤ line_total; share = 0 on ineligible lines; total > 0; threshold uses subtotal − discount | K6, K7, K9, O13 |
| CT03 Drawer = checkout = order numbers for the same cart and code | F2, F3 |
| CT04 Guest drawer with personal / per-customer coupon → pending; checkout with a used email → `already_used`; placement → 409 `CouponRefused` | K12, K15 |
| CT05 `place_order` stores `coupon_code`, `coupon_discount`, shares; entered-but-unapplied code stores nothing | K14 |
| CT06 Coupon edited after page load → 409; paused between quote and submit → 409, nothing created | K16 |
| CT07 **Race** (`TransactionTestCase`, 2 threads): `max_uses = 1` → exactly one order with the coupon, the other 409 and no rows; same for per-customer with the same email | K16, O4 |
| CT08 expire / reject / refuse / finish cancel → released, double release no-op, code reusable; deliver → consumed even after End now; consume twice no-op; missing reservation logs and delivers | K17, K18 |
| CT09 Counter: reserved + consumed in one tx; personal without customer refused; free shipping refused | K20 |
| CT10 DB: update `coupon_code` → error; discount without code → error; second CouponUse per order → error; delete a used coupon → PROTECT | K21 |
| CT11 Storefront: hard error clears session; soft keeps; 21st apply in 10 min → 429; `?coupon=` → 302 without param and stored; bad format not stored; portal path ignored; posted price / discount fields have no effect | K23, K24, O1 |
| CT12 Portal: staff GET OK, POST → 403; owner POST without re-auth → re-auth redirect; stale → 409; locked fields after a use → 409; `max_uses` below used → 422; End now before start → 409; audit rows without emails | K25–K27 |
| CT13 Preview renders the storefront partial and writes no rows | K28 |
| CT14 `django_assert_num_queries` on the list and on `cart_view` with a coupon | Risks |
| CT15 `get_providers()` order; marketing system check fails when the slot is unfilled | Approach |
| CT16 Migration forward and back on a DB with orders | Data |

**ui-verifier (360 / 390 / 768 / 1280; no horizontal scroll, taps ≥ 44 px, inputs ≥ 16 px, no console / CSP errors; screenshots to `.x/.tmp/`):**
1. `/it/negozio/?coupon=natale10` → URL ends without `coupon`, banner shows NATALE10. Add a product, open the drawer → "NATALE10 −€ X", "Risparmi" includes it, free-shipping bar uses the discounted subtotal.
2. Drawer: expired code → "Codice scaduto", cleared. Minimum € 40 on a € 32 cart → "ti mancano € 8,00", kept.
3. Checkout (dev preview): apply / remove, totals and fingerprint refresh, deposit B recomputed on the final total.
4. Portal owner `/portal/coupons/` → New → preview updates ~0.4 s → Save (re-auth) → card "0 / 100". Pause, Resume, Duplicate (code empty), End now.
5. Portal staff → list visible, no actions, detail read-only.
6. Lighthouse mobile `/it/cassa/` and `/portal/coupons/`: Performance ≥ 85, Accessibility ≥ 90.

**Review gate:** this plan touches coupons, orders and stock-adjacent locks, so (CLAUDE.md §6) an **independent adversarial architect review** is required before it is final. `security-auditor` + `reviewer` run after the build.

## Open questions for the owner
| # | Question | Recommended default |
|---|---|---|
| Q1 | Ask for the password again when creating / editing a coupon (as for Payments settings)? | **Yes** for create, edit, resume; no for Pause and End now. |
| Q2 | Does a free-shipping coupon also make **Express** free? | **Yes**. "Standard only" can be added later. |
| Q3 | Personal code used by the wrong person: "Not valid" or "This code is for another customer"? | **"Not valid"** (does not reveal the code exists). |
| Q4 | Minimum order: whole cart subtotal (BRD) or only the items the coupon applies to? | **Whole cart subtotal** after offer prices. |
| Q5 | Personal coupon recipients: email only, or also account? | **Both**: an email is matched to an account at save if one exists. |
| Q6 | Should staff create sorry coupons? | **Later (plan-008)**. Service exists now, owner only. |
| Q7 | If the coupon pushes the cart below the free-shipping threshold (e.g. € 52 → € 47 with threshold € 50, so shipping is charged): apply it anyway with a note, or refuse it? | **Apply** and show "With this code shipping is no longer free" (R4). |

## Assumptions to check before building
1. `catalogue.Product.category` is non-null, so `VariantInfo.category_id` is always set for a buyable variant.
2. allauth `reauthentication_required(allow_get=True)` replays a portal POST for the coupon form as in `apps/portal/team/views.py` and shopsettings.
3. Storefront pages have no `cache_page` / full-page cache (Caddy not checked), so the session banner and the `?coupon=` redirect are safe.
4. `templates/storefront/base.html` is the shared base of every storefront page.
5. `orders/emails.py` builds the `order_placed` and `new_order_alert` contexts in one place.
6. Nothing outside `apps/orders` calls `create_lines(..., discount)` or `PricingProvider.reserve(order)` with the old signature.
7. The `orders_order_frozen()` body in migration 0003 (second definition) is the live one; 0004 and 0005 did not touch it.
8. `apps/orders/tests/test_races.py` is a usable pattern for the CT07 race test.

## Review amendments v1.1 (override everything above)
Independent adversarial review, 2026-12-15. Verdict: **approve with amendments**. Confirmed correct in code: the coupon lock really is step 5 (`placement.py:332-338`); no deadlock cycle (edits lock only Coupon; release/consume touch only CouponUse); every release path goes through `release_stock` (reject `lifecycle.py:133`, refuse `:315`, expire `expiry.py:44`, `try_finish_cancel` `transitions.py:310`; `abort_cancel` correctly does not release); `apply_discount` keeps total > 0; counter payment = `q.total` (`counter.py:99`).

| ID | Sev | Amends | Amendment |
|---|---|---|---|
| R1 | Major | K12, K23, API | **No email oracle.** For a guest, per-customer and personal checks stay `pending` on drawer, cart page, `/checkout/coupon/` and `/checkout/quote/`; they are decided only at placement (rate-limited by `co:*` and O5). Drop the optional `email` from QuoteForm and from the coupon requests. CT04 changes accordingly (guest checkout shows pending; placement with a used email → 409). |
| R2 | Major | Approach (middleware) | **Allow-list, not deny-list.** `CouponLinkMiddleware` acts only when the method is GET/HEAD and `request.path` starts with `/<lang>/` for a language in `settings.LANGUAGES`. Location = `escape_leading_slashes(request.path)` + the remaining query (`QueryDict.urlencode()` with every `coupon` key dropped). The 302 sets `Cache-Control: no-store`. Tests: `//evil.test/it/?coupon=X`, other params preserved, `/accounts/`, `/i18n/`, `/healthz`, ADMIN_URL untouched. |
| R3 | Major | K8, F10 | Add `Quote.coupon_shipping_waived: Decimal` (0 unless a free-shipping coupon applied), included in the fingerprint. Fee gating (active method, express cutoff, pickup, threshold) moves into a pure helper `pricing.shipping_fee_for(ctx, goods_total)` used by both CouponProvider and ShippingProvider. `CouponUse.shipping_waived` = that value. The "Free shipping" line shows only when > 0. `Quote.shipping_waived` keeps its current meaning (threshold or coupon). |
| R4 | Major | F4, Q7 | A coupon may drop the cart below the free-shipping threshold so the total rises. Default (Q7): apply and show the note `shipping_no_longer_free`. CT01 case added. |
| R5 | Major | K15 | Raise `CouponRefused` only when the signed fingerprint's `coupon_code` / `discount` (via `signing.loads`) differ from the new quote **and** `q.coupon_error` is set; otherwise `PriceChanged`. |
| R6 | Major | K16, purity | The facts loader reads the **Coupon row first**, then targets, recipients, counts. A blank or K1-invalid code → `None` with **0 queries** (existing num-queries tests stay green). The provider uses `ctx.now` only. Every coupon service writes `updated_at=timezone.now()` explicitly and lists it in `update_fields`; no `QuerySet.update()` on Coupon. |
| R7 | Major | K10, K11, K16 | One helper `marketing.identity.customer_ref(user, order_email)` everywhere. Logged in: user_id + account email_key; the order's email_key is checked too (a use matches if user_id OR either email_key matches). `CouponUse.email_key = email_key(order.email)`. |
| R8 | Minor | K24 | Moot after R1 (identity errors only appear at placement as a 409 notice; the code is then kept if the error is identity-based, dropped if expired / used up). |
| R9 | Major | CT07 | Same-email races are already serialised by the `mail:` advisory lock (`placement.py:154`). Add: CT07b `a+1@x.test` vs `a+2@x.test` (same email_key, different advisory keys and IPs); CT07c placement racing `pause` / `update_coupon` → no hang, order or 409; CT07d reserve racing release. Use `pytest.mark.django_db(transaction=True)` + the `run_threads` helper (`test_races.py:19-43`), not `TransactionTestCase`. |
| R10 | Minor | UI, API | With `HX-Request`, apply / remove return **200** with the limit message inside the coupon block (htmx swaps 200 only, `checkout.py:435`). 429 only for no-JS. |
| R11 | Major | WPs | `_coupon_line.html` becomes `templates/marketing/_coupon_line.html`, owned by **C2**; C3 and C4 both include it, so they can run in parallel. |
| R12 | Minor | WPs | Add to C1 `apps/orders/tests/test_cart.py` (K9 `free_ship_left`, `cart/selectors.py:162`) and `test_pricing.py:245` (`reserve` signature). Add to C4 the portal menu tests (coupons role changes from `OWNER_ONLY`) and the `_forget_replay` GET pattern (`portal/team/views.py:59-61`). Add to C2 `apps/marketing/tests/test_races.py`. |
| R13 | Minor | K20, V25 | Counter: `build_context(coupon_code, customer)` → coupon reserve + consume right after `sell_unreserved`, before `record_costs` / `insert_staff_payment` / hooks (lock steps 5 < 6 < 7). Providers are read via `get_providers()` at call time (`counter.py:30` is module-level today). |
| R14 | Minor | F9 | List definitions: **Uses** = reserved + consumed; **Discount given** = Σ discount of consumed (reserved shown as "pending"); waived shipping shown separately. |
| R15 | Minor | K4, K6 | d = 0 → `not_applicable` (soft). The form requires at least one include when scope ≠ all. |
| R16 | Minor | Risks | Accepted: unpaid A/B orders hold a use for 30 min and C orders for 48 h; the last uses of a limited coupon can be held by never paying. Mitigated by the O5 / V18 limits. |
| R17 | Minor | K14 | Accepted: any coupon edit (even name / text) changes the stamp, so open checkouts with that coupon get one 409. Rare; only the owner edits. |

**Assumptions after review:** 1 true (`catalogue/models.py:88`; `orders/selectors.py:53` already selects `product__category`). 2 true with caveat: Pause / Resume / End now from the "⋯" menu are plain full-page forms, not HTMX, so allauth re-auth and `_forget_replay` work (allauth replay internals not checked). 3 true for Django (no cache middleware); Caddy not checked. 4 true (17 storefront templates extend `storefront/base.html`). 5 **false**: `new_order_alert` builds its own context (`emails.py:122-129`); both it and `_base_context` (`:62`) need the coupon fields. 6 true; `test_pricing.py:245` calls `p.reserve(object())` and must be updated. 7 true (live body `0003_more_guards.py:36-59`). 8 true, with the pattern noted in R9.

## Build notes v1.2 (drift check 2026-12-18; override everything above, v1.1 included)
Independent architect drift + adversarial check against the code after plans 005 B, 006, 007 and 008 (commit 7b3a7e8). Verdict: **build with these notes**. D1 and D3 were re-checked by hand.

| ID | Sev | Amends | Note |
|---|---|---|---|
| D1 | Blocker | K21, Data, C1 | **[money]** Migration `orders/0008_coupon_guards` (depends on `0007_portal_ops`). Base = live body `apps/orders/migrations/0006_customer_accounts.py:42-80` (`NEW_BODY`; 0007 did not touch it). Add `OR NEW.coupon_code IS DISTINCT FROM OLD.coupon_code` to the first IF; keep the email-placeholder, user_id and payment_option rules exactly. Reverse restores the 0006 body literally. `ord_coupon_needs_code` goes in `Order.Meta.constraints` (`models.py`) AND the AddConstraint (else `makemigrations --check` fails). `marketing.0001` depends on `orders.0008`, the latest catalogue and accounts migrations. New `test_migration_0008.py` on the `test_migration_0007.py` pattern (re-migrate all apps in `finally`). `test_db_guards_accounts.py` stays green. |
| D2 | Blocker | K25, Q1, UI form | **Re-auth pattern** = the customers pattern (`apps/portal/customers/views.py:188-213`): `require_role(OWNER)` outermost, `reauthentication_required()` **without** `allow_get`, hidden `issued` from `formage.issue("coupon", f"{id or 'new'}")`, POST refused unless `formage.is_fresh` (`apps/portal/orders/formage.py`). No `_forget_replay`, no "POST replays" state. A refused POST re-renders the form **422 with the posted values and a fresh token**, writes nothing, never redirects. Routes: `/portal/coupons/<id>/` read-only (owner + staff); `/portal/coupons/<id>/edit/` and `/new/` (+ `?from=`) owner-only, gated GET + POST; Resume = gated GET confirm page + POST. Pause and End now stay plain owner POSTs. |
| D3 | Blocker | UI checkout, C3, API | **[money]** `#co-summary` is inside `<form id="co-form">` (`templates/storefront/checkout/checkout.html:16-131`). No nested form: an empty `<form id="co-coupon" method="post">` **outside** `#co-form`; input and buttons use `form="co-coupon"`; `hx-include` the checked `delivery_method`, `#id_cap`, the checked `payment_option` and the checked `saved_address`. No JS: 303 back to checkout. e2e asserts Enter in the code field never POSTs `/checkout/`. |
| D4 | Major | API, C3 | `/checkout/coupon/` and `/remove/` also post `saved_address` and price with `_saved_cap()` like `checkout_quote` (`apps/storefront/views/checkout.py:121-134`). `forms_checkout.py` needs no change (R1). |
| D5 | Major | K15, C3 | `_place` (`checkout.py:450-482`) has no generic `OrderError` branch: catch `CouponRefused` before `PriceChanged` (else 500). Clear the session code after success, also on the replay path (`:483-486`). |
| D6 | Blocker | K10, Data, C2 | **[privacy]** No plaintext `CouponUse.email_key`. Store `CouponUse.email_hash = salted_hmac("marketing.coupon.email", email_key, secret=settings.IP_HASH_SALT).hexdigest()`, never rewritten; per-customer count by user_id OR hash; index (coupon, email_hash) on live states. Test: use → erase account → re-register same email → apply → `already_used`. `CouponRecipient.email_key` stays plaintext and is deleted on erasure (D7). (Owner Q-B below.) |
| D7 | Major | new, C2 | **[privacy]** `apps/marketing/privacy.py` `MarketingSection`, key `marketing`, **rank 25** (10/15/20/30/40/50/90 taken; duplicates refused), registered in `MarketingConfig.ready()`. No lock, no blockers (a reserved use implies an open order, already blocked). Export: uses for `s.captured["order_ids"]` (code, order number, state, discount, dates) + personal coupons naming the subject. Erase: delete `CouponRecipient` rows with the user_id or an email_key in the subject's keys; leave `CouponUse`. Users are anonymised, never deleted, so PROTECT / CASCADE are safe. `apps/payments/tests/test_privacy_erase.py:172-186` key list gets `"marketing"` after `"payments"`. |
| D8 | Major | Q6, K30 | **Sorry coupon.** Link in `templates/portal/orders/_owner.html` (shown when `order.email or order.user_id`). View `apps/portal/marketing/views_sorry.py`, `/portal/coupons/sorry/<order_number>/`, gated per D2; fields kind, value, valid days (default 60). Service `marketing.services.personal.send_sorry_coupon(order_id, *, actor, kind, value, valid_days)`: owner re-check; recipient = the order's active, non-erased user, else the order email; refuse `@erased.invalid`; calls K30 with a PII-free name; `notify("coupon_personal", language=order.language, dedupe_key=f"coupon-{id}-sent")` in the same transaction (new template folder, both channels); `log_activity` `marketing.coupon.sorry_sent` with `object_type="orders.order"` so it shows in the order activity. |
| D9 | Major | K20, F8, R13 | Counter: `place_counter_sale` (`counter.py:102`) + `create_counter_sale` wrapper; `sale_key` lookup before the quote; `expected_total` compared; `COUNTER_PROVIDERS` built at import (make it call-time). `counter_quote(items, *, coupon_code="", customer=None)` (also the portal live preview `portal/sales/views_counter.py:199`): preview and sale pass the same code. Reserve + consume between `sell_unreserved` and `record_costs`; payment = `q.total`. `CouponRefused` → existing `except OrderError` 409. Counter screen field: owner Q-A below. |
| D10 | Major | F10 | Option A never gets `order_placed` (A's first mail is `order_confirmed`, B's is `order_placed` on deposit). Coupon fields go in `_base_context` (`emails.py:77-85`) and `new_order_alert` (`:144-162`); coupon line also in `templates/notify/order_confirmed/*`. |
| D11 | Major | C2 | `.importlinter`: new layer line `apps.marketing` between `apps.fulfilment` and `apps.orders`; add `apps.marketing` to the Sendcloud contract sources and the paypal-ledger sources (`tests/test_architecture.py:109-118` requires it); add a layer test. INSTALLED_APPS after `apps.fulfilment`. |
| D12 | Major | R7, C1 | `orders` cannot import `marketing.identity`. `CustomerRef(user_id: int | None, emails: tuple[str, ...])` carries the account email and the order email (staff may type any email). Marketing derives keys / hashes from it. |
| D13 | Minor | v1.1 refs | Current locations: provider reserve loop `placement.py:398-399`, `create_lines` :392, `mail:` key `_limit_keys` :201-209 locked at :308; `release_stock` `_common.py:116-123`; reject `lifecycle.py:152`, refuse :363, expire `expiry.py:44`, `try_finish_cancel` `transitions.py:307-317` (also via PayPal `on_ledger_changed`); consume `_deliver_locked` `lifecycle.py:252-266` (loop 262-263), used by `deliver` and `collect_and_deliver` (the only paths to Delivered besides the counter; carrier-delivered never marks Delivered); `cart_view` `cart/selectors.py:115-163` (`free_ship_left` :162); `build_context` `selectors.py:80-102`; `variant_infos` :60-77; `tracking_view` :362-392; `quote` `pricing.py:205-243`; Protocol `pricing_providers.py:32-38`; `DEFAULT_PROVIDERS` :179-185; `run_threads` `test_races.py:23-43`. |
| D14 | Minor | C1 | `build_context` / `cart_view` also take `level` (and `now`): new kwargs go after them with defaults. Callers: `storefront/views/cart.py:77`, `checkout.py:224,227,442`, `counter_quote`, `placement.py:328`, `apps/orders/tests/svc.py:88-98` (`fingerprint_for` uses the same code and customer). |
| D15 | Minor | F10, UI | A free-shipping coupon stores the code with `coupon_discount = 0`: show "CODE · Free shipping" when the code is set and the discount is 0. Portal `orders/_lines.html`, portal `receipt.html`, storefront `orders/receipt.html` show the code; `receipt_view` (`customer_selectors.py`) gains `coupon_code`. |
| D16 | Minor | UI | Every amount via `format_eur` (`€8.00`, `-€6.00`, IT and EN; `.x/.memory/feedback-amounts.md`), not "€ 8,00". |
| D17 | Minor | middleware | `CouponLinkMiddleware` after `CustomerAuthGuardMiddleware`. IP key `apps.audit.context.ip_key(get_client_ip(request))`; session key `orders.cart.session.session_hash(create=True)`. Assumption 3 checked: Caddy caches no pages and strips query strings from logs. |
| D18 | Minor | Risks | The payment-bypass argument rests on code, not on a closed gate: only `try_auto_confirm` confirms (`paypal_net >= total`); PayPal amounts are `order.total` / `deposit_amount` / balance; credits and refunds are capped by `order.total`; profit uses `coupon_share`; nothing re-prices a placed order (reorder only fills the cart). |
| D19 | Minor | R16 | Review-flagged New orders never expire: their use stays reserved until the owner acts. Accepted. |
| D20 | Minor | K27 | `apps/portal/activity/labels.py`: area `marketing`, action labels, `_ref` for `marketing.coupon` linking to the coupon. |
| D21 | Minor | K4 | Register a catalogue delete blocker (`catalogue/hooks.py`): block deleting variants of products targeted by a coupon that has not ended (CASCADE would silently shrink its scope). |
| D22 | Minor | portal list | Owner pager rule: numbered pager + rows-per-page from 768 px, scroll-load on phones (`.x/.memory/feedback-pagination.md`). Pages wrapped in `protect()`; `<meta name="referrer" content="same-origin">` on form pages. |
| D23 | Minor | menu | `menu.py:125` coupons → `ALL`, `path="/portal/coupons/"`; `menu.py:208` new-coupon owner-only, `path="/portal/coupons/new/"`. Routes before the portal catch-all. |
| D24 | Minor | tests | Must change: `test_counter_access.py:91` (NotImplementedError), `test_pricing.py:241-246`, `test_privacy_erase.py:172-186`, `storefront/tests/test_i18n_urls.py` (4 new routes), `portal/tests/test_counter_sale.py` (if Q-A = yes). |
| D25 | Minor | R8, K24 | **R8 superseded** (build review 2026-12-18): a hard error at placement (incl. identity-based `already_used`) clears the session code. Keeping it would re-price the guest's 409 page with the coupon as pending, and the same email would hit the same 409 again. |
| D26 | Minor | K8, F1 | A free-shipping coupon has no scope: `clean()` stores `applies_to = all` and no targets (K8 talks only about delivery). |

**Corrected WP files (non-overlapping; replace the WP table's "Owner files"):**
- **C1:** `apps/orders/{pricing,pricing_providers,fingerprint,selectors,errors,emails,customer_selectors,models}.py`, `apps/orders/cart/selectors.py`, `apps/orders/services/{placement,_lines,_common,lifecycle,counter}.py`, new `apps/orders/migrations/0008_coupon_guards.py`; tests `apps/orders/tests/{test_pricing,test_fingerprint,test_place_order,test_counter_access,test_counter_total_and_customer,test_db_guards,test_selectors,test_cart,test_emails,svc,pricing_helpers,conftest}.py` + new `test_migration_0008.py`.
- **C2:** new `apps/marketing/{__init__,apps,models,identity,rules,facts,provider,messages,session,middleware,checks,selectors,privacy,catalogue_hooks}.py`, `apps/marketing/services/{__init__,_common,coupons,uses,personal}.py`, `apps/marketing/migrations/0001_initial.py`, `apps/marketing/tests/*`; new `templates/marketing/_coupon_line.html`, `templates/notify/coupon_personal/*`; existing `config/settings/base.py`, `.importlinter`, `pyproject.toml`, `tests/test_architecture.py`, `apps/payments/tests/test_privacy_erase.py`.
- **C3:** new `apps/storefront/views/coupon.py`, `apps/storefront/forms_coupon.py`, `templates/storefront/cart/_coupon.html`, `templates/storefront/checkout/_coupon.html`, `templates/storefront/partials/coupon_banner.html`; existing `apps/storefront/views/{cart,checkout}.py`, `apps/storefront/urls.py`, `apps/storefront/context_processors.py`, `templates/storefront/cart/{_summary,drawer,page}.html`, `templates/storefront/checkout/{_summary,checkout}.html`, `templates/storefront/orders/{tracking,receipt}.html`, `templates/storefront/base.html`, `templates/notify/{order_placed,order_confirmed,order_new_alert}/*`, `static/storefront/css/{cart,checkout}.css`; tests new `test_coupon_views.py`, `test_coupon_link.py`, `tests/e2e/test_coupon_storefront_ui.py`, existing `test_checkout_views.py`, `test_cart_views.py`, `test_tracking_views.py`, `test_receipt.py`, `test_i18n_urls.py`.
- **C4:** new `apps/portal/marketing/{__init__,urls,views,views_preview,views_sorry,forms,texts}.py`, `templates/portal/coupons/{list,_rows,detail,form,_preview,_code_field,_product_picks,resume,sorry}.html`, `static/portal/marketing.css`; existing `apps/portal/urls.py`, `apps/portal/menu.py`, `apps/portal/activity/labels.py`, `templates/portal/orders/{_owner,_lines,receipt}.html`; if Q-A = yes `apps/portal/sales/{views_counter,forms}.py`, `templates/portal/counter/{sale,_quote}.html`, `apps/portal/tests/test_counter_sale.py`; tests new `test_coupon_pages.py`, `test_coupon_sorry.py`, `tests/e2e/test_coupon_portal_ui.py`, existing `test_portal.py`, `test_activity_pages.py`, `test_order_detail.py`.
- **C5:** `locale/{it,en}/LC_MESSAGES/django.po` (+ `.mo`, incl. 4 path translations), `tests/e2e/test_mobile_layout.py`, `docs/ROADMAP.md`; `templates/storefront/privacy.html` only if the Q-B sentence is approved.

**Owner answers (2026-12-18):** **Q-A = yes**: the counter screen gets an optional code field (owner + staff; per-customer / personal coupons only with a linked customer), so the conditional C4 counter files are in scope. **Q-B = yes**: keep only an HMAC hash of the email on coupon uses after erasure so "one per customer" survives erase-and-re-register; add one privacy-notice sentence (C5 `templates/storefront/privacy.html`); personal-coupon recipient emails are deleted on erasure.

## Change log
- **2026-12-18 (build)** — C1 orders seams (registry, `CustomerRef`, coupon fields on Quote, `orders/0008_coupon_guards`), C2 `apps.marketing` (models + `0001_initial`, rules, facts, provider, uses, personal / sorry coupon, privacy rank 25, link middleware, catalogue blocker), C3 storefront (cart drawer / page, checkout with the empty `#co-coupon` form outside `#co-form`, link banner, tracking, receipt, emails), C4 portal (Coupons list / detail / new / edit / resume, pause, end now, preview, sorry coupon on the order page, counter code field, activity labels), C5 (IT msgids, privacy-notice sentence, mobile matrix).
  - Reviews: reviewer (no blocker; 1 major: counter 500 on a stale coupon) and security-auditor (no critical / high / medium; 2 low + 1 hardening). Fix round 1 fixed all 15: counter 409 instead of 500; free-shipping coupons store no scope (D26); at the counter "no customer" is final (personal → invalid, no pending note); race tests now hit the Coupon lock (they fail without `select_for_update`); `novalidate` on `#co-coupon`; a bad-format code clears the old one; catalogue blocker only when no variant would remain; preview sample ids 0; locked fields re-rendered from the stored coupon; encoded Location; `?from=` ASCII digits; no sorry link on erased orders; personal codes masked for staff; link capture only on top-level navigations (`Sec-Fetch-*`); one sorry coupon per order per 10 minutes. R8 superseded (D25).
  - Verified: unit + e2e + Lighthouse (results in `.x/RESUME.md`).
- **2026-12-18 (owner approval)** — the owner asked to build plan-011 and accepted every recommended default: Q1 re-auth on create / edit / resume; Q2 free shipping includes Express; Q3 generic "Not valid"; Q4 minimum on the whole cart subtotal; Q5 recipients by email and account; Q6 the "Send sorry coupon" button is built with this plan, owner-only (2026-12-17 note); Q7 apply with the "shipping no longer free" note. A drift check against the code after plans 006–008 runs before C1.
- **2026-12-17 (plan-008 Build A, note for the builder of this plan)** — plan-008 took **`orders/0007_portal_ops`** (cancel request closed columns, `MoneyFormKey`, partial indexes).
  - The trigger migration of this plan becomes **`orders/0008_coupon_guards`** (not `0007`) and depends on `0007_portal_ops`. The 2026-12-16 note below still applies otherwise: start from the `orders_order_frozen()` body of 0006 (plan-008 did not change that function), and check that the two new `Order` columns stay writable.
  - The "Send sorry coupon" button is built **with this plan**, not with plan-008 (plan-008 §1 out of scope). It is **owner-only** (Q6), a small portal action calling the K30 service.
- **2026-12-16 (plan-007 build, note for the builder of this plan)** — plan-007 took `orders/0006_customer_accounts` and replaced `orders_order_frozen()`.
  - The trigger migration of this plan becomes **`orders/0007_coupon_guards`** (not `0006`). It must start from the function body in `apps/orders/migrations/0006_customer_accounts.py` (`NEW_BODY`), not from the 0003 body. Two rules there must be kept: (1) `email` may change only to the placeholder `erased-<id>@erased.invalid` on a finished order with an unchanged status (never to NULL or blank, never on a store order); (2) `user_id` may go NULL → X but never X → Y. Its reverse restores the 0006 body.
  - Emails ending in `@erased.invalid` are reserved. Checkout rejects them, and `notify()` and `orders.emails._email_of` skip them.
  - A one-per-email coupon (K10 `email_key`) must not become reusable through erase-and-re-register: an erased account's orders carry the placeholder email (`erased-<order_id>@erased.invalid`), so `CouponUse.email_norm` / `email_key` of those uses no longer matches the person. Decide in this plan how a per-customer limit is kept (for example, keep the `email_key` on `CouponUse` as written at placement and never rewrite it on erasure, and note it in the privacy text), and add a test.
  - The birthday coupon and the date of birth are a **follow-up after plan-011** (plan-007 Q3): plan-007 collects no date of birth. The line "automatic coupons (birthday plan-007 …)" above is superseded.
