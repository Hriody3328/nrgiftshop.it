# Plan-027 scout S3: catalogue and stock

Read-only scan. "Roles today" = who passes today. Customers/anonymous never pass `require_role` (403 / login redirect).
**No reauth** (`reauthentication_required`) anywhere in `apps/catalogue`, `apps/stock`, `apps/portal/catalogue`, `apps/portal/stock`, including supplier pay / refund / void and price changes. Parity = add none.

## 0. Most important findings

1. **A new custom role would get nothing, or slip through.** `require_actor` = `is_portal_user` = role in (owner, staff) (`apps/accounts/actors.py`): every "staff allowed" catalogue/stock service checks only that. It must take a capability, otherwise there is no defence in depth between staff-level powers (receive stock vs edit products). Same for `tables.ALL` / `columns_for(role)` (empty product table), `menu.visible_to(role)`, `PORTAL_ROLES` / `OWNER` tuples, `tasks.py` digest recipients.
2. **D3 is a row rule, not a boolean** (`apps/stock/rules.py:19-39`): owner any time, any row; else own purchase (`created_by_id == user.pk`) and `now < created_at + STOCK_PURCHASE_EDIT_HOURS` (24). It gates both money visibility and write actions (edit, void, confirm, pay, void payment).
3. **The D3 window gives staff money writes**: record a supplier payment on their own purchase and void ANY single (non-allocation) payment on it, including one the owner recorded (`check_may_change` looks only at purchase authorship). Keep for parity; make it visible in the role editor.
4. **`fresh_actor` re-reads the user under lock** (`apps/stock/services/_common.py:42`): capability lookup must be re-read too (no stale per-request / instance cache). Catalogue services have no such re-read.
5. **Exact query budgets will break if capability loading adds queries**: 26 portal call sites in 10 files include absolute caps (damaged 12/16, adjustments 16/10, stock card 16/14, stock list <= 14, rates 20, purchases 18). Service-level `django_assert_num_queries` (returns 31/5, supplier payments 24/4, refunds 11) will change if each `require_cap` queries.

## 1. Proposed capability keys (this partition)

| key | covers | owner | staff today |
|---|---|---|---|
| products.view | list, export, prefs, portal column set | y | y |
| products.edit | create/edit content, images, options, variants, on/off, bulk on/off, duplicate, preview | y | y |
| products.price | price / compare-at anywhere (form, bulk, stock card, purchase form sale column, priced value rename, price copy) | y | - |
| products.slug | change slug (could fold into products.price; separate is safer) | y | - |
| products.delete | delete product / variant | y | - |
| products.history | product activity log | y | - |
| categories.manage | categories, occasions, recipients | y | - |
| stock.view | list, card, movements | y | y |
| stock.see_cost | unit cost, stock value, rate jumps/rate_up, value sort, cost hint, at-risk, movement notes | y | - |
| stock.adjust | adjustments (list, new, pick) | y | - |
| damaged.view | damaged list | y | y |
| damaged.manage | mark, write off, repair | y | - |
| purchases.view | list, detail (money still D3) | y | y |
| purchases.receive | new purchase, finder, line; implies the D3 own-24h edit/void/confirm/pay | y | y |
| purchases.see_cost | money of ALL purchases, any age | y | - |
| purchases.manage_all | edit/void/confirm/pay any purchase any time, void confirmed | y | - |
| purchases.history | purchase change log | y | - |
| suppliers.view | list, detail | y | y |
| suppliers.edit | create, quick add, edit details | y | y |
| suppliers.deactivate | (de)activate; see / edit inactive suppliers | y | - |
| suppliers.see_money | due, credit, payments, ledger (page/PDF/Excel), credit hint | y | - |
| suppliers.pay | supplier payments + void, refunds + void | y | - |
| purchase_returns.view | list, detail | y | - |
| purchase_returns.manage | create, pickers, void | y | - |

Dependencies the role editor should enforce (a key alone would leak or be useless): `products.price` -> `products.edit` (stock-card price panel also needs `stock.see_cost`); `purchases.manage_all` -> `purchases.see_cost` -> `purchases.view`; `purchases.receive` -> `purchases.view`; `stock.adjust` -> `stock.view` + `stock.see_cost` (the add form takes a unit cost); `damaged.manage` -> `damaged.view` + `stock.see_cost`; `suppliers.pay` -> `suppliers.see_money` -> `suppliers.view`; `purchase_returns.*` -> `purchases.see_cost` + `suppliers.see_money` (every return page shows rates and credit). "Sale column" (products.price) and "purchase totals" (purchases.see_cost) are one flag today: `data-totals` in `purchases/form.html`, CSS `static/portal/stock.css:191-220`, JS `static/portal/stock.js:123`.

## 2. Line-by-line (all TSV lines)

#### `apps/catalogue/services/_common.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 9, 19 | imports / re-exports `is_owner` | - | - | (plumbing) |
| `require_owner` | 34, 35 | the shared owner gate; raises PermissionDeniedError. Must become `require_cap(actor, key)` | owner | - | (helper) |

