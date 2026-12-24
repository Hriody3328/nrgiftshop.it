# Plan 022: Orders & sales list, manual confirm switch, order details edit, counter quick contact
Status: built 2026-12-24 (office PC): 4 slices + fix round 1; reviewer + security-auditor + ui-verifier done · Created: 2026-12-24
Requirement: owner 2026-12-24, in short:
- The orders list holds both online orders and counter sales, so its filters and cards must make the two clear. It keeps the list style it has now.
- An online order is confirmed only by a full online payment. A manual Confirm button exists only while a "Manual confirm" setting is on.
- Before an order ships, only the address, phone and note can be edited. Everything else is done by cancel or return.
- A counter sale may have no customer ("Walk-in customer"). Staff can optionally type a name, phone and email.

Owner decisions taken in the chat (2026-12-24):
1. List page proposal approved: tabs All · Online · Counter; cards that follow the tab; a channel badge per row; "Walk-in customer"; the payment method on counter rows.
2. Confirm: only a full online payment confirms (option A, existing `try_auto_confirm`). Settings gets a "Manual confirm (deposit / pay later)" switch. Off: no option B or C, no Confirm button anywhere.
3. After placement: before shipping, only the address, phone and delivery note can be edited, with a history. Items and money change only by cancel or return.
4. Counter sale customer: optional. When it is missing, the order shows "Walk-in customer". Optional quick contact fields (name / phone / email) for when there is a reason, such as a receipt by email, a later pickup or an invoice request.

## Goal and acceptance criteria
- AC1: the page is titled **Orders & sales**. A segmented control under the header offers **All · Online · Counter**; it is the existing `ch` parameter promoted out of the Filters panel. It keeps the search, the filters and the pager, and on Counter it hides the filters that mean nothing for a sale.
- AC2: the summary cards follow the tab and keep stock.css's size (the 2026-12-24 card sizing). The amount is placed as in `orders.css` `.o-stats .s-stat-sub`.
  - **All / Online:** To collect · New · Confirmed · Shipped (as now). The status tabs stay only on these.
  - **Counter:** Today (count + €) · This month (count + €) · Cash (€, this month) · Card (€, this month). A tap on Cash or Card filters the rows by that payment method.
- AC3: every row shows a channel badge: Online (globe icon), or Counter (store icon).
  - A counter row shows its payment method (Cash / Card terminal / Bank transfer).
  - A counter row shows the customer: the linked account's name, else the typed name, else **Walk-in customer**. Never "N/A" or an empty cell.
  - The same rows render on Home ("Latest orders") and on the customer page without change of meaning.
- AC4: `ShopSettings.manual_confirm_enabled` (default **True**, so nothing changes until the owner turns it off).
  - **Off:** options B and C are off (DB CHECK) and cannot be turned on. No Confirm action is offered anywhere: the action matrix, the detail header and the sticky bar.
  - **Off:** a direct POST `action=confirm` is refused by the service (`confirm_b` / `confirm_c` read the flag under the order lock). `switch_to_c` is refused too.
  - **Off:** option A orders still auto-confirm on full verified PayPal money (D0006 unchanged).
- AC5: turning the switch Off is refused while New B or C orders exist. The message gives their count and a link to the list filtered to them. No order is left waiting for a button that no longer exists.
- AC6: **Edit details** on an online order whose status is New or Confirmed (and Ready for pickup, phone only, see below).
  - Editable fields: `name`, `phone`, and the `addr_*` snapshot (recipient, street, CAP, city, province, phone, notes).
  - Never editable: `email`, the items, the money, `delivery_method`, `payment_option`. DB triggers already freeze most of these.
  - The CAP must still pass the delivery rules of the order's method: express needs the CAP in `express_caps`, and also in `cod_caps` for B/C. A standard order needs a valid Italian CAP.
  - Refused while a live carrier shipment or label exists: the label carries the old address, so void it first.
  - Pickup orders have no address: only name and phone, also in Ready for pickup.
