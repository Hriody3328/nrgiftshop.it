# plan-005 Build B — implementation breakdown (storefront side)
Status: building · Created: 2026-12-15 · Spec: [plan.md](plan.md) (v2.2; V6 Build split, V10–V30, hand-off notes from plan-003). This file only says *how* Build B is cut into packages; plan.md stays the source of the rules.

## 1. Approach and decisions
- **Where code lives.** Domain in `apps/orders` (V2): `cart/` package, checkout-key issuer, checkout service, emails, go-live gate. HTTP layer in `apps/storefront` (views, forms, templates, JS, CSS), because plan-003 owns the translated `storefront:` namespace, the `sf` shell and the CSS. This replaces the WP7/WP8 paths `orders/views/*`. Storefront imports only `orders.cart.*`, `orders.services.{checkout,resend}`, `orders.selectors`, `orders.tokens`, `orders.gate`, `orders.errors`; never `ledger_paypal` (linter contract).
- **Gates** (`apps/orders/gate.py`):
  - `cart_enabled()` = `settings.STOREFRONT_CART_ENABLED`: Add buttons, drawer, header icon, `/cart/*` endpoints (404 when off; the plan-003 contact link stays).
  - `checkout_open()` = `ORDERS_CHECKOUT_OPEN or (DEBUG and ORDERS_CHECKOUT_DEV_PREVIEW)`: checkout form, `/checkout/quote/`, placing POST. Closed: drawer shows "Ordini in arrivo" instead of Checkout; GET `/checkout/` renders the "Ordini in arrivo" page (200); POSTs 403 with the same page.
  - `orders.E002` unchanged. dev.py sets `STOREFRONT_CART_ENABLED = True` and `ORDERS_CHECKOUT_DEV_PREVIEW = True`; prod.py raises `ImproperlyConfigured` if the preview flag is True. New warning `orders.W003`: checkout open but cart off.
  - Tests use `override_settings(STOREFRONT_CART_ENABLED=True, ORDERS_CHECKOUT_OPEN=True)`.
- **Cart identity.** Session data holds `cart_id` (`secrets.token_urlsafe(32)`, survives `cycle_key`). `session_hash = sha256(cart_id)` = `Cart.session_hash` = `placed_session_hash`. Logged-in cart = `Cart.user`. A `user_logged_in` receiver (`orders/cart/signals.py`, connected in `OrdersConfig.ready()`) merges guest → user cart: qty summed, capped at `min(available, max_line_qty)`, the account's gift note wins, guest cart deleted.
- **checkout_key.** Stateless, bound: `issue(binding) = nonce22 + "." + hmac_sha256(SECRET_KEY, f"orders.ck:{binding}:{nonce}")[:40]` (63 chars ≤ 64). `binding = f"u:{user.pk}"` or `f"c:{session_hash}"`. `is_valid(key, binding)` with `compare_digest`. One-time use is already enforced by `Order.checkout_key` UNIQUE + `_replay` + the `ck:` advisory lock. Another binding → 409 "reload".
- **LEGAL_VERSION** = `"legal-2026-12-v0"` in base.py, used for `terms_version` and `privacy_version` until plan-009.
- **Emails.** New hook `hooks.register_on_event(fn(order, event))` fired at the end of `services/_common.add_event` (one choke point). `orders/emails.py` registers `on_event`. Everything is queued through `notify` inside the transaction (rollback sends nothing, T31).

| When | Customer mail | Shop alert `order_new_alert` (all active owner + staff) |
|---|---|---|
| C placed (`submit_checkout`, has `raw_token`) | `order_placed` with tracking link + token, **no gift note** (O16) | yes |
| A `auto_confirmed` (first verified payment, plan-006) | `order_confirmed`, link after `rotate_token` | yes |
| B `deposit_received` | `order_placed` (deposit wording), link after `rotate_token` | no (Build A already alerts) |
| A/B placed, unpaid | nothing (V30); the done page gives a session grant | no |
| staff `confirmed`, `shipped`, `ready_for_pickup` (PIN, dedupe `-<pin_version>`), `delivered`, `cancelled`, `expired`, `rejected`, `delivery_refused` | `order_<event>`, no token; points to the resend-link page | no |
| resend-link | `order_link` with the new token | no |

  - "Told" rule: lifecycle mails only if option C, or `confirmed_at` set, or a `deposit_received` event exists (an unpaid A/B order stays silent).
  - Guest cap: ≤ 3 `order_placed` per normalised email per 24 h (`notify.selectors.recent_count`); past it the mail is skipped, the order stands.
  - Dedupe `order-<id>-<event>-<event_id|pin_version>`. "Payment received" mail is plan-006/008.
  - Contexts never hold cost, profit, `unit_cost`, `cost_to_shop` (V24).
  - Tick `redact_sent_order_links`: blank `url` and `pin` in sent `order_*` outbox contexts after 7 days (V22) via `notify.services.redact_sent(prefix, keys, older_than)`.