#### `apps/catalogue/services/bulk.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `preview_price_change` | 135 | bulk price preview (old/new prices, signed token) | owner | price | products.price |
| `apply_price_change` | 204 | bulk price apply | owner | price | products.price |

#### `apps/catalogue/services/options.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 18 | import | - | - | (plumbing) |
| `update_value` | 188 | renaming an option value used by a priced variant (relabel = reprice). Staff may rename unpriced ones | owner (priced); owner, staff (unpriced) | price | products.price (extra check on top of products.edit) |

#### `apps/catalogue/services/prices.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `set_variant_price` | 123 | the one writer of price / compare-at (also called by stock.pricing and bulk) | owner | price | products.price |

#### `apps/catalogue/services/products.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 38 | import | - | - | (plumbing) |
| `_apply_slugs` | 181 | changing a product slug (public URL) | owner | public URL | products.slug (or fold into products.price/manage) |
| `duplicate_product` | 366 | staff may duplicate; `keep_price` only for owner (staff copy has no price) | owner, staff; price copy owner | price | products.edit; price copy = products.price |
| `delete_product` | 400 | delete product + files | owner | destructive | products.delete |

#### `apps/catalogue/services/taxonomy.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `save_term` | 80 | create/edit category, occasion, recipient | owner | site content | categories.manage |
| `move_term` | 110 | reorder terms | owner | site content | categories.manage |
| `delete_term` | 129 | delete terms | owner | destructive | categories.manage |

#### `apps/catalogue/services/variants.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 28 | import | - | - | (plumbing) |
| `add_variant` | 142 | any portal user adds a variant; giving price/compare-at needs owner | owner, staff; price owner | price | products.edit; price = products.price |
| `delete_variant` | 314 | delete a variant | owner | destructive | products.delete |
| `generate_variants` | 363 | `copy_price` of the default variant only for owner (staff: no price, inactive) | owner, staff; copy owner | price | products.edit; price copy = products.price |

#### `apps/catalogue/services/wishlist.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `_lock` | 38 | CUSTOMER account check for the wishlist. Not a portal permission | customer | - | NONE - keep as account type, never configurable |

#### `apps/portal/catalogue/tables.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 22 | `ALL` = default `Column.roles`; `columns_for(role)` hides every column from any other role (incl. a new custom role -> empty table) | owner, staff | UI | products.view (column.roles -> column.cap) |
| `actor_label` | 170 | history 'who' falls back to `str(actor.role).capitalize()` when no full name; needs the DB role name | - | display | (label only) |

#### `apps/portal/catalogue/views/_common.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `is_owner` | 33, 34 | request helper used by the product views; feeds forms (`owner=`) and templates | owner | - | (helper) -> products.price / products.delete / ... |
| `panel_context` | 95 | `is_owner` into HTMX panels (variant delete button in panels/variants.html) | owner | - | products.delete |

#### `apps/portal/catalogue/views/bulk.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `product_bulk` | 42 | bulk activate / deactivate | owner, staff | publishes to storefront | products.edit |
| `product_bulk_price` | 89 | two-step bulk price change page | owner | price | products.price |

#### `apps/portal/catalogue/views/parts.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 35 | import | - | - | (plumbing) |
| `product_image_add` | 64 | add photo | owner, staff | catalogue content | products.edit |
| `product_image_edit` | 84 | alt text / reorder photo | owner, staff | catalogue content | products.edit |
| `product_image_delete` | 108 | delete photo | owner, staff | catalogue content | products.edit |
| `product_option_add` | 125 | add option | owner, staff | catalogue content | products.edit |
| `product_option_edit` | 151 | rename option / add, rename, move value (priced rename re-checked in service) | owner, staff | catalogue content | products.edit |
| `product_option_delete` | 189 | remove option | owner, staff | catalogue content | products.edit |
| `product_value_delete` | 203 | remove option value | owner, staff | catalogue content | products.edit |
| `product_variants_generate` | 221 | generate variant combinations (price copy in service) | owner, staff | catalogue content | products.edit |
| `_variant_page` | 248 | `is_owner` into variant.html (active checkbox, hint) | owner | - | products.price |
| `product_variant_new` | 254, 257 | add variant; `owner` shows price fields; `active` forced False unless owner | owner, staff; price/active owner | price | products.edit; price = products.price |
| `product_variant_edit` | 284, 290 | edit variant; `owner` shows price fields; staff CAN toggle `active` here | owner, staff; price owner | price | products.edit; price = products.price |
| `product_variant_default` | 319 | set default variant (changes listed price) | owner, staff | catalogue content | products.edit |
| `product_variant_delete` | 333 | delete variant | owner | destructive | products.delete |

