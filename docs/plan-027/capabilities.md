# Plan 027: capability catalogue

Registry: `apps/accounts/capabilities.py`. **Owner** holds every key (by account kind). **Staff** column = the seeded Staff role (`staff_default`), equal to today's behaviour.
Sensitivity: money, cost, PII, settings, users, content, normal. "Needs" = dependency, enforced by the role editor **and by `has_cap` at check time** (transitively). `(G)` = only an owner may grant it, and a user whose role holds it is managed only by an owner. A retired key is never reused.
"Code" lists the files and functions that map to the key (line-level detail: [inventory.md](inventory.md) and the scout notes). No key is needed for Home itself, Telegram linking, own preferences of pages one can open, or private media: any portal user.

## Orders
| Key | Label | Help text | Sens. | Needs | Staff | Code |
|---|---|---|---|---|---|---|
| orders.view | See orders | Order list, order page, slip and receipt | PII | - | yes | portal/orders/views.py (orders_list, order_detail, online badge, per page), views_reports.py; alerts `orders/emails.py:178`, `_common.alert_portal_users`; menu orders |
| orders.process | Confirm and reject orders | Accept or refuse new orders | money | orders.view | yes | lifecycle confirm_b/confirm_c/reject (:118, :149); actions CONFIRM, REJECT; views_actions order_act |
| orders.fulfil | Ship and deliver | Ship, ready for pickup, deliver, refused delivery, tracking, today's deliveries | money | orders.view | yes | lifecycle :172, :294, :361; fulfilment/services/shipping.py:85,141; actions SHIP, READY, DELIVER, REFUSE, RETRACK; sales/views_deliveries.py; menu deliveries |
| orders.cancel | Cancel unpaid orders | Cancel an order with no money on it; answer cancel requests | money | orders.view | yes | lifecycle.start_cancel (:421), cancel_request.decline_cancellation (:76, check :86); actions CANCEL, APPROVE_CANCEL, DECLINE_CANCEL |
| orders.cancel_paid | Cancel paid orders | Cancel an order that holds money (password asked) | money | orders.cancel | no | actions :123,162,200; transitions.py:181; views_actions.py:57,233,280; views_owner.py:157 |
| orders.refusal_deposit | Decide the deposit on a refused delivery | Keep or refund, instead of the shop default | money | orders.fulfil | no | lifecycle.py:371; views_actions.py:143,233; views_owner refuse |
| orders.abort_cancel | Undo a cancellation | Stop a cancellation before money moved | money | orders.view | no | lifecycle.py:466; transitions CANCELLING rows; actions ABORT_CANCEL |
| orders.switch_pay_later | Change to pay later | Turn an unpaid PayPal order into pay later | money | orders.view | no | lifecycle.py:500; SWITCH_TO_C |
| orders.reset_pin | Reset pickup PIN | | normal | orders.view | no | lifecycle.py:227; RESET_PIN |
| orders.edit_details | Edit contact and address | Unpaid orders' address and contact | PII | orders.view | yes | orders/services/details.py:155; details_selectors.access_for; views_details.py |
| orders.edit_paid_address | Change the address of a paid order | | PII | orders.edit_details | no | details.py:172; details_selectors.py:101 |
| orders.labels | Shipping labels | Buy, check, print and void labels (costs the shop money) | money | orders.view | yes | fulfilment/services/labels.py:208,259,363; views_labels.py |

## Payments and counter
| Key | Label | Help text | Sens. | Needs | Staff | Code |
|---|---|---|---|---|---|---|
| payments.record | Record payments | Cash, card, bank payments; show the PayPal QR for a balance. Collect on delivery also needs Ship and deliver | money | orders.view | yes | ledger.record_staff_payment (:174); lifecycle collect_and_deliver (:320); pay_token.py:36; views_record.py; payments/views.py collect / collect_status (:392, :428); sales/views_counter_paypal.paypal_status (:319); actions PAY, COLLECT |
| payments.review | Handle money warnings | Needs-review list, clear flags, classify, cancel a flagged counter sale | money | orders.view | no | review_list; review.py:72; counter_paypal.py:246; lifecycle.py:424; payments/services/gate.py:733 (classify_dashboard_refund); Home needs review; counter can_cancel |
| payments.adjust | Credits and reversals | | money | orders.view | no | ledger.py:222,302 |
| payments.refund | Refunds | PayPal and manual refunds, release an unknown refund | money | orders.view | no | ledger.py:398; payments/services/refunds.py:235,444 |
| sales.counter | Counter sale | Sell at the counter, including the PayPal QR | money | - | yes | counter.check_seller (:206), priced_sale (:261), place_counter_sale (:322); counter_paypal.py:275,312; views_counter.py, views_counter_paypal.py |
| sales.link_customer | Link a sale to a customer | Search customers at the counter (password asked); marks them Verified | PII | sales.counter, customers.verify | no | counter.py:263; views_counter.py:215,517 |

