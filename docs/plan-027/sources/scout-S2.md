# plan-027 scout S2: orders, payments, returns, fulfilment, portal sales/customers, PayPal

Read-only scout. No tests were run. "owner+staff" = `PORTAL_ROLES`. REAUTH = allauth `reauthentication_required`.
Capability keys are proposals; reuse across scouts must be reconciled.

## 0. Key findings

1. **Keep `User.role` as the base type** (owner / staff / customer) and layer capabilities on top. `is_portal_user` (`apps/accounts/actors.py`), `actor_role` (`_common.py:60`), transition actor strings, `actions.available_actions` (`actions.py:118`), `alert_portal_users`, `emails.py:178`, `portal_selectors.py:572`, `counter.py:85` all test `role in (owner, staff)`. A custom role stored as a new `role` value would be refused everywhere and disappear from timelines and alerts.
2. **"Cancel paid" is one power spread over 7 places** that must move together: `actions.py:123,162`, `actions.py:200` (`needs_owner_confirm`), `transitions.py:181` (`role == "staff"`), `views_actions.py:57` (`_guards` forces `expected_paid=0`), `:233` (password redirect), `:280` (stale fallback), `views_owner.py:157,273` (role=OWNER hard-coded). A partial change either lets a role cancel a paid order without the password page, or offers a button the transition refuses.
3. **Services only ask "is a portal user?"** for most writes. View-only capability checks would not protect them (list in section 3c). `fresh_actor` re-reads the user under the order lock, so the capability lookup must be on that fresh object (no stale per-request cache).
4. **Reauth sits on views, not on powers.** `return_approve / reject / close` and the Tax Free correction have no reauth. If they become grantable, decide whether that stays (parity says yes).
5. **Query budgets** include exact counts (online badge 4, counter status 7, return page 3/4): capability loading must add no query (select_related in auth `get_user` and in `fresh_actor`, or JSON on the joined role row).

## 1-2. Every TSV line (coverage: 166 of 166)

### A. Domain layer (apps/orders)

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| apps/orders/account_signals.py:18 | on_user_logged_in | guest-order linking runs for customers only | customer | PII | none (user type, keep) |
| apps/orders/actions.py:83,116,118,120 | ActionState.role / available_actions | string 'owner'/'staff' picks the offered buttons; anything else gets none | owner+staff | money | replace `role` by a capability set |
| apps/orders/actions.py:200 | needs_owner_confirm | password page for owner-only actions and for cancel/approve/refuse with money | owner | money | orders.cancel_paid / orders.refusal_deposit / the 4 owner actions |
| apps/orders/customer_list_selectors.py:50 | customers() | list = users of type customer | n/a | PII | none (user type) |
| apps/orders/details_selectors.py:9,101 | access_for | portal user may edit; address of a paid order only for owner | owner+staff (paid address: owner) | money/PII | orders.edit_details + orders.edit_paid_address |
| apps/orders/emails.py:178 | order_new_alert recipients | Telegram to every active owner and staff | owner+staff | PII-light | recipient capability orders.view (or keep base type) |
| apps/orders/models.py:685,780 | OrderEvent/return origin literals | 'customer' is an origin value, not a role | n/a | none | none (false positive) |
| apps/orders/portal_selectors.py:572 | order_page actor names | timeline names resolved only for role owner/staff | owner+staff | display | base type 'portal user' (a new role must not vanish) |
| apps/orders/portal_selectors.py:583 | order_page customer_verified | customer account check | n/a | PII | none (user type) |
| apps/orders/services/_common.py:27,64,65,67 | actor_role | maps actor to system/owner/staff; feeds transitions and check_seller | owner+staff | money | keep as base type; capabilities checked separately |
| apps/orders/services/_common.py:79 | fresh_actor(owner_only=True) | the single owner gate of ~14 services (re-read after the order lock) | owner | money/refund | fresh_actor(need='<capability>') |
| apps/orders/services/_common.py:182 | alert_owners | money / review / return-approval alerts to owners | owner | money | fixed to owners (or payments.review holders, never empty) |
| apps/orders/services/_common.py:187 | alert_portal_users | alerts to owner+staff | owner+staff | low | all portal users |
| apps/orders/services/cancel_request.py:54 | request_cancellation | only an active customer asks | customer | - | none (user type) |
| apps/orders/services/counter.py:85 | _clean_contact | a sale may not use a portal user's email | rule | PII/security | none (must cover every portal role) |
| apps/orders/services/counter.py:143,145 | _check_customer | linked account must be an active customer | rule | PII | none (user type) |
| apps/orders/services/counter.py:207 | check_seller | only portal users sell | owner+staff | money | sales.counter |
| apps/orders/services/details.py:23,172 | edit_details | staff may not change the address of a paid order (PermissionDenied) | owner+staff / paid address: owner | money/PII | orders.edit_details, orders.edit_paid_address |
| apps/orders/services/returns.py:21,136 | create_return | outside window / non-returnable only owner; owner's return is auto-APPROVED, others REQUESTED and owners alerted | owner+staff (exception, auto-approve: owner) | refund | returns.create; returns.approve (auto-approve); returns.exception |
| apps/orders/services/review.py:131 | revoke_verified_or_flag | staff accounts never lose/gain Verified | rule | - | none (user type) |
| apps/orders/services/tax_free.py:28,213 | _add_choice | after 7 days only the owner adds a record | owner+staff / late: owner | tax document | taxfree.record; taxfree.record_late |
| apps/orders/services/tax_free.py:344 | set_tax_free_state | any move other than Issued->Validated/Cancelled is an owner correction (no reauth) | owner+staff / correction: owner | tax document | taxfree.correct |
| apps/orders/services/verified.py:24,27 | _target | target must be an active customer | rule | - | none (user type) |
| apps/orders/services/verified.py:54 | owner_grant_verified | 'owner' is the grant SOURCE; the gate is owner_only at :50 | owner | credit risk | customers.verify |
| apps/orders/transitions.py:74,95,96 | TABLE actors | _STAFF=(staff,owner); Cancelling->New/Confirmed (abort) owner only | owner+staff / abort: owner | money | orders.abort_cancel (keep actor = base type or capability-aware) |
| apps/orders/transitions.py:182 | _staff_only_unpaid | staff cannot start a cancel when paid != 0 | owner when paid | money/refund | orders.cancel_paid |