#### `apps/portal/catalogue/views/products.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 47 | import | - | - | (plumbing) |
| `product_list` | 93, 100, 123 | list page; `tables.columns_for(user.role)`; `is_owner` -> 'Change price' button | owner, staff; button owner | selling price only | products.view; button products.price |
| `product_per_page_pref` | 194 | save own UI preference | owner, staff | none | products.view |
| `product_view_pref` | 207 | save own UI preference | owner, staff | none | products.view |
| `product_edit_layout_pref` | 219 | save own UI preference | owner, staff | none | products.view |
| `product_export` | 231 | Excel of products incl. selling prices (no cost) | owner, staff | selling price | products.view (or products.export; default: same holders) |
| `_form_page` | 269 | `is_owner` -> History + Delete links, offer link | owner | - | products.history / products.delete / offers.* (other partition) |
| `product_new` | 286, 288 | create; `owner` adds price fields | owner, staff; price owner | price | products.edit; price = products.price |
| `product_edit` | 326, 331 | edit; `owner` adds price fields and (editing) slug fields | owner, staff; price+slug owner | price, URL | products.edit; products.price; products.slug |
| `_render_preview` | 364 | live preview honours posted price only for owner | owner | price | products.price |
| `product_new_preview` | 378 | preview, writes nothing | owner, staff | - | products.edit |
| `product_preview` | 384 | preview, writes nothing | owner, staff | - | products.edit |
| `product_active` | 393 | product online / offline | owner, staff | publishes | products.edit |
| `product_duplicate` | 406 | duplicate | owner, staff | - | products.edit |
| `product_delete` | 420 | delete confirm + delete | owner | destructive | products.delete |
| `product_history` | 441 | activity log of the product (who, price old->new) | owner | audit, price | products.history |

#### `apps/portal/catalogue/views/taxonomy.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `taxonomy_list` | 87 | category/occasion/recipient list | owner | site content | categories.manage |
| `taxonomy_new` | 136 | new term | owner | site content | categories.manage |
| `taxonomy_edit` | 141 | edit term | owner | site content | categories.manage |
| `taxonomy_move` | 147 | reorder | owner | site content | categories.manage |
| `taxonomy_delete` | 164 | delete | owner | site content | categories.manage |

#### `apps/portal/stock/present.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `is_owner` | 21, 22 | request helper for every stock view | owner | - | (helper) -> per-capability checks |

#### `apps/portal/stock/views_adjust.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 44 | `OWNER` tuple | - | - | (plumbing) |
| `stock_pick` | 116 | find fragment (stock numbers) shared by adjustments AND damaged (`?to=`) | owner | stock qty | any-of: stock.adjust (to=adjust), damaged.manage (to=damaged) |
| `adjustment_list` | 141 | adjustment history | owner | stock, cost | stock.adjust |
| `adjustment_new` | 196 | count / add (with unit cost) / remove stock | owner | stock value | stock.adjust |

#### `apps/portal/stock/views_damaged.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 34, 38, 39 | import + `PORTAL_ROLES` / `OWNER` tuples | - | - | (plumbing) |
| `damaged_list` | 66, 70, 110 | list; owner gets `damaged_list_with_cost` + `at_risk_total` | owner, staff; money owner | cost | damaged.view; money = stock.see_cost |
| `damaged_new` | 119 | mark units damaged | owner | stock | damaged.manage |
| `damaged_action` | 187 | write off / repair (reads cost rows) | owner | stock, cost | damaged.manage (implies stock.see_cost on this page) |

#### `apps/portal/stock/views_payments.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 40 | import | - | - | (plumbing) |
| `purchase_pay` | 78 | record a supplier payment on one purchase; gate = `_may_edit` (owner, or staff author < 24 h) | owner, staff (own, 24 h) | supplier money | D3 rule: purchases.manage_all OR (purchases.receive AND own AND window) |
| `payment_void` | 155, 173 | void a purchase payment (same gate; staff may void ANY single payment on own purchase, incl. one the owner added). Part of a supplier payment: owner redirected, staff get a message only | owner, staff (own, 24 h); supplier-payment part owner | supplier money | same D3 rule; redirect = suppliers.pay |