The money panel (`payments/views.order_money`) opens with any of payments.review, payments.adjust, payments.refund; each button needs its own key.

## Returns, Tax Free, customers
| Key | Label | Help text | Sens. | Needs | Staff | Code |
|---|---|---|---|---|---|---|
| returns.view | See returns | | PII | orders.view | yes | returns list / detail |
| returns.create | Create returns | Inside the normal rules | money | returns.view | yes | returns.py:129; views_new.py |
| returns.receive | Receive returned goods | Count goods back into stock | normal | returns.view | yes | returns_receive.py:147; views_steps.return_receive |
| returns.approve | Approve or reject returns | Own returns are approved at once | money | returns.view | no | returns.py:136-157 (owner returns are APPROVED at once), :263 `_owner_step`; return_approve / return_reject |
| returns.exception | Returns outside the rules | Late or non-returnable items, with a reason | money | returns.create | no | returns.py:136-147 (outside window / not returnable, reason required); views_new.py:59-121 |
| returns.refund | Refund and close returns | Sees refund amounts | money | returns.view, payments.refund | no | returns_refund.py:161,428,477; views_refund.py; return_close; return_selectors money columns |
| taxfree.record | Tax Free records | Add a record in time, mark validated or cancelled | money | orders.view | yes | tax_free.py:263,327; views_tax_free add / state |
| taxfree.correct | Correct Tax Free records | Late records and corrections | money | taxfree.record | no | tax_free.py:213 (late record), :344 (final-state correction) |
| taxfree.report | Tax Free report | Monthly list for the accountant | money | - | no | views_tax_free report / doc / pdf / xlsx; orders list links; menu reports-tax-free |
| customers.view | See customers | | PII | - | yes | portal/customers list / detail |
| customers.see_totals | Total money to collect on Customers | | money | customers.view | no | customers/views.py:138 |
| customers.verify | Mark customers Verified | Lets a customer pay later | money | customers.view | no | accounts.services.grant_verified :607; orders/services/verified.py:34,50; customer_verified; REMOVE_VERIFIED; reasons and names in history |
| reviews.view | Reviews | (page not built yet) | normal | - | yes | menu reviews |

## Catalogue
| Key | Label | Help text | Sens. | Needs | Staff | Code |
|---|---|---|---|---|---|---|
| products.view | See products | List with selling prices, Excel export | normal | - | yes | product_list, export, prefs; tables.columns_for |
| products.edit | Edit products | Text, photos, options, variants, online / offline, duplicate | content | products.view | yes | products, parts, bulk activate; catalogue services without owner gate |
| products.price | Set selling prices | Price and compare-at everywhere | money | products.edit | no | prices.py:123; bulk.py:135,204; variants.py:142,363; products.py:366; options.py:188 is the rename of an option value a priced variant uses (keeps prices consistent); stock/services/pricing.py; stock_price (also costs.view) |
| products.slug | Change product web address | | content | products.edit | no | products.py:181 |
| products.delete | Delete products and variants | | normal | products.edit | no | products.py:400; variants.py:314 |
| products.history | Product history | | normal | products.view | no | product_history |
| categories.manage | Categories, occasions, recipients | | content | - | no | taxonomy.py:80,110,129; views/taxonomy.py; menu categories |

## Stock and purchasing
| Key | Label | Help text | Sens. | Needs | Staff | Code |
|---|---|---|---|---|---|---|
| stock.view | See stock | Quantities, stock card, movements | normal | - | yes | views_stock.py; low-stock Home card; digest recipients `stock/tasks.py:77` |
| costs.view | See cost, profit and stock value | Unit costs, value, margins, rate jumps, movement notes, order and Home profit, cost of every purchase | cost | - | no | stock `*_with_cost` selectors, clean_stock_params; Home profit; order and return cost blocks; offer margin; rules.can_see_purchase_costs; menu reports-profit, reports-rate-change |
| stock.adjust | Adjust stock | | cost | stock.view, costs.view | no | adjustments.py:185; views_adjust.py; stock_pick?to=adjust |
| damaged.view | See damaged stock | | normal | stock.view | yes | damaged_list |
| damaged.manage | Mark, write off, repair damaged stock | | cost | damaged.view, costs.view | no | damaged.py:58,146,182; views_damaged; stock_pick?to=damaged |
| purchases.view | See purchases | Money only for own purchases within 24 h | normal | - | yes | purchase_list / detail |
| purchases.receive | Enter purchases | Own purchase can be changed, confirmed and paid for 24 h (D3) | money | purchases.view | yes | purchase_new / find / line / supplier options; rules.edit_window_open |
| purchases.manage_all | Change any purchase any time | Includes voiding confirmed ones and the history | money | purchases.view, costs.view | no | rules.py:19-39; purchases.py:450; purchase history block (selector stock/selectors/purchases.py:452, shown on purchase_detail) |
| suppliers.view | See suppliers | | PII | - | yes | supplier_list / edit (GET) |
| suppliers.edit | Add and edit suppliers | | PII | suppliers.view | yes | supplier_new / quick / edit |
| suppliers.deactivate | Deactivate suppliers | Also sees inactive ones | normal | suppliers.edit | no | supplier_active; suppliers.py:187; inactive filter and 404 |
| suppliers.see_money | Supplier money | Due, credit, payments, ledger | money | suppliers.view, costs.view | no | page_ctx, list balances, supplier_ledger*, credit hint; menu reports-supplier-ledger |
| suppliers.pay | Pay suppliers and record refunds | | money | suppliers.see_money | no | supplier_payments.py:208,338; refunds.py:93,143; views_supplier_pay, views_refunds |
| purchase_returns.view | See purchase returns | | cost | costs.view, suppliers.see_money | no | purchase_return_list / detail; movement link |
| purchase_returns.manage | Send goods back to suppliers | | money | purchase_returns.view | no | returns.py:162,331; views_returns new / lots / line / void |