## 2. URL map (namespace `storefront:`, msgid = English path)
| Name | Path EN → IT | Methods | View | Rate scopes (outside atomic) | Codes |
|---|---|---|---|---|---|
| `cart` | `cart/` → `carrello/` | GET | `views/cart.py: cart` | — | 200 (drawer partial for HTMX, page otherwise); 404 cart off |
| `cart_add` | `cart/items/` → `carrello/articoli/` | POST (form or JSON) | `cart_add` | `cart:ip` 120/10 min, `cart:ses` 60/10 min | 200 partial + `HX-Trigger {"cart:count": n}`; 303 no-JS; 409 sold out/capped ("Disponibili solo N"); 422 bad qty; 400 JSON with unknown or price key; 429 |
| `cart_update` | `cart/items/<int:variant_id>/` → `carrello/articoli/<int:variant_id>/` | POST | `cart_update` | same | 200 / 303 / 404 not in current cart (T29b) / 409 / 422 |
| `cart_remove` | `…/<int:variant_id>/remove/` → `…/rimuovi/` | POST | `cart_remove` | same | 200 / 303 / 404 |
| `checkout` | `checkout/` → `cassa/` | GET, POST | `views/checkout.py: checkout` | POST: `co:ip` 10/10 min, `co:ses` 5/10 min, `co:usr` 5/10 min | GET 200 / closed / empty. POST 303 → `checkout_done`; 422 ValidationFailed; 400 OptionNotAllowed; 409 PriceChanged (new fingerprint + notice), QuoteRefused / ShortStock (bad lines dropped + notice), CheckoutKeyUsed (new key); 429 LimitReached or rate (`Retry-After`); 403 closed |
| `checkout_quote` | `checkout/quote/` → `cassa/preventivo/` | POST (HTMX) | `checkout_quote` | `coq:ip` 60/10 min | 200 summary partial (option cards + reasons, totals, OOB hidden `quote_fingerprint`); 429 |
| `checkout_done` | `checkout/done/<str:number>/` → `cassa/fatto/<str:number>/` | GET | `checkout_done` | — | 200 A/B "Pagamento non ancora disponibile" (NO pay button) or C "Ordine ricevuto"; 404 without `can_view` |
| `order` | `order/<str:number>/` → `ordine/<str:number>/` | GET | `views/tracking.py: order` | with `?t=`: `trk:ip` 60/10 min | valid `?t=` → grant + 302 to bare URL; bare URL 200 if `can_view`; else 404 |
| `order_link` | `order/resend-link/` → `ordine/nuovo-link/` | GET, POST | `order_link` | `link:ip` 3/h, `link:order` 3/h | 200 form; POST 303 `?sent=1`, same generic reply always; 429 |

- Order number must match `^NR-\d{4}-\d{6,}$`, else 404.
- Order / checkout / tracking responses: `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex`.
- Deviations from plan.md (accepted): cart uses POST sub-routes instead of PATCH/DELETE (no-JS + form CSRF); V23 ownership unchanged (`CartItem(cart=current_cart, variant_id=…)` else 404). Resend-link is one page taking number + email.