- AC7: every edit writes one `OrderDetailChange` row per changed field (who, when, field, old → new) and one `OrderEvent` "details_edited" that holds field names only (the PII rule of `add_event`).
  - The order detail timeline shows "Details edited: Street, CAP". Owner and staff can expand it to see old → new.
  - A privacy erase blanks the old/new values of these rows.
- AC8: an edit carries a stale check: a fingerprint of the editable values as loaded. If someone else changed them, the answer is 409 and the form redraws with the fresh values. A double tap saves once.
- AC9: a counter sale takes optional quick contact fields `name`, `phone`, `email`.
  - Staff and owner can fill them.
  - Linking an existing customer account stays owner-only with a fresh password, as now.
  - With a linked customer the fields are filled from the account and cannot be edited on the sale.
  - The fields are stored on the store order at INSERT: the trigger blocks setting an email later.
  - The sale's done page and the order show the name.
- AC10: a store order with a typed email is reached by privacy export and erase like a guest order of that email. A store order without an email or user stays out of every subject search.
- AC11 (deferred, not built here): fixing a counter sale by void or return belongs to **plan-012 Returns** (ROADMAP M5). Until then a wrong sale is corrected by the owner's existing reverse payment and credit. This plan only shows a note on the counter order: "To undo this sale, use Returns (coming)".
- AC12: mobile first: 360 / 390 / 768 / 1280.
  - The segmented control and cards have no horizontal scroll, and taps are at least 44 px.
  - The edit form uses 16 px inputs. CSP is self-only: no inline script or style.
  - D0011: tabs, edit and save change the page in place, and the e2e test asserts `window.__spa`.