## Marketing, content, reports, settings
| Key | Label | Help text | Sens. | Needs | Staff | Code |
|---|---|---|---|---|---|---|
| coupons.view | See coupons | Personal codes are masked and (Phase 2) not searchable by code | normal | - | yes | coupons list / detail |
| coupons.view_personal | See personal coupon codes and emails | Also search by personal code | PII | coupons.view | no | marketing/selectors code_for_viewer, include_emails; order detail, receipts, counter "sell again" |
| coupons.manage | Create and change coupons | Includes sorry coupons | money | coupons.view_personal | no | coupons.py:292,324,370,395; personal.py:56,74,130; views, views_preview, views_sorry |
| offers.view | See offers | | normal | - | no | offers list / detail; product edit link |
| offers.manage | Create and change offers | Changes selling prices | money | offers.view | no | offers.py:415-626; views_offers, views_offer_preview |
| banners.manage | Home page banners | | content | - | no | banners.py (7 writes); portal banners |
| pages.manage | Content and legal pages | | content | - | no | pages.py (8 writes); portal pages |
| reports.view | Sales and stock reports | (pages not built yet) | money | - | yes | menu reports-sales, dues, cash, stock, purchases |
| settings.shop | Shop information | | settings | - | no | settings.py:179; settings_shop + history |
| settings.shipping | Shipping settings | | settings | - | no | shipping.py:84; settings_shipping + history |
| settings.payments | Payment settings | | settings, money | - | no | settings.py:328; settings_payments + history; `lock_settings` |
| users.manage (G) | Manage users | Edit names, deactivate, send reset links, assign roles (adding, reactivating and email changes are the owner's) | users | - | no | accounts.services _lock and team services; portal/team |
| roles.manage (G) | Manage roles | Create and change what roles may do | users | users.manage | no | Phase 2 role services |
| activity.view | Activity log | Rows of the areas the person may see; personal codes masked without coupons.view_personal | PII | - | no | activity/views.py; order activity block |
| ai.manage | AI chat bot settings | (page not built yet) | settings | - | no | menu ai-chat |

**Total: 68 keys; Staff has 24.** The Phase 0 harness is the authority on "Staff today": if it disagrees with this table, the table is corrected before Phase 1.

## Rules outside capabilities (never configurable)
- PayPal money only through `record_verified_capture`; confirmation only by verified money (D0006). No person types a PayPal payment.
- Append-only ledger, refundable limits, in-flight / balance-zero / review guards, abort only if nothing hit the ledger.
- Own-order ban (applies to the owner too).
- D3 window length (24 h) and "own rows"; confirmed purchase is never edited; used-lot locks; replay keys; stale-edit checks.
- Account kind: customer vs portal (checkout, wishlist, account pages, erasure, Google sign-in, sessions 7 d / 12 h).
- Django admin, `is_staff`, `has_perm`: owner kind only.
- Making or removing an owner, adding a portal user, reactivating a user, changing an email: owners only. At least one active owner. Nobody changes their own role.
- Owner alert recipients (money warnings, settings changes, stock checks, contact fallback) and system stamping by "an active owner".
- `create_owner` / `createsuperuser` command line.

## Data keys (leak-tested)
`costs.view`, `coupons.view_personal`, `suppliers.see_money`, `customers.see_totals`, `returns.refund`, `taxfree.report`, `activity.view`, `payments.*`, `customers.view`, `suppliers.view`, `orders.view`. Carve-outs as today: D3 own purchases (24 h), selling prices, "To collect" on Home and Orders.

## Money combinations to warn about (role editor and owner alert)
- `orders.switch_pay_later` + `customers.verify` + `orders.process`: one person can confirm an unpaid PayPal order as pay-later.
- `payments.adjust` + `orders.fulfil`: credit a balance away and hand over the goods.
- `customers.verify` + `orders.process`: trust a customer and confirm their pay-later orders.