## 3. Work packages (B1 first; then B2, B3, B4 in parallel)
### B1 Cart domain, keys, gate, URL skeleton
Files: `apps/orders/models_cart.py` (imported at the end of `models.py`) + `migrations/0005_cart.py` · `apps/orders/cart/{__init__,session,selectors,services,checkout_keys,signals}.py` · `apps/orders/gate.py` · `apps/orders/services/checkout.py` · `apps/orders/checks.py` (W003 only) · `apps/orders/apps.py` (receiver, tick `orders_prune_carts`) · `config/settings/{base,dev,prod}.py` · `apps/storefront/urls.py` (all routes) + stub `apps/storefront/views/{cart,checkout,tracking}.py` raising `Http404`.
- `session.cart_id(session, create=False) -> str | None`, `session_hash(session) -> str | None`
- `selectors.current_cart(request, create=False) -> Cart | None`, `cart_count(request) -> int`, `cart_view(cart, *, delivery="standard", cap="", option="A", level) -> CartView(lines[name, label, image, slug, qty, max_qty, gift_note, gift_wrap, list/unit/line price, error], quote, free_ship_left, notices)`
- `services.add_item(cart, variant_id, qty, gift_note, gift_wrap) -> Added(qty, capped_to | None)`, `set_item(...)`, `remove_item(cart, variant_id)`, `drop_unbuyable(cart) -> list[notice]`, `merge_on_login(sender, request, user, **kw)`, `clear(cart)`, `prune_stale(days=30) -> str`
- `checkout_keys.binding(request) -> str`, `issue(binding) -> str`, `is_valid(key, binding) -> bool`
- `services/checkout.submit_checkout(inp: PlaceOrderInput, *, cart: Cart) -> Placed`: one atomic: `place_order`, `clear(cart)`, then if new and option C: `emails.order_placed(order, raw)` + `emails.new_order_alert(order)` (lazy import; B2 functions agreed here).
- Data: `Cart` CHECK exactly one of `session_hash` / `user`, both UNIQUE, `updated_at` indexed, ≤ 20 lines. `CartItem` UNIQUE (cart, variant), qty CHECK 1–99, gift note ≤ 200, variant CASCADE. Additive, no backfill.
- Tests `apps/orders/tests/test_cart.py`, `test_checkout_keys.py`, `test_checkout_service.py`: T29 merge cap (stock and `max_line_qty`), T29b other cart's variant → DoesNotExist, cap notice, `drop_unbuyable`, key bound to another binding, replay, cart cleared only on commit.

### B2 Emails and alerts
Files: `apps/orders/emails.py` · `apps/orders/services/resend.py` · `apps/orders/hooks.py` (`register_on_event` / `fire_on_event`, in `_REGISTRIES`) · `apps/orders/services/_common.py` (`add_event` fires the hook) · `apps/orders/services/maintenance.py` (`redact_sent_order_links`) · `apps/notify/selectors.py` (`recent_count`) · `apps/notify/services.py` (`redact_sent`) · `templates/notify/order_{placed,confirmed,shipped,ready,delivered,cancelled,expired,rejected,refused,link,new_alert}/{email.html,email.txt,email_subject.txt,telegram.txt}` · their .po entries.
- `order_placed(order, raw_token)`, `new_order_alert(order)`, `on_event(order, event)`, `order_link(order, raw_token)`, `resend.request_link(number, email) -> None` (atomic around `access.resend_link` + `order_link`).
- Tests `apps/orders/tests/test_emails.py`: T26 gift note `<a>` escaped and absent from `order_placed`; T31 queued in the order language, rollback leaves no row, dedupe; guest cap 3/day; Ready mail PIN only for pickup; "told" rule (unpaid A expires → nothing); alert context has no cost (sentinel, V24); redaction.

### B3 Cart UI (drawer, header, buttons)
Files: `apps/storefront/views/cart.py` · `apps/storefront/forms_cart.py` (`CartItemForm`; strict JSON keys `{variant_id, qty, gift_note, gift_wrap}`) · `apps/storefront/context_processors.py` (`cart_count` cached, no query without `cart_id`; `checkout_open`) · `templates/storefront/cart/{drawer.html,_lines.html,_summary.html,page.html}` · `templates/storefront/partials/header.html` (real link, `aria-controls="drawer"`, `.n` badge `data-cart-count`) · `templates/storefront/partials/add_to_cart.html` (`hx-post`, `action` for no-JS) · `templates/storefront/base.html` (drawer shell include + `cart.js`) · `templates/catalogue/partials/product_card.html` (`.pc-add` only when the storefront passes `show_add`, single-variant in-stock products; **portal output byte-identical**) · `apps/storefront/selectors/cards.py` (`single_variant_id`) · `static/storefront/js/cart.js` · `static/storefront/css/cart.css` · .po entries.
- Tests `apps/storefront/tests/test_cart_views.py`: T01 cart half (`price=0.01` / `unit_price` in form ignored; JSON with `price`/`total` → 400), T29b over HTTP → 404, 409 sold out, cap notice, gate on/off, header count, portal card golden unchanged, CSP (no `style=`, no inline script).