#### `apps/portal/stock/views_purchases.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 62, 64 | import + `PORTAL_ROLES` | - | - | (plumbing) |
| `purchase_list` | 307, 311, 380 | all purchases visible to both; money per row by D3; `due_sum` and month spend owner only | owner, staff; totals owner or own 24 h | cost, supplier money | purchases.view; money = purchases.see_cost or D3 |
| `_form_context` | 404, 413 | `credit` (supplier credit) owner and not edit; `is_owner` -> sale price column, totals JS | owner | supplier money, price | suppliers.see_money (credit); products.price (sale column); purchases.see_cost (totals) |
| `purchase_new` | 425, 451 | create purchase; `with_sale=owner` reads posted selling prices; rate-jump note | owner, staff; sale price owner | cost entry, price | purchases.receive; sale column = products.price |
| `_note_credit_used` | 533 | wording differs: owner 'Credit used', others 'paid from supplier credit' (amounts only if D3) | owner | supplier money | suppliers.see_money |
| `purchase_supplier_options` | 539 | supplier dropdown JSON (names only) | owner, staff | supplier names | any-of purchases.receive / purchases edit |
| `purchase_credit_hint` | 552 | supplier credit fragment | owner | supplier money | suppliers.see_money |
| `_note_rate_jumps` | 567 | rate-jump warning after save | owner | cost | stock.see_cost |
| `purchase_find` | 587 | variant finder sheet (recent = own purchases) | owner, staff | - | purchases.receive |
| `purchase_line` | 616, 624, 646 | one form line: owner only gets last unit cost hint (prefilled rate), current price, sale columns | owner, staff; hint/price owner | cost, price | purchases.receive; hint = stock.see_cost; sale = products.price |
| `purchase_detail` | 656, 662, 741 | detail: `show_money` (D3); owner: rate_jump, purchase_returns, payment allocations, history, return reference; `can_void` confirmed owner only; `edit_until` shown to non-owner | owner, staff | cost, supplier money, audit | purchases.view + D3; returns=purchase_returns.view; alloc=suppliers.see_money; history=purchases.history; void confirmed=purchases.manage_all |
| `_edit_context` | 778 | `edit_until` banner for non-owner | owner, staff | - | purchases.manage_all (= no window) |
| `purchase_edit` | 811, 830, 862 | edit (window); sale prices only owner (GET shows price, POST `with_sale`) | owner, staff (own, 24 h) | cost, price | D3 edit rule; sale = products.price |
| `purchase_void` | 919, 954 | void (window); confirmed purchase owner only; `is_owner` into void.html | owner, staff (own, 24 h); confirmed owner | destructive | D3 edit rule; confirmed = purchases.manage_all (or purchases.void_confirmed) |
| `reply` | 940, 995 | nested `reply()` of purchase_void / purchase_confirm: `is_owner` into template text | owner | - | purchases.manage_all |
| `purchase_confirm` | 983 | lock purchase; gate `_may_edit` | owner, staff (own, 24 h) | lock | D3 edit rule |

#### `apps/portal/stock/views_rates.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `stock_price` | 34 | Apply a suggested / typed selling price from the stock card panel | owner | price + cost | products.price AND stock.see_cost (panel shows cost) |

#### `apps/portal/stock/views_refunds.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `supplier_refund` | 54 | record supplier refund | owner | supplier money | suppliers.pay (or suppliers.refund) |
| `supplier_refund_void` | 118 | void refund | owner | supplier money | suppliers.pay (or suppliers.refund) |

#### `apps/portal/stock/views_returns.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 48 | `OWNER` tuple | - | - | (plumbing) |
| `purchase_return_list` | 180 | list with rates and credit | owner | cost, supplier money | purchase_returns.view |
| `_form_context` | 266 | hard-coded `is_owner: True` for the included templates | owner | - | (set from capability) |
| `purchase_return_new` | 271 | send goods back, creates credit | owner | cost, supplier money | purchase_returns.manage |
| `purchase_return_supplier_options` | 357 | dropdown JSON | owner | cost, supplier money | purchase_returns.manage |
| `purchase_return_lots` | 370 | lot picker with rates | owner | cost, supplier money | purchase_returns.manage |
| `purchase_return_line` | 397 | one line with rate | owner | cost, supplier money | purchase_returns.manage |
| `purchase_return_detail` | 425 | detail + history | owner | cost, supplier money | purchase_returns.view |
| `purchase_return_void` | 453 | void return | owner | cost, supplier money | purchase_returns.manage |