### B. Customers views (apps/portal/customers/views.py)

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| apps/portal/customers/views.py:4 | docstring | describes the gate | owner | - | - |
| apps/portal/customers/views.py:108,138 | customers_list | page for portal; 'To collect' total (all customers) only owner | owner+staff (total: owner) | PII + money | customers.view; customers.see_total_due |
| apps/portal/customers/views.py:172,175,198 | customer_detail | owner sees Verified reasons, actor names, Mark/Remove Verified buttons | owner+staff (extras: owner) | PII | customers.view; customers.verify |
| apps/portal/customers/views.py:249 | customer_verified (REAUTH) | mark / remove Verified (lets customer pay later) | owner | credit risk | customers.verify |
| apps/portal/customers/views.py:279 | customer_verified error branch | 'customer' is an error key | - | - | none (false positive) |

### C. Order views (apps/portal/orders)

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| apps/portal/orders/present.py:75,78,79 | role_of / is_owner | helper used by returns, orders, reports, marketing, offers | owner+staff | - | replace by has_cap(user, key) |
| apps/portal/orders/present.py:311,370 | detail_context | owner_view -> is_owner, owner_actions, owner_paid_actions | owner | money | per action capability |
| apps/portal/orders/present.py:332 | detail_context customer card | key name only | - | PII | none (false positive) |
| apps/portal/orders/reports.py:47,65 | slip_data / slip_sheet | 'customer' dict key | - | PII | none (false positive) |
| apps/portal/orders/views.py:143 | orders_list | list, cards with money to collect | owner+staff | PII + money | orders.view |
| apps/portal/orders/views.py:265 | _tax_free_links | links to the monthly Tax Free list | owner | tax/money totals | taxfree.report |
| apps/portal/orders/views.py:366 | orders_per_page_pref | own preference | owner+staff | low | orders.view |
| apps/portal/orders/views.py:380 | order_detail (decorator) | detail page | owner+staff | PII | orders.view |
| apps/portal/orders/views.py:422,436 | order_detail owner block | cost, profit, activity log, money panel link, sorry coupon, owner actions (owner_selectors imported only here) | owner | cost-profit | orders.see_profit (= stock.see_cost); activity.view; payments.manage; marketing.sorry_coupon |
| apps/portal/orders/views.py:426 | order_detail coupon_code_shown | personal coupon code masked for non-owner | owner | money (code is spendable) | marketing.see_personal_codes |
| apps/portal/orders/views.py:431 | order_detail tax_free card | owner: late add + correction controls | owner extras | tax | taxfree.record_late / taxfree.correct |
| apps/portal/orders/views.py:432 | order_detail `if role == OWNER` | gate of the owner block | owner | cost-profit | as above |
| apps/portal/orders/views_actions.py:57 | _guards | owner on /act/ forces expected_paid=0 (must look unpaid, else password page); staff post their own figure | owner | money | orders.cancel_paid |
| apps/portal/orders/views_actions.py:143 | _refuse | deposit keep/refund choice taken only from owner | owner | money/refund | orders.refusal_deposit |
| apps/portal/orders/views_actions.py:233,237 | _owner_confirm_redirect | owner acting on money goes to the password page | owner | money + reauth | orders.cancel_paid / orders.refusal_deposit |
| apps/portal/orders/views_actions.py:257 | order_act | all plain actions: confirm, reject, ship, ready, deliver, collect, pay, refuse, cancel, approve/decline cancel, retrack | owner+staff | money | per action: orders.confirm, orders.reject, orders.fulfil, orders.deliver, payments.record, orders.refuse, orders.cancel |
| apps/portal/orders/views_actions.py:280 | order_act StaleOrder fallback | owner whose 'unpaid' order got money is sent to the password page | owner | money + reauth | orders.cancel_paid |
| apps/portal/orders/views_details.py:65 | order_details | edit contact/address | owner+staff | PII | orders.edit_details |
| apps/portal/orders/views_labels.py:36,79,103,124 | order_label, _lookup, _void, _pdf | buy / re-check / void / print a Sendcloud label | owner+staff | shop cost (label costs money) + PII | orders.labels (or orders.fulfil) |
| apps/portal/orders/views_owner.py:4 | docstring | - | owner | - | - |
| apps/portal/orders/views_owner.py:157 | _state | action state hard-coded role=OWNER (hidden: does not read the user) | owner | money | pass the user's capabilities |
| apps/portal/orders/views_owner.py:220 | _remove_verified | error key | - | - | none (false positive) |
| apps/portal/orders/views_owner.py:273 | order_owner_action (REAUTH, one-time key) | switch-to-c, reset-pin, abort-cancel, remove-verified, cancel / approve-cancel (paid), refuse (deposit) | owner | money | orders.switch_pay_later, orders.reset_pin, orders.abort_cancel, customers.verify, orders.cancel_paid, orders.refusal_deposit |
| apps/portal/orders/views_reports.py:81,87,93,99 | order_slip, _doc, _pdf, _xlsx | packing slip (no prices) | owner+staff | PII | orders.view |
| apps/portal/orders/views_reports.py:108 | _receipt | owner flag only unmasks personal coupon code | owner | money | marketing.see_personal_codes |
| apps/portal/orders/views_reports.py:111,117,123,132 | order_receipt, _doc, _pdf, _xlsx | receipt with prices and payments | owner+staff | PII + money | orders.view |
| apps/portal/orders/views_tax_free.py:50,83 | order_tax_free_add / _state | add record, move state (late/correction checked in service) | owner+staff | tax | taxfree.record |
| apps/portal/orders/views_tax_free.py:127,145,151,167 | tax_free_report, _doc, _pdf, _xlsx | monthly list of sales for the accountant | owner | money totals | taxfree.report |