### B4 Checkout, done page, tracking, resend-link
Files: `apps/storefront/views/{checkout,tracking}.py` · `apps/storefront/forms_checkout.py` (`CheckoutForm`: email, name, phone, delivery_method, recipient, street, cap, city, province, address_phone, notes, payment_option, accept_terms (required), checkout_key, quote_fingerprint; `QuoteForm`; `ResendLinkForm`) · `templates/storefront/checkout/{checkout.html,_summary.html,_options.html,closed.html,empty.html,done_waiting.html,done_received.html}` · `templates/storefront/orders/{tracking.html,_timeline.html,_pay_slot.html,link.html}` · `static/storefront/js/checkout.js` (hide address for pickup with `hidden`, disable submit, focus first `aria-invalid`) · `static/storefront/css/checkout.css` · .po entries · `tests/e2e/test_checkout_ui.py` · `.x/.test/plan-005-manual.md`.
- After success: `tokens.set_grant(session, order.pk, order.access_token_hash)` (also on replay).
- Tests `apps/storefront/tests/test_checkout_views.py`, `test_tracking_views.py`, `test_order_flows.py` (`_NotAtomic` pattern): T01 checkout half; T09 (4th open order per session / account / IP → 429, email-only collision not blocked, rate limits 10/5); T10 (forged B/C, C > €150, B/C to non-COD CAP → 400, nothing created); T22 / T22b / T22c; T28 / T28b; T33 happy path C; T34 pickup PIN; cost sentinel absent from done and tracking pages.

## 4. Phone layouts (360 px)
- **Drawer:** `.drawer` (style.css) becomes a bottom sheet < 640 px in cart.css; `.mmenu` pattern (`aria-modal`, `inert`, `body.noscroll`). Header: title, count, 44 px close. Lines: thumb, name + label, old/new price, `.qty` stepper 44 px (`max` = cap), "Disponibili solo N", gift note in `<details>`, Remove. Savings, `<progress>` free-shipping bar. Sticky footer: total + full-width Checkout (or "Ordini in arrivo"). Empty: "Vai al negozio".
- **Checkout:** one column, `.f` / `.f.err` / `.fmsg` / `aria-invalid`, `.cbanner.err` for 409/429. Contact → Delivery (`.opt` radios) → Address (hidden for pickup; `inputmode`, 16 px) → Gift (per line, posts to `cart_update`, re-quote) → Payment option cards (unavailable = disabled + reason) → Summary → Consent → sticky "Conferma ordine" (52 px). States: normal, re-price, sold-out removed, validation, submitting, closed, empty.
- **Done:** number, status card; A/B "Pagamento non ancora disponibile" + reservation expiry + contact link, **no pay button**; C "Ordine ricevuto, ti contatteremo" + tracking link.
- **Tracking:** status chip, vertical timeline, lines, "Pagato € X · Da pagare € Y", PIN card for pickup, empty pay slot, resend-link link.
- **Resend-link:** number + email, one button, generic success banner.

## 5. Risks and defaults
- Rotation on the A/B first-payment mail ends the payer's grant → plan-006 calls `set_grant` again after capture.
- Token URL and PIN sit in the outbox context until the 7-day redaction; Caddy / Sentry `t` filters (V22 ops) are checked at deploy.
- `on_event` runs inside locks: only queue, no HTTP, no extra locks beyond `rotate_token` on the same order.
- No-JS fingerprint: changing delivery/option gives 409 + one more click (accepted).
- Defaults adopted (owner may change): cart works while checkout is closed; consent links privacy + a placeholder terms section (go-live blocker: real terms page); JSON cart API only on `POST /cart/items/`; "payment received" mail deferred to plan-006/008.

## 6. Verification
```
uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run lint-imports && uv run python manage.py makemigrations --check --dry-run && TEST_DB_NAME=test_nrgift_main uv run pytest apps -q
E2E_BASE_URL=http://localhost:8001 uv run pytest tests/e2e -m mobile -q -p no:randomly
```
ui-verifier at 360 / 390 / 768 / 1280 (no horizontal scroll, taps ≥ 44 px, no console / CSP errors): add to bag → drawer + badge; "+" stops at stock; guest sees only A, B/C with reasons; pickup hides address; non-Florence CAP hides B/C; double tap → one order; A order → "Pagamento non ancora disponibile", no pay button; C order → "Ordine ricevuto"; token link in a private window → token stripped; resend → old link 404. Lighthouse mobile `/it/cassa/`, `/it/ordine/<n>/`: Perf ≥ 85, A11y ≥ 90.