#### `apps/portal/stock/views_stock.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 28, 30 | import + `PORTAL_ROLES` (also `OWNER_PREF_KEYS`, `OWNER_CHIPS`) | - | - | (plumbing) |
| `stock_list` | 54, 58, 107 | owner: `stock_list_with_cost`, value sort, rate_up chip, totals | owner, staff; value owner | stock value, cost | stock.view; stock.see_cost |
| `render_card` | 122, 142 | owner: lot costs, movement notes, value, rate panel | owner, staff; cost owner | cost | stock.view; stock.see_cost (notes too); price form = products.price |
| `stock_card` | 151 | stock card entry | owner, staff | - | stock.view |
| `stock_moves` | 161, 164, 180 | all movements; notes owner only | owner, staff; notes owner | free-text notes | stock.view; notes = stock.see_cost (or stock.see_notes) |
| `stock_per_page_pref` | 186, 191 | ONE endpoint for stock, purchases, suppliers, adjustments, damaged, purchase_returns, customers prefs; adjustments/returns keys owner only | owner, staff; 2 keys owner | none | per-key capability map (the list's own view cap) |

#### `apps/portal/stock/views_supplier_ledger.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `supplier_ledger` | 108 | ledger viewer page | owner | supplier money | suppliers.see_money |
| `supplier_ledger_doc` | 150 | framed document | owner | supplier money | suppliers.see_money |
| `supplier_ledger_pdf` | 165 | PDF | owner | supplier money | suppliers.see_money |
| `supplier_ledger_xlsx` | 183 | Excel | owner | supplier money | suppliers.see_money |
| `supplier_ledger_pick` | 193 | Reports > Supplier ledger picker | owner | supplier money | suppliers.see_money |

#### `apps/portal/stock/views_supplier_pay.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `supplier_pay` | 159 | pay a supplier over several purchases | owner | supplier money | suppliers.pay (needs suppliers.see_money) |
| `supplier_payment_void` | 288 | void supplier payment | owner | supplier money | suppliers.pay |

#### `apps/portal/stock/views_suppliers.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 37, 39 | import + `PORTAL_ROLES` | - | - | (plumbing) |
| `supplier_list` | 94, 98, 186 | due/credit/inactive chips, balances, 'owed' owner only | owner, staff; money+inactive owner | supplier money, PII | suppliers.view; suppliers.see_money; inactive = suppliers.deactivate |
| `supplier_new` | 196 | create supplier (name, phone, email, VAT, notes) | owner, staff | PII | suppliers.edit |
| `supplier_edit` | 246, 250 | view/edit; inactive = 404 for non-owner; owner gets money | owner, staff; inactive owner | PII, supplier money | suppliers.view (GET) / suppliers.edit (POST); suppliers.deactivate for inactive |
| `page_ctx` | 277 | due, credit, payment history, legacy notes, ledger button only if owner | owner | supplier money | suppliers.see_money |
| `supplier_active` | 331 | deactivate / reactivate | owner | state | suppliers.deactivate |
| `supplier_quick` | 348 | quick add inside purchase form | owner, staff | PII (name) | suppliers.edit (or purchases.receive) |

#### `apps/stock/management/commands/convert_overpaid.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `handle` | 39 | requires an active owner to stamp voids (one-off command) | owner | - | (system: query the locked Owner role) |

#### `apps/stock/rules.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 10 | import | - | - | (plumbing) |
| `edit_window_open` | 26 | D3: owner any time; portal user only own purchase for 24 h. `can_see_purchase_costs` = same predicate | owner, staff | cost | purchases.manage_all / purchases.see_cost OR own-24h |

#### `apps/stock/selectors/stock.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 24 | import | - | - | (plumbing) |
| `clean_stock_params` | 112 | drops show=rate_up and sort=-value for non-owner (`viewer=`) | owner | cost | stock.see_cost |

#### `apps/stock/services/_common.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 8, 23 | import / re-export | - | - | (plumbing) |
| `require_owner` | 37, 38 | shared owner gate | owner | - | (helper) |
| `fresh_actor` | 52 | `owner_only=True` re-check under lock. Must re-read capabilities too (no per-request cache here) | owner | - | (helper) |

#### `apps/stock/services/adjustments.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `adjust_stock` | 185 | stock adjustment (+ fresh re-check line 191) | owner | stock value | stock.adjust |

#### `apps/stock/services/credit.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `_stamp` | 57 | SYSTEM actor: first active owner stamps voided_by | owner | - | (system: Owner role) |

#### `apps/stock/services/damaged.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `mark_damaged` | 58 | damaged stock action | owner | stock | damaged.manage |
| `write_off` | 146 | damaged stock action | owner | stock | damaged.manage |
| `repair` | 182 | damaged stock action | owner | stock | damaged.manage |

#### `apps/stock/services/pricing.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `apply_suggested_price` | 34 | price from the stock card | owner | price | products.price |
| `check_sale_prices` | 98 | validate sale prices typed on purchase form | owner | price | products.price |
| `apply_sale_prices` | 126 | apply them | owner | price | products.price |

#### `apps/stock/services/purchases.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 19 | import | - | - | (plumbing) |
| `void_purchase` | 450 | confirmed purchase: owner only | owner | destructive | purchases.manage_all (or purchases.void_confirmed) |

#### `apps/stock/services/refunds.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `add_refund` | 93 | supplier refund | owner | supplier money | suppliers.pay / suppliers.refund |
| `void_refund` | 143 | void refund | owner | supplier money | suppliers.pay / suppliers.refund |

#### `apps/stock/services/returns.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `receive_return` | 162 | purchase return | owner | stock, supplier money | purchase_returns.manage |
| `void_return` | 331 | void return | owner | stock, supplier money | purchase_returns.manage |

#### `apps/stock/services/supplier_payments.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `pay_supplier` | 208 | pay supplier | owner | supplier money | suppliers.pay |
| `void_supplier_payment` | 338 | void it | owner | supplier money | suppliers.pay |

#### `apps/stock/services/suppliers.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `(module)` | 24 | import | - | - | (plumbing) |
| `update_supplier` | 187 | deactivated supplier editable by owner only | owner | PII | suppliers.deactivate |

#### `apps/stock/tasks.py`

| function | lines | decides / protects | roles today | sensitivity | capability |
|---|---|---|---|---|---|
| `low_stock_digest` | 77 | RECIPIENT query: `role__in=[OWNER, STAFF]` for the Telegram digest; custom roles would be skipped | owner, staff | stock | stock.view (or notify.low_stock) |
| `stock_check` | 120 | RECIPIENT query: active owners get consistency alerts | owner | system | (Owner role / system.alerts; recommend keep locked) |

#### `templates/portal/damaged/_rows.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 2 | context comment | - |
| 16 | 'at risk EUR' value per lot | stock.see_cost |
| 18 | repair / write-off action links | damaged.manage |

#### `templates/portal/damaged/list.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 12 | 'Mark damaged' button | damaged.manage |
| 14 | `has-value` layout class | stock.see_cost |
| 15 | at-risk total card | stock.see_cost |
| 38, 39 | actions column / header | damaged.manage |

#### `templates/portal/products/edit.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 24 | History + Delete links | products.history, products.delete |
| 37 | 'Open the offer' link | offers view capability (other partition) |

#### `templates/portal/products/list.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 109 | bulk 'Change price' button | products.price |

#### `templates/portal/products/panels/variants.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 66 | variant delete form | products.delete |

#### `templates/portal/products/variant.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 67 | 'active' checkbox (hidden for staff only on NEW variant) | products.price |
| 72 | hint 'only the owner can set a price' (text says 'owner'; reword) | products.price |

#### `templates/portal/purchases/_line.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 3 | context comment | - |
| 15, 32 | sale price input + hidden `sale_was` | products.price |
| 22 | line total output | purchases.see_cost |

#### `templates/portal/purchases/confirm.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 13 | 'can still be voided' wording | purchases.manage_all |

#### `templates/portal/purchases/detail.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 49 | rate-jump pill | stock.see_cost |
| 63 | change history block | purchases.history |
| 138 | confirm dialog wording | purchases.manage_all |

#### `templates/portal/purchases/form.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 17 | header running total | purchases.see_cost |
| 23 | 'You can edit until HH:MM' (non-owner) | not manage_all |
| 24, 51 | `data-totals` (JS totals) + grand total | purchases.see_cost |
| 45 | column headers Sale / Total | products.price (Sale), purchases.see_cost (Total) - today one flag; `[data-totals]` CSS assumes both |
| 64 | supplier credit hint (htmx) | suppliers.see_money |

#### `templates/portal/purchases/void.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 16 | 'money kept as supplier credit' + amounts | suppliers.see_money |

#### `templates/portal/stock/_lots.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 1 | context comment | - |
| 12 | unit cost per lot | stock.see_cost |

#### `templates/portal/stock/_moves.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 1 | context comment | - |
| 7 | link to the purchase return number (other refs are shown to everyone) | purchase_returns.view |
| 10 | movement note | stock.see_cost (or stock.see_notes) |

#### `templates/portal/stock/_rows.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 3 | context comment | - |
| 17 | row value + rate-jump pill | stock.see_cost |

#### `templates/portal/stock/card.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 10, 45 | rate panel column (_rates.html, with the price Apply form) | stock.see_cost (+ products.price for Apply) |
| 25 | stock value at cost | stock.see_cost |
| 28 | owner actions block (adjust / mark damaged links) | stock.adjust, damaged.manage |

#### `templates/portal/stock/list.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 15 | stock value total card | stock.see_cost |
| 44 | Value column header | stock.see_cost |

#### `templates/portal/suppliers/_rows.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 7 | context comment | - |
| 18 | due / credit per supplier | suppliers.see_money |

#### `templates/portal/suppliers/form.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 21, 22 | header pills: due/credit (owner), 'Inactive' | suppliers.see_money |
| 30 | owner actions block (pay / refund / ledger / deactivate) | suppliers.pay, suppliers.see_money, suppliers.deactivate (split per button) |
| 117, 118 | payment history, legacy credit notes | suppliers.see_money |

#### `templates/portal/suppliers/list.html`

| lines | what `is_owner` hides or changes | capability |
|---|---|---|
| 38, 39 | `is-staff` layout class + money column header | suppliers.see_money |

## 3. Hidden role logic (not in the TSV, or only indirectly)

**Role turned into another variable**

| variable / argument | set at | consumers |
|---|---|---|
| `owner=` form argument | `parts.py` product_variant_new/edit, `products.py` product_new/edit | `apps/portal/catalogue/forms/products.py:68-79` (`init_price_fields`), `:189-190` (price, slug fields), `:376` (VariantForm); templates via `"price" in form.fields` (`has_price`) |
| `with_sale=owner` | `views_purchases.py` purchase_new / purchase_edit (`read_lines`) | posted `sale[]` ignored unless owner -> `_sale_items` -> `services/pricing.py` |
| `viewer=` | `views_stock.py` (`clean_stock_params`), `views_suppliers.py` supplier_edit (`supplier_detail(viewer=)`) | `selectors/stock.py:110`, `selectors/suppliers.py:110-145` (`recent[].total` None unless D3) |
| `show_money` (= `_may_see_costs`) | `views_purchases.py:661` | `purchases/detail.html` 15,16,29,31,33,43,44,51,61 (also hides **note** and **void reason**), payments list, `pay`, `total`, `rate_jump` |
| `seen` ids / `show_total` | `views_purchases.py` purchase_list | `purchases/_rows.html:4,6` (`pay`, total) |
| `rate_up_ids=` | `views_stock.py` stock_list | `selectors/stock.py stock_show_counts` |
| `*_with_cost` selector choice | stock_list, render_card, damaged_list, purchase_detail, supplier views | `selectors/stock.py:206,232,245,364`, `movements_with_notes`, `selectors/adjustments.py:142`, all of `selectors/supplier_payments.py`, `supplier_ledger.py`, `returns.py` |
| `can_change` / `can_edit` / `can_confirm` / `can_void` / `can_pay` / `edit_until` | `views_purchases.py` purchase_detail (`_may_edit`, `owner`) | `purchases/detail.html` 19,94,102 (void payment),108,115,117,122 |
| `pay_url` (`_pay_url(header, owner)`) | `views_purchases.py:145-153` | owner -> supplier pay page, others -> single purchase pay (needs suppliers.pay) |
| `parts`, `alloc`, `reference` blanking, `purchase_returns`, `history` | purchase_detail (owner only) | `purchases/detail.html` 56-58, 63-67, 101 |
| `credit`, `month`, `due_sum`, `chip.amount`, `owed`, `balances`, `due`, `ledger_report`, `legacy_notes` | list / form views, owner only | `purchases/list.html:16-24`, `_credit_hint.html`, `suppliers/list.html:14,23`, `suppliers/_history.html` (included only if owner) |
| `value`, `totals`, `rate`, `rate_jump`, `at_risk` | stock / damaged views | `stock/list.html:14-19`, `stock/_rates.html`, `_rows.html`, `card.html` |
| `OWNER_CHIPS`, `SUPPLIER_CHIPS[...][3]` owner flag, `OWNER_PREF_KEYS` | `views_stock.py:30-50`, `views_suppliers.py` | filter cards and `show=` validation (`allowed` set in supplier_list) |
| `is_owner: True` | `views_returns.py:266` | included templates |

**"Own rows" / time-window rules (exact list)**

| file:line | rule |
|---|---|
| `apps/stock/rules.py:19-33` | `edit_window_open`: owner; else portal user + author + < 24 h |
| `apps/stock/rules.py:35-39` | `can_see_purchase_costs` = same predicate |
| `apps/stock/services/purchases.py:123-130` | `check_may_change` (edit, void, confirm, add/void payment); different error for "not yours" vs "window closed" |
| `apps/stock/services/purchases.py:450` | confirmed purchase: void by owner only (author cannot) |
| `apps/portal/stock/views_purchases.py:128-153, 157-164` | `_may_edit`, `_pay_url`, `_may_see_costs`, `_closed` (message depends on own/other) |
| `apps/portal/stock/views_purchases.py:720-724, 778-783` | `edit_until` = created_at + 24 h for non-owner |
| `apps/portal/stock/views_payments.py` `_gate` | pay / void payment behind `_may_edit` |
| `apps/stock/selectors/suppliers.py:131-136` | recent purchase totals only for D3 rows |
| `apps/stock/selectors/purchases.py:88-90, 184` | "Mine" filter (a filter, not a permission) |
| `apps/stock/selectors/purchases.py:563-605` | recent variants / last supplier = own purchases (convenience, not permission) |
| replay guards: `purchases.py:251`, `purchase_payments.py:38`, `refunds.py:45`, `returns.py:100`, `supplier_payments.py:113` | entry_key replay only for the same user; never a capability |

**Outside this partition but depending on it**
- `apps/portal/templatetags/portal_tags.py:14-48`, `apps/portal/menu.py`: menu by role.
- `templates/portal/home.html:18,26`: low-stock and rate-jump cards link to the stock list (`?show=rate_up` is cost data).
- `templates/catalogue/partials/product_card.html:11-13` (portal mode, via `products/grid_items.html`, `_card.html`): edit link has no role check (fine while products.view implies access; with a view-only role it leads to the edit page -> decide view vs edit).
- `apps/orders` calls `stock.services.customer_returns.take_back` (`require_actor` at line 149) and reservations: these must not start requiring stock.* capabilities (a staff order action moves stock).
- `apps/portal/catalogue/views/products.py` uses `offer_selectors.offer_for_product` (offers partition).

**Templates with a role flag:** all are in section 2; no JS reads the role directly (only the `data-totals` attribute).

## 4. Rules that must NOT become configurable / need a special shape

- D3: own rows for 24 h. Model as: `purchases.receive` carries the fixed own-24h right; `purchases.see_cost` / `purchases.manage_all` lift it. No "see own costs" toggle unless the owner asks (would change BRD 04 §4).
- `SYSTEM` actor passes everything, but void purchase / payment requires a person (`purchases.py` void_purchase, `purchase_payments.py _lock`).
- Replay guards (same user), stale-edit checks, confirmed purchase never edited by anyone (`check_not_confirmed`), used-lot locks: not permissions.
- Wishlist `role == CUSTOMER` (`apps/catalogue/services/wishlist.py:38`): account type, never a capability. Likewise storefront customer checks.
- `credit._stamp` and `convert_overpaid` need "an active Owner user": bind to the locked system Owner role, not to a capability (a custom role must not be picked).
- `stock_check` alerts: keep to the Owner role (or an explicit key that only Owner has by default).
- Staff must keep: 404 (not 403) on inactive supplier detail; 400 (not 403) on owner-only pref keys; silent fallback for `show=rate_up` / `sort=-value` / supplier `show=due`; ignored (not refused) `sale[]` fields and staff `price` on preview. Parity test must record these, not only 200/403.
- Existing oddity to preserve or log, not fix silently: `purchase_supplier_options?keep=<id>` returns the name of an inactive supplier with purchases to staff (`selectors/purchases.py:635-647`).
- BRD 04 §4 says staff have "products and stock only (no prices)": staff do see selling prices (list, export, read-only on the edit page); "no prices" means no price editing.

## 5. Shared endpoints needing "any of" or per-parameter capability

`stock_pick` (`?to=adjust|damaged`), `stock_per_page_pref` (`key`: stock, purchases, suppliers, adjustments, damaged, purchase_returns, **customers**), `purchase_supplier_options` / `supplier_quick` / `purchase_find` / `purchase_line` (new and edit of purchases).

## 6. Query budgets (call sites of num_queries / CaptureQueriesContext)

| area | files (call sites) | total |
|---|---|---|
| portal pages | test_catalogue_export 1, test_stock_pages 5, test_purchase_pages 2, test_purchase_return_pages 2, test_supplier_ledger_pages 2, test_supplier_pages 2, test_supplier_refund_pages 2, test_damaged_pages 4, test_adjustment_pages 3, test_rate_pages 3 | 26 in 10 files |
| apps/stock/tests | alerts 2, checks 1, locks_fifo 1, public_stock 1, purchase_payments 2, rates 1, refunds 2, return_guards 1, return_read 1, returns 3, returns_selectors 3, selectors 7, supplier_balances 1, supplier_ledger 6, supplier_payments 3 | 35 in 15 files |
| apps/catalogue/tests | public_selectors 2, selectors 1 | 3 in 2 files |

Note: `test_stock_pages.py` card/moves caps are parametrised for owner AND staff.

## 7. Tests that create users by role / assert denial

Role-literal lines in `part-tests.tsv` (users are created once in fixtures, then reused):

| group | files (lines) |
|---|---|
| catalogue | apps/catalogue/tests/conftest 3 |
| portal | catalogue_fixtures 3, stock_fixtures 4 (includes staff2), test_catalogue_shell 3, test_catalogue_taxonomy 5, test_damaged_pages 1, test_purchase_return_pages 1, test_supplier_ledger_pages 4, test_supplier_pay_pages 1 (22) |
| stock | conftest 3, pricing 4, purchase_edit 2, purchase_payments 2, refunds 1, return_guards 2, returns 2, rules 1, selectors 1, services_adjustments 2, services_damaged 2, services_purchases 2, services_suppliers 3, supplier_payments 1, tasks 2 (30) |
| e2e | tests/e2e/test_stock_ui.py |

So changing `make_user(email, role)` (root conftest) covers almost all of them.

Lines mentioning `403` / `PermissionDenied(Error)` (not all are staff cases):

| group | files (lines) | total |
|---|---|---|
| portal | bulk 3, export 2, forms 1, permissions 4, products 6, shell 2, taxonomy 4, stock_pages 4, purchase_confirm 7, purchase_credit 2, purchase_pages 15, purchase_payment 5, purchase_return 5, supplier_ledger 3, supplier_pages 4, supplier_pay 5, supplier_refund 9, damaged 6, adjustment 5, rate 3 | 95 in 20 files |
| apps/stock/tests | customer_returns 2, pricing 5, purchase_confirm 4, purchase_edit 4, purchase_payments 5, refunds 3, returns 4, services_adjustments 4, services_damaged 5, services_purchases 5, services_suppliers 6, supplier_payments 3 | 50 in 12 files |
| apps/catalogue/tests | services_bulk 3, options 7, prices 2, products 5, taxonomy 2 | 19 in 5 files |

## Coverage

**240 of 240 lines accounted for.** Unexplained: none. (Module-level lines are imports or role tuple constants.)