## Approach (and rejected alternative)
- **List:** reuse `ListQuery.channel`, which is already validated against `CHANNELS`.
  - `orders_list` picks the card set by channel.
  - New selector `counter_summary(qs, today, month_start)` in `apps/portal/orders/selectors.py`: counts and sums store orders. Cash and card are summed from `Payment` rows (kind payment minus reversals, method cash / card_terminal) of those orders, with one aggregate query.
  - Row payment method: a `Subquery` annotation (the first payment row's method) in `portal_selectors.order_list`, for store orders only. No N+1. `test_query_count_same_for_5_and_50` must stay green.
  - Customer name: `order.name or user.full_name or user.email`, then the walk-in text. `user` is joined with `select_related`.
  - New filter value `pm` (payment method, store only) in `ListQuery`, validated against `("cash", "card_terminal", "bank_transfer")`.
- **Manual confirm:** one new boolean on `ShopSettings`, plus a DB CHECK `manual_confirm_enabled OR (NOT option_b_enabled AND NOT option_c_enabled)`.
  - `update_payments` gets the switch and the AC5 guard, which counts New B/C orders under the settings lock.
  - `lifecycle._confirm` and `switch_to_c` read the flag after `lock_order`: refused with `TransitionRefused`.
  - `actions.available_actions` hides CONFIRM and SWITCH_TO_C when the flag is off. The flag goes through `ActionState`, so the matrix stays pure.
  - The payments page shows the switch above B/C. B and C are disabled while the switch is off.
  - *Rejected:* deriving the switch from "B or C on". The owner asked for an explicit switch, and two meanings in one checkbox confuse the history.
- **Details edit:** service `apps/orders/services/details.py::edit_details(order, *, actor, values, loaded_fp)`.
  - Order of work: lock the order, then `fresh_actor`, then forbid own order, then the status and shipment checks, then the fingerprint check, then `_clean`. The address cleaning reuses `placement._check_address`.
  - Then the CAP rule from `rules.delivery_reason` / `shipping_fee_for`'s express check.
  - Then the save, then the change rows, `add_event`, and `log` (field names only).
  - The fulfilment shipment check is a hook (`orders.hooks.fire_details_edit_check`) registered by fulfilment, so orders stays below fulfilment. The architecture rules keep that import direction one-way (lint-imports).
  - New model `OrderDetailChange(order FK PROTECT, field, old, new, user, at)`, append-only like `OrderEvent`, except that the privacy erase may blank `old`/`new`. The trigger allows only that UPDATE.
  - *Rejected:* putting old/new into `OrderEvent.data`, because it breaks the "no PII in events" rule and the erase would have to rewrite events.
- **Counter quick contact:** `CounterContact(name, phone, email)`, optional, passed to `place_counter_sale` and written in the same `Order.objects.create`.
  - Email is validated and lower-cased. A linked customer overrides the typed values. The quote and price are unaffected.
  - `privacy.subject_orders` adds `Q(channel=STORE, user__isnull=True, email=<subject email>)`. Export already lists name / phone / email per order.

## Work packages (non-overlapping files)
- **WP1 data (backend):**
  - `apps/shop/models.py`: field + CHECK. `apps/orders/models.py`: `OrderDetailChange`.
  - Migrations `shop 00xx_manual_confirm` and `orders 00xx_detail_change`. The second includes the append-only trigger with the erase exception.
- **WP2 manual confirm (backend):**
  - `apps/shop/services/settings.py` (`PaymentsInput`, `_clean_payments`, `update_payments` + AC5 guard).
  - `apps/orders/services/lifecycle.py` (`_confirm`, `switch_to_c`), `apps/orders/actions.py` (+ `ActionState.manual_confirm`), `apps/orders/transitions.py` (`receive_deposit` alert text only when the flag is on).
  - Tests: `apps/orders/tests/test_manual_confirm.py`, `apps/shop/tests/test_services_settings.py` (additions).
- **WP3 manual confirm (portal):**
  - `apps/portal/shopsettings/forms.py` (`PaymentsForm`), `apps/portal/shopsettings/history.py` (label), `templates/portal/settings/payments.html`.
  - `apps/portal/orders/present.py` (no confirm when off), `apps/notify/shop_alerts.py` (label).
  - Tests: `apps/portal/tests/test_settings_pages.py` (additions).
- **WP4 details edit (backend):**
  - `apps/orders/services/details.py` (new), `apps/orders/hooks.py` (`details_edit_check`), `apps/fulfilment/hooks.py` + `apps.py` (register).
  - `apps/orders/privacy.py`: erase blanks the change rows, and also `addr_cap` / `addr_province`, which the erase misses today.
  - Tests: `apps/orders/tests/test_details_edit.py`.
- **WP5 details edit (portal):**
  - `apps/portal/orders/views_details.py` (new: GET form, POST save, 409 redraw), `forms.py` (`DetailsForm(StampedForm)`-style with the fingerprint), `urls.py` (`orders/<number>/details/`).
  - `templates/portal/orders/details.html` (new), `_customer.html` (Edit link when allowed), `_timeline.html` ("Details edited", old → new for staff and owner).
  - `texts.py`, `apps/portal/activity/labels.py`.
  - Tests: `apps/portal/tests/test_order_details_pages.py`.
- **WP6 list (portal):**
  - `apps/orders/portal_selectors.py` (payment method annotation, `pm` filter), `apps/portal/orders/selectors.py` (`counter_summary`), `apps/portal/orders/forms.py` (`pm`), `views.py` (tabs by channel, card sets, title).
  - `present.py` (`channel`, `pay_method`, `customer_label`), `templates/portal/orders/list.html`, `_rows.html`, `static/portal/css/orders.css` (segmented control, badges).
  - Menu label "Orders & sales" in `apps/portal/menu.py`.
  - Tests: `apps/portal/tests/test_orders_list.py` (additions), e2e `tests/e2e/test_orders_ui.py` (tabs, no reload).
- **WP7 counter contact:**
  - `apps/orders/services/counter.py` (`CounterContact`), `apps/portal/sales/forms.py`, `views_counter.py`, `templates/portal/counter/sale.html` / `_quote.html` / `done.html`, `apps/orders/privacy.py` (`subject_orders`).
  - Tests: `apps/orders/tests/test_counter_contact.py`, `apps/portal/tests/test_counter_pages.py` (additions).
- **WP8 i18n + docs:** Italian strings (portal is English-only per D0012, storefront untouched); `docs/BRD` note; `.x` state.

Order: WP1 → (WP2, WP4, WP7 in parallel: no file overlap except `privacy.py`, which WP4 owns, with WP7's one-line Q added by WP4) → WP3, WP5, WP6 → WP8.

## Data / migrations
- `shop.ShopSettings.manual_confirm_enabled BooleanField(default=True)`.
  - CHECK `shop_manual_confirm_options`: `manual_confirm_enabled OR (NOT option_b_enabled AND NOT option_c_enabled)`.
  - Default True keeps today's rows valid.
- `orders.OrderDetailChange`:
  - `order` FK PROTECT, `field` CharField(30) with CHECK in the editable set, `old` CharField(300), `new` CharField(300), `user` FK PROTECT null, `at`.
  - Index (order, at).
  - Trigger: DELETE refused; UPDATE allowed only when it changes nothing but `old` / `new` to '' (the erase).
- No change to the Order trigger: name, phone and `addr_*` are already updatable, and the email stays frozen.

## API contract
No JSON API. Portal routes:
- `GET/POST /portal/orders/<number>/details/`: staff and owner, online orders only.
- `GET /portal/orders/?ch=store&pm=cash`.

## UI (pages, states)
**List, phone 360:**
- Header "Orders & sales" + Counter sale button.
- Segmented control All | Online | Counter: full width, 44 px.
- Cards: stock size, 3 per row.
- Search + Filters. On Counter, the Filters panel shows only the payment method and the search.
- Rows: phone cards with a badge top-left.

**List, 1280:** same order. The cards sit in one row.

**Details edit:**
- Phone: one column, sticky Save bar.
- States:
  - not allowed: shipped / delivered / store / live label, so a redirect to the detail with a message;
  - 422 field errors;
  - 409 stale;
  - success: back to the detail, with "Details saved".

**Payments settings:**
- The switch with help text ("Off: an order is confirmed only when the full online payment arrives").
- B/C disabled under it while it is off.
- The AC5 refusal shows the count + link.

**Counter sale:**
- A "Customer (optional)" card for everyone: name / phone / email.
- The owner also sees "Link a customer account".
- The done page shows the name or "Walk-in customer".

## Risks
- **Turning manual confirm off with live B/C orders:** blocked by AC5. Race: the guard counts under the settings lock, and placement reads the settings snapshot. A B/C order placed in the same instant could slip in.
  - Mitigation: `place_order` re-reads `option_*_enabled` under the same settings row lock it already takes (verify in review), and `_confirm` still refuses when off. Such an order then expires normally, or is flagged when money is on it (`expired_with_money`).
- **CAP edit moving an express order out of its zone:** refused by AC6.
- **Store orders with a typed email entering the customer list or guest matching:**
  - Check `customer_list_selectors` and `linking.py`: a store email must NOT auto-link orders to an account at sign-up unless the owner decides so.
  - Default: exclude store orders from auto-linking (Q3).
- **PII in logs:** only field names in `OrderEvent` / `ActivityLog`; values live only in `OrderDetailChange`, and the erase blanks them.
- **Query count on the list:** one subquery annotation and one aggregate; covered by the existing query-count test.

## Open questions (defaults in bold, used if the owner does not answer)
- Q1: turning manual confirm off while New B/C orders exist: **refuse until they are confirmed, cancelled or expired**, or let them finish under the old rule?
- Q2: Ready-for-pickup orders: **phone and name still editable**?
- Q3: a counter sale email typed by staff: **never auto-links** to a customer account that signs up later with that email?
- Q4: counter "Cash / Card" cards: **this month**, or today?

## Verification (exact commands, UI checks)
- `uv run --with pytest-xdist pytest apps -n 6 -p no:randomly` (all green, except the known `.env.example` owner item).
- `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run python manage.py makemigrations --check --dry-run`.
- e2e, serial, on the e2e server 8010:
  ```
  E2E_BASE_URL=http://127.0.0.1:8010 uv run pytest tests/e2e/test_orders_ui.py tests/e2e/test_spa_nav.py tests/e2e/test_settings_ui.py tests/e2e/test_mobile_layout.py -m mobile -p no:randomly
  ```
- ui-verifier at 360 / 390 / 768 / 1280: the list tabs and cards, the details edit, the payments switch and the counter contact card. Check no horizontal scroll, taps ≥ 44 px and no console errors.
- **Independent adversarial review (architect)** before this plan is called final: it touches orders, payments and the confirm gate (CLAUDE.md §6).

## Review 1 (independent adversarial review, architect agent, 2026-12-24)
The review found 2 blockers, 6 major and 7 minor findings. Blockers 1 and 2 and finding 5 were re-checked in the code by the orchestrator:
- `.importlinter` puts `apps.shop` below `apps.orders`.
- `placement.py:375` reads `get_settings()` without a lock.
- `access.resend_link` looks orders up by number only.

Every fix below is now part of the plan and overrides the sections above where they differ.

**R1-1 (blocker, lint-imports).** The AC5 guard cannot live in shop: shop may not import orders.
- Add a shop hook in `apps/shop/hooks.py`: `register_payments_guard(fn)` / `fire_payments_guard(new_values)`.
- `apps/orders/apps.py` `ready()` registers the handler. It counts the blocking orders and raises `ValidationFailed` with the count.
- `update_payments` calls the hook after `lock_settings` and before the save.
- Both files join WP2.

**R1-2 (blocker, race).** `place_order` reads the settings without a lock, so a B/C order can commit right after the owner turns manual confirm off.
- New `apps/shop/services/locks.py::share_settings()`: `SELECT 1 FROM shop_shopsettings WHERE id=1 FOR SHARE`.
- `place_order` calls it for option B/C, after the step-0 advisory locks and before `build_context`.
- FOR SHARE conflicts with `lock_settings`' FOR UPDATE. Under READ COMMITTED the guard's count then sees the committed order.
- Global order: advisory locks, then settings, then the Order insert, then stock. No path locks Order and then ShopSettings. Write this into the lock-order docstrings of `placement.py` and `_common.py`.
- Add a two-connection concurrency test.

**R1-3 (major).** `abort_cancel` (CANCELLING → NEW) can bring a B/C order back to New with the switch off.
- The guard counts `payment_option in (B, C)` AND (`status=new` OR (`status=cancelling` AND `previous_status=new`)).
- `abort_cancel` refuses the target NEW for B/C while the switch is off.

**R1-4 (major).** `ActionState` is built in five places:
- `portal_selectors.py:278,397`, `portal/orders/views_actions.py:235`, `portal/orders/views_owner.py:155` and `portal/sales/views_deliveries.py:89`.
- `manual_confirm` becomes a REQUIRED keyword of `action_state(...)`, with no default, so mypy finds every caller.
- Add rows to `apps/orders/tests/test_actions_matrix.py`.

**R1-5 (major, privacy).** `access.resend_link` / `rotate_token` would mail a guest link for a store order once it carries an email.
- Add `channel=ONLINE` to the lookups.
- Test: a store order with an email gets no link.
- Joins WP7.

**R1-6 (major, fraud).** An address change can redirect a paid parcel, and nobody tells the customer.
- `edit_details` queues a customer mail to the frozen `order.email`: "Your delivery details were changed". It gives field names only, and its dedupe key is per event.
- If `paid > 0` it also calls `alert_owners`.
- New owner question Q5: should staff be allowed to change the address of a paid order, or only the owner?

**R1-7 (major, money).** The counter cards must be net money.
- Today € and This month € are Σ `SIGNED_AMOUNT` of the store orders' payments, so refunds, reversals and reinstatements count.
- Cash and Card are the same sum, by method.
- The cards are computed over channel + search WITHOUT the `pm` filter, so one card does not show 0 while the other is selected.

**R1-8 (major).** The customer page builds rows through `customer_list_selectors.customer_orders`, which has no annotations.
- One shared helper `annotate_list_extras(qs)` adds `select_related("user")` and the payment method: `Subquery(Payment.filter(order_id=OuterRef("pk"), kind="payment").order_by("id").values("method")[:1])`.
- `order_list` and `customer_orders` both use it. `list_row` reads with `getattr(..., "")` defaults.
- Extend the query-count tests (`test_query_count_same_for_5_and_50`, `test_query_cap`) with store orders, linked users and `?ch=store`.

**R1-9 (minor).** Files overlap between WPs. `present.py` is owned by WP6 only; WP3's change there is done inside WP6. `apps/portal/orders/forms.py` is owned by WP6; WP5's `DetailsForm` goes in a new `apps/portal/orders/forms_details.py`. Order: WP3 → WP6.

**R1-10 (minor).** `place_counter_sale` calls `lock_placement_keys(emails=[typed_email])` before the key lookup when an email is typed. That serialises it with a privacy erase of that email.

**R1-11 (minor, privacy).**
- The staff help text says the typed email links this sale to that person's data rights: export, and an erase blocked during the return window.
- `export()` includes the `OrderDetailChange` rows (old → new).

**R1-12 (minor).** The stale stamp becomes `details_version`, the count of change rows for the order. If the submitted values already equal the stored ones, the answer is the same success with nothing written, so a double tap never gets a 409.

**R1-13 (minor).** AC6 is made consistent:
- Ready for pickup allows **name and phone**.
- The CAP / zone check runs only when `addr_cap` changes, with the current `settings_snapshot()`. A phone-only edit is never refused because the owner trimmed `express_caps` later.

**R1-14 (minor).** The fulfilment hook refuses ANY non-voided shipment, including `label_pending` and `problem`. `create_label` snapshots the address under the Order lock, so it serialises with `edit_details`.

**R1-15 (minor).**
- New list filter key `bc_new` (New or cancelling-from-New B/C orders) for the AC5 link.
- `_clean_payments` gives a field error for "manual off + B or C on", so the DB CHECK never surfaces as a 500. Disabled checkboxes are not posted, so the form forces B/C off when the switch is off.
- `switch_to_c` checks `option_c_enabled` too. That gap existed before this plan.

Verified fine by the review (no change):
- The Order trigger lets `name` / `phone` / `addr_*` change and freezes the email: set it at INSERT only.
- `linking.py` auto-links only `channel=online`, so Q3's default needs no code.
- Store orders send no customer mail.
- `counter_quote` takes `CustomerRef` only from a linked account. A typed email must never enter it, or personal coupons could be abused.
- PayPal uses `NO_SHIPPING`.
- D0006 is untouched.
- The fulfilment → orders hook direction is allowed by the import contract.
- The append-only trigger with an erase exception fits `orders_append_only`.
- The `addr_cap` / `addr_province` erase gap is real (fixed in WP4).

Open questions after Review 1: Q1–Q4 above, plus **Q5: should staff be allowed to change the address of a paid order? (default: owner only once money is on the order)**.

Status after Review 1: planned, review fixes written in.

## Owner answers (2026-12-24)
The owner accepted every default ("sob mene nilam, Q1 theke Q5"):
- **Q1:** turning manual confirm off is refused while New (or cancelling-from-New) B/C orders exist.
- **Q2:** Ready-for-pickup orders: name and phone stay editable.
- **Q3:** a counter email typed by staff never auto-links to an account.
- **Q4:** the counter Cash / Card cards show this month.
- **Q5:** once money is on an order, only the owner may change its address. Staff may still change the phone / name / note.

Status: **final, ready to build when the owner says "build"**.

## Fix round 1
- The privacy erase keeps `addr_cap` and `addr_province` again (plan-007 Q2, data-model): the earlier change that blanked them was reverted. The erase still blanks the `OrderDetailChange` old / new values.
- An unchanged field never counts as edited: the stored value is normalised like the submitted one (whitespace, upper-case province) before the compare, and untouched fields are not rewritten. Province and CAP are normalised with `normalize_province` / `normalize_cap`.
- A counter (store) order detail shows "To undo this sale, use Returns (coming)." (AC11).
- With a linked customer the counter "Customer (optional)" card renders read-only (no inputs), also after the live quote swap.
- The done page and the order detail customer card use the same name fallback as the list: name, account name, account email, order email, "Walk-in customer".
- The "Waiting for manual confirm" (`bc_new`) chip is in the Filters panel.
- Privacy: an unlinked counter sale found only by a typed email exports number, date, total and items only, and does not block an erase. A typed counter email that belongs to a staff or owner account is refused ("Use the customer's own email.").