### D. Payments (apps/portal/payments/views.py)

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| apps/portal/payments/views.py:45 | STAFF_ROLES | module constant = owner+staff | owner+staff | - | - |
| apps/portal/payments/views.py:81 | review_list | orders flagged for money risk | owner | money | payments.review |
| apps/portal/payments/views.py:302 | order_money (REAUTH; signed `issued`) | money panel: credit, manual_refund, reverse, refund (PayPal), clear flag, classify, release_unknown | owner | money/refund | payments.manage (view) + payments.credit, payments.refund, payments.reverse, payments.review |
| apps/portal/payments/views.py:389,425 | collect / collect_status | show the customer's PayPal QR for a balance (no money written by staff) | owner+staff | money (safe: D0006) | payments.collect |

### E. Returns (apps/portal/returns)

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| apps/portal/returns/present.py:211 | detail() | `is_owner` in context; `do`, `parts`, `money` owner only | owner | refund | returns.approve / returns.refund / returns.see_money |
| apps/portal/returns/views.py:35,36 | is_owner | second copy of the helper | owner | - | - |
| apps/portal/returns/views.py:71 | render_detail | owner: refund parts, PayPal states, money, costs block | owner | refund + cost | returns.see_money; returns.refund; stock.see_cost (costs) |
| apps/portal/returns/views.py:98,101,142 | return_list | owner sees refund / paid-back columns | owner+staff (money: owner) | refund | returns.view; returns.see_money |
| apps/portal/returns/views.py:148 | return_detail | detail page | owner+staff | PII | returns.view |
| apps/portal/returns/views_new.py:28,47,121,217 | return_new / _order_block / return_order_lines | owner may pick lines outside window / non-returnable and gives the exception reason | owner | refund | returns.exception |
| apps/portal/returns/views_new.py:118,209 | return_new / return_order_lines decorators | create a return | owner+staff | PII | returns.create |
| apps/portal/returns/views_refund.py:110 | return_refund (REAUTH) | refund a received return | owner | refund | returns.refund (+payments.refund) |
| apps/portal/returns/views_refund.py:191 | return_part_retry (REAUTH) | send a PayPal part again | owner | refund | returns.refund |
| apps/portal/returns/views_refund.py:250 | return_part_drop (REAUTH) | drop a refund part | owner | refund | returns.refund |
| apps/portal/returns/views_steps.py:27,199 | return_receive imports / page | owner flag only changes what return_page loads | owner+staff | - | - |
| apps/portal/returns/views_steps.py:46 | return_approve (no reauth) | approve | owner | refund path | returns.approve |
| apps/portal/returns/views_steps.py:124 | return_reject (no reauth) | reject | owner | refund path | returns.approve |
| apps/portal/returns/views_steps.py:142 | return_close (no reauth) | close without refund | owner | refund (money kept) | returns.refund (or returns.close) |
| apps/portal/returns/views_steps.py:195 | return_receive | count goods back into stock | owner+staff | stock | returns.receive |

### F. Sales, deliveries, record payment (apps/portal/sales)

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| apps/portal/sales/forms.py:81 | CustomerPick queryset | choices are active customers | n/a | PII | none (user type) |
| apps/portal/sales/views_counter.py:85 | OWNER constant | used by _is_owner and counter_customers | owner | - | - |
| apps/portal/sales/views_counter.py:215 | _picked_customer | posted customer: non-owner 403, owner needs recent reauth | owner | PII + credit | sales.link_customer |
| apps/portal/sales/views_counter.py:224,249,270,389 | context / kwargs | 'customer' keys | - | - | none (false positive) |
| apps/portal/sales/views_counter.py:250,271 | _ticket_context | is_owner -> customer card in templates | owner | PII | sales.link_customer |
| apps/portal/sales/views_counter.py:312 | counter_sale | sell; take cash/card/bank or start PayPal hold | owner+staff | money | sales.counter |
| apps/portal/sales/views_counter.py:466,479 | counter_find / counter_quote_view | search items, price ticket | owner+staff | low | sales.counter |
| apps/portal/sales/views_counter.py:517 | counter_customers (recent reauth) | customer search | owner | PII | sales.link_customer |
| apps/portal/sales/views_counter.py:527 | counter_done | sale done page | owner+staff | PII | sales.counter |
| apps/portal/sales/views_counter_paypal.py:159,169 | _context | is_owner; can_cancel = owner or not needs_review (:174-176) | owner for flagged | money | orders.cancel_flagged; payments.manage (links) |
| apps/portal/sales/views_counter_paypal.py:216,227,316,342,379,415 | paypal_page, _qr, _status, _check, _switch, _cancel | held PayPal sale: QR, poll, check, switch to cash, cancel unpaid | owner+staff | money | sales.counter |
| apps/portal/sales/views_deliveries.py:131,135 | deliveries_page | role variable -> build_card -> action_state -> buttons | owner+staff | PII | orders.fulfil |
| apps/portal/sales/views_deliveries.py:170 | deliveries_out | bulk 'Out for delivery' | owner+staff | low | orders.fulfil |
| apps/portal/sales/views_record.py:18 | record_payment | find orders that owe money | owner+staff | PII + money | payments.record |

### G. Templates

| file:lines | function / block | decides | allowed today | sensitivity | proposed capability |
|---|---|---|---|---|---|
| templates/portal/counter/_customers.html:4 | chip | hx-vals `customer` key | - | - | none (false positive) |
| templates/portal/counter/_paypal_actions.html:28 | review/refund links | order + money panel links | owner | money | payments.manage |
| templates/portal/counter/_quote.html:12 | hidden input | `customer` field | - | - | none (false positive) |
| templates/portal/counter/_quote.html:55 | contact card | include for owner | owner | PII | sales.link_customer |
| templates/portal/counter/sale.html:26,28 | waiting sale | flagged sale: only owner cancels | owner | money | orders.cancel_flagged |
| templates/portal/counter/sale.html:61,62 | customer card | heading and password prompt | owner | PII | sales.link_customer |
| templates/portal/customers/detail.html:44 | history row | shows h.granted/source; names at :45 `owner and h.actor` | owner (names) | PII | customers.verify |
| templates/portal/orders/_customer.html:6 | section markup | class name matched by grep | - | - | none (false positive) |
| templates/portal/orders/_owner.html:7 | owner card | whole cost/profit/actions card behind `{% if owner %}` | owner | cost-profit | orders.see_profit + per action |
| templates/portal/orders/_request.html:33,45 | money panel buttons | `is_owner and money_url` | owner | money | payments.manage |
| templates/portal/returns/list.html:33,34,48 | money column | refund / paid back | owner | refund | returns.see_money |

Unexplained lines: none

## 3. Hidden role logic (role turned into another variable)

### 3a. Variables and flags

| source | becomes | consumers |
|---|---|---|
| `portal/orders/present.py:311` `owner_view` | `is_owner`, `owner_actions`, `owner_paid_actions` | `orders/_request.html:33,45`; `orders/_more.html:47`; `orders/_owner.html:26`; `views.py:446` (owner action URLs) |
| `views.py:432` `role == OWNER` | context `owner` (cost block), `activity`, `money_url`, `sorry_ok` | `orders/_owner.html` (all), `_request.html`, `present.owner_block`, `present.activity_block`, `orders.owner_selectors` |
| `views.py:426` `owner=` | coupon masking | `marketing/selectors.py:230-241` (`code_for_viewer`, `order_code_for_viewer`) |
| `views.py:431` `owner=` | `tf.can_add`, `tf.late_staff`, `tf.correct` | `portal/orders/tax_free.py:39-70`; `orders/_tax_free.html:43-67` |
| `views_reports.py:108` `owner=` | receipt coupon code | `orders/reports.py:95,103` then receipt document, PDF and Excel (`receipt_sheet`) |
| `views_actions.py:57,143` `owner` | `expected_paid`, refusal `deposit` | `lifecycle.start_cancel`, `lifecycle.refuse_delivery` (`:371` owner_only when choice differs from the default) |
| `views_owner.py:157` literal `Role.OWNER` | action state | `actions.available_actions` |
| `present.py` `page.state(role=...)`, `portal_selectors.py:385,515`, `views_deliveries.py:135,106` | `ActionState.role` | `available_actions`, `warnings`, delivery card flags, `deliveries/_card.html` |
| `orders/details_selectors.py:101` `owner=is_owner` | editable field set | `views_details.py:46` `address_locked`, `orders/details.html:34`; `templatetags/order_details_tags.py:16` (edit link in `orders/_customer.html:7`) |
| `customers/views.py:138` | `owed` (None for others), Due card amount | `customer_list_selectors` / portal `selectors.owed`; `customers/_cards.html` |
| `customers/views.py:175` `with_reasons=owner` | reasons in history, `owner` | `customer_list_selectors.py:168,188`; `customers/detail.html:19,45` |
| `returns/views.py:71,101` -> `return_page(owner=)`, `return_list(owner=)` | refund parts, money, line value, columns | `return_selectors.py:193-215,334-398` (extra query and columns); `returns/present.py:36,158,173-225`; `returns/list.html:33-48`; `returns/detail.html:28-90` |
| `returns/present.py:158-167` `actions(owner=)` | `do.approve/reject/refund/close/waiting` | `returns/detail.html:20` and action bar |
| `returns/views.py:74-92` | PayPal part states and `costs` | `payments.selectors.return_part_states`; `orders.owner_selectors.return_costs_with_cost:236` |
| `views_new.py:38-105` `owner` | `refused`, `locked`, `ask_exception` | `returns/_order_lines.html:18-59` |
| `services/returns.py:136` `owner` | return status APPROVED vs REQUESTED, `approved_by`, events, owner alert | `views_new.py` success text "The owner approves it" |
| `views_counter.py:127,135` `_is_owner`, `_can_link` | `is_owner`, `can_link` | `counter/sale.html:26-66`, `counter/_quote.html:55-56`, `_contact.html`; `_start_again` coupon (`:341`, not in the TSV) |
| `views_counter_paypal.py:159` | `is_owner`, `can_cancel` | `counter/_paypal_actions.html:28,33` |
| `portal/views.py` home `owner` (other scout's file) | `home_counts(owner=)` rate jumps, `profit`, `is_owner` | `orders/portal_selectors.py:276,299`; `orders.owner_selectors.profit_between`; `portal/home.html:21` |

No role logic was found in `static/**/*.js` (grep hits are ARIA roles and comments) or in `integrations/paypal/*`, `payments/views.py` storefront endpoints (they use `can_view` / pay grant).

### 3b. Owner gates inside services (grep `owner_only` / `is_owner`); these have no TSV line

| service | gate | key |
|---|---|---|
| `orders/services/ledger.py:222,302,398` | credit, reversal, manual refund | payments.credit / .reverse / .refund |
| `lifecycle.py:227,466,500` | reset PIN, abort cancel, switch to C | orders.reset_pin / .abort_cancel / .switch_pay_later |
| `lifecycle.py:371,424` | non-default deposit outcome; cancel a flagged counter sale | orders.refusal_deposit / .cancel_flagged |
| `review.py:72`, `counter_paypal.py:246` | clear review flag / complete held sale | payments.review |
| `returns.py:263` (`_owner_step`: approve, reject) | returns.approve |
| `returns_refund.py:161,428,477` | refund, drop part, close | returns.refund |
| `payments/services/refunds.py:235,444` | PayPal refund, release unknown | payments.refund |
| `payments/services/gate.py:733` | classify dashboard refund | payments.review |
| `verified.py:34,50` | revoke / grant Verified | customers.verify |
| `counter.py:263` | link a sale to a customer | sales.link_customer |

`return_refunds.retry_return_part` has no own gate line; it goes through `refunds` / `returns_refund` (verify during build).

### 3c. Writes open to any portal user today (need a capability check in the service or a shared decorator)

`lifecycle.py:118` confirm, `:149` reject, `:172` ship/ready, `:294` deliver, `:320` collect+deliver, `:361` refuse, `:421` cancel; `ledger.py:174` record payment; `returns.py:129` create return; `returns_receive.py:147` receive; `tax_free.py:263,327` add / state; `pay_token.py:36` QR; `details.py:155` edit; `cancel_request.py:86` decline; `counter.py:207,261` sell; `counter_paypal.py:275,312` switch / renew QR; `fulfilment/services/shipping.py:85,141`; `fulfilment/services/labels.py:208,259,363`.

## 4. Invariants that must NOT become configurable

| rule | where | note |
|---|---|---|
| Only `record_verified_capture` writes PayPal money; no staff/owner types a PayPal payment | D0006; `ledger.StaffMethod`, `parse_method`; DB constraint `paypal <=> PayPal id <=> no author` | no capability may bypass |
| Option A is confirmed only by verified PayPal money; B needs the verified deposit | `transitions._confirm_money`, `_store_money` | `orders.confirm` never overrides |
| Delivery needs balance 0, no review flag; no ship/ready/deliver while flagged or overpaid | `transitions._balance_zero`, `_no_review`; `actions.py` | |
| No money action while a capture / refund is in flight | `_no_in_flight`, `actions.py`, `fire_has_payment_in_flight` | |
| Abort cancel only if nothing hit the ledger since | `_abort_allowed` | |
| Append-only ledger; corrections are reversal rows; refundable limits per capture | `ledger.py`, `refunds.refundable` | |
| Own-order ban (`forbid_own_order`, `_OWN_ORDER_GUARDED`, `counter.py:264`) applies to owner too | `_common.py:85` | must hold for every role; capabilities never lift it |
| Re-read under lock (`fresh_actor`), one-time form keys, `expected_*` stale checks | `_common.py:71`, `views_owner`, `formage` | |
| Money-risk alerts always reach someone | `alerts.money_risk` -> `alert_owners` | keep owners as recipients |
| Cost / profit never reaches a role without the cost capability: separate `owner_selectors`, `staff_order_view` has no cost columns | `selectors.py:403`, `views.py:433`, `returns/views.py:90`, `portal/views.py` | Staff system role must never be seeded with it; consider making it owner-only-grantable |

"Is owner" rules that are really money-safety rules: paid cancel, refunds / reversal / credit, clearing a review flag, abort cancel, classify / release unknown refund, cancel a flagged counter sale, non-default deposit outcome, switch to pay-later, grant Verified, link a customer (grants Verified, hence reauth). Recommendation for the plan: treat these as "sensitive" capabilities (grant by owner only, reauth required at use as today, and keep the existing reauth decorators on the views so a granted role also passes the password step).

Staff powers that look sensitive but are allowed today (parity must keep them): refuse a paid delivery (default deposit outcome applies), decline a cancel request on a paid order, record cash/card/bank payments, receive returns, buy / void labels, move a Tax Free record Issued -> Validated/Cancelled, see "To collect" totals on Home and Orders (but not on Customers).

## 5. Query budgets (portal pages in this area)

| test | budget |
|---|---|
| portal/tests/test_order_detail.py:164,166 | max 26 (staff, owner) |
| portal/tests/test_order_labels.py:420,427,432 | max 12, 25, 25 |
| portal/tests/test_orders_list.py:220,403 (also flat-count 371, 408) | max 12, 12 |
| portal/tests/test_home.py:93,95 | max 12, 12 |
| portal/tests/test_online_badge.py:157 | **exact 4** |
| portal/tests/test_counter_paypal_pages.py:312 | **exact 7** |
| portal/tests/test_counter_sale.py:273 | max 8 |
| portal/tests/test_deliveries.py:186 | max 10 |
| portal/tests/test_record_payment_page.py:83 | max 8 |
| portal/tests/test_customers_pages.py:119,154 | list count, detail max 10 |
| portal/tests/test_payments_portal.py:438-455 | 1 vs 5 rows equal |
| portal/tests/test_returns_pages.py:388, test_tax_free_pages.py:230 | captured counts |
| portal/tests/test_tax_free_pages.py:384 | exact 1 (selector) |
| orders/tests/test_returns_create.py:241,260 | exact 2; return_page 3 staff / 4 owner |
| orders/tests/test_portal_selectors.py:248,280,340 | max 8, 3, 14 |
| orders/tests/test_counter_paypal.py:506, test_owner_guards.py:169, test_customer_list.py:118,139 | exact 1, 1, 2, 3 |

## 6. Tests in this area

Role-literal lines from `part-tests.tsv`; the other columns are line counts of status asserts (403 / 302, not only staff) and `pytest.raises(PermissionDenied...)`.

Files: 68. Totals: role lines 119, 403 lines 54, 302 lines 37, PermissionDenied raises 56.

| file | role-literal lines | 403 | 302 | raises PermissionDenied |
|---|---|---|---|---|
| apps/fulfilment/tests/test_labels.py | 0 | 0 | 0 | 1 |
| apps/fulfilment/tests/test_shipping.py | 0 | 0 | 0 | 2 |
| apps/orders/tests/conftest.py | 3 | 0 | 0 | 0 |
| apps/orders/tests/svc.py | 2 | 0 | 0 | 0 |
| apps/orders/tests/test_actions_matrix.py | 26 | 0 | 0 | 0 |
| apps/orders/tests/test_cancel_expiry.py | 0 | 0 | 0 | 3 |
| apps/orders/tests/test_cancel_request_review.py | 0 | 0 | 0 | 1 |
| apps/orders/tests/test_checkout_keys.py | 1 | 0 | 0 | 0 |
| apps/orders/tests/test_counter_access.py | 0 | 0 | 0 | 2 |
| apps/orders/tests/test_counter_contact.py | 4 | 0 | 0 | 0 |
| apps/orders/tests/test_counter_paypal.py | 8 | 0 | 0 | 5 |
| apps/orders/tests/test_counter_paypal_races.py | 1 | 0 | 0 | 0 |
| apps/orders/tests/test_counter_total_and_customer.py | 1 | 0 | 0 | 0 |
| apps/orders/tests/test_customer_list.py | 2 | 0 | 0 | 0 |
| apps/orders/tests/test_delivery.py | 0 | 0 | 0 | 6 |
| apps/orders/tests/test_details_edit.py | 0 | 0 | 0 | 3 |
| apps/orders/tests/test_ledger.py | 0 | 0 | 0 | 5 |
| apps/orders/tests/test_owner_verified.py | 2 | 0 | 0 | 3 |
| apps/orders/tests/test_portal_selectors.py | 2 | 0 | 0 | 0 |
| apps/orders/tests/test_remove_verified.py | 0 | 0 | 0 | 2 |
| apps/orders/tests/test_return_guards.py | 4 | 0 | 0 | 0 |
| apps/orders/tests/test_returns_create.py | 0 | 0 | 0 | 2 |
| apps/orders/tests/test_returns_decide.py | 0 | 0 | 0 | 2 |
| apps/orders/tests/test_returns_receive.py | 0 | 0 | 0 | 2 |
| apps/orders/tests/test_returns_refund.py | 0 | 0 | 0 | 3 |
| apps/orders/tests/test_review_fixes.py | 0 | 0 | 0 | 3 |
| apps/orders/tests/test_selectors.py | 1 | 0 | 0 | 0 |
| apps/orders/tests/test_tax_free.py | 0 | 0 | 0 | 6 |
| apps/orders/tests/test_transitions.py | 28 | 0 | 0 | 0 |
| apps/payments/tests/test_counter_qr.py | 1 | 0 | 2 | 0 |
| apps/payments/tests/test_fix_round2_a.py | 1 | 0 | 0 | 0 |
| apps/payments/tests/test_gate.py | 1 | 0 | 0 | 1 |
| apps/payments/tests/test_inflight_bulk.py | 3 | 0 | 0 | 0 |
| apps/payments/tests/test_money_core_fixes.py | 1 | 0 | 0 | 1 |
| apps/payments/tests/test_pay_token.py | 0 | 0 | 0 | 1 |
| apps/payments/tests/test_privacy_erase.py | 3 | 1 | 0 | 0 |
| apps/payments/tests/test_privacy_export.py | 0 | 1 | 0 | 0 |
| apps/payments/tests/test_reconcile.py | 1 | 0 | 0 | 0 |
| apps/payments/tests/test_refund_form_keys.py | 1 | 0 | 0 | 0 |
| apps/payments/tests/test_refunds.py | 1 | 0 | 0 | 1 |
| apps/payments/tests/test_return_refunds.py | 0 | 0 | 0 | 1 |
| apps/payments/tests/test_summary_tasks.py | 1 | 0 | 0 | 0 |
| apps/payments/tests/test_sweep.py | 1 | 0 | 0 | 0 |
| apps/payments/tests/test_views.py | 0 | 2 | 0 | 0 |
| apps/payments/tests/test_webhooks.py | 1 | 1 | 0 | 0 |
| apps/portal/tests/test_counter_contact_pages.py | 0 | 1 | 0 | 0 |
| apps/portal/tests/test_counter_paypal_pages.py | 1 | 3 | 1 | 0 |
| apps/portal/tests/test_counter_sale.py | 4 | 5 | 1 | 0 |
| apps/portal/tests/test_customers_pages.py | 1 | 4 | 3 | 0 |
| apps/portal/tests/test_deliveries.py | 0 | 2 | 1 | 0 |
| apps/portal/tests/test_fx2_money.py | 0 | 1 | 2 | 0 |
| apps/portal/tests/test_fx2_orders.py | 0 | 0 | 2 | 0 |
| apps/portal/tests/test_home.py | 1 | 1 | 1 | 0 |
| apps/portal/tests/test_online_badge.py | 2 | 0 | 0 | 0 |
| apps/portal/tests/test_order_actions.py | 0 | 3 | 1 | 0 |
| apps/portal/tests/test_order_detail.py | 1 | 1 | 1 | 0 |
| apps/portal/tests/test_order_details_pages.py | 0 | 1 | 1 | 0 |
| apps/portal/tests/test_order_labels.py | 0 | 5 | 2 | 0 |
| apps/portal/tests/test_order_owner_actions.py | 0 | 3 | 4 | 0 |
| apps/portal/tests/test_orders_list.py | 0 | 1 | 1 | 0 |
| apps/portal/tests/test_payments_portal.py | 2 | 7 | 3 | 0 |
| apps/portal/tests/test_record_payment_page.py | 0 | 1 | 1 | 0 |
| apps/portal/tests/test_returns_pages.py | 4 | 5 | 5 | 0 |
| apps/portal/tests/test_returns_refund_pages.py | 0 | 0 | 2 | 0 |
| apps/portal/tests/test_tax_free_pages.py | 0 | 3 | 3 | 0 |
| tests/e2e/test_customers_activity_ui.py | 1 | 1 | 0 | 0 |
| tests/e2e/test_orders_ui.py | 0 | 1 | 0 | 0 |
| tests/e2e/test_returns_ui.py | 1 | 0 | 0 | 0 |

Fixtures: root `conftest.py:make_user(email, role)` uses `services.create_owner` / `create_staff`, else `User.objects.create_user(role='customer')`; `apps/orders/tests/conftest.py:11,16` define `owner` / `staff`. If both service functions keep assigning the system roles, these tests need no change.

## 7. Menu / notes for other scouts

- `portal/menu.py`: `payments-review` and `reports-tax-free` are OWNER_ONLY (payments.review, taxfree.report); orders, deliveries, returns, customers, counter-sale, record-payment are ALL. `reports-sales/dues/cash/stock/purchases` are ALL but still placeholders (plan-014); `reports-profit/rate-change` OWNER_ONLY. BRD 05 marks R5, R6, R9, R13 and cost figures owner only; `apps/portal/reports/` holds only `http.py`.
- Owner card link "Send a sorry coupon" (`portal:coupon_sorry`) is gated by the marketing view (other partition).
- BRD 04 section 4 does not list counter-sale customer linking, Verified, Tax Free or returns steps; the code is the authority for the parity test.
