# plan-027 scout: partition S4 (marketing + content) and test / parity-harness input

Read-only scan, 2026-12-28. Paths are repo-relative. The 195 portal routes are listed in the appendix.

## A1. Coverage of part-S4.tsv (every line)

Abbreviations: VB=`apps/portal/content/views_banner_actions.py`, etc.

### Services and selectors
| file | block | lines | n | what it decides |
|---|---|---|---|---|
| apps/content/selectors.py | active_owners | 19 | 1 | recipients of the contact mail when the shop email is blank = active `role=OWNER` users (not a permission check) |
| apps/content/services/_common.py | import | 7 | 1 | imports `is_owner` |
| apps/content/services/_common.py | require_owner | 12,19 | 2 | re-read actor from DB; SYSTEM passes; else `NotOwner` |
| apps/content/services/banners.py | create_banner | 286,294 | 2 | owner gate (before input checks, again inside tx) |
| " | update_banner | 322,328 | 2 | same |
| " | publish_banner | 363,365 | 2 | same |
| " | end_banner | 395,397 | 2 | same |
| " | unpublish_banner | 412,414 | 2 | same |
| " | duplicate_banner | 433,437 | 2 | same |
| " | delete_banner | 473,475 | 2 | same |
| apps/content/services/pages.py | create_custom_page | 250,252 | 2 | same |
| " | save_draft | 282,284 | 2 | same |
| " | load_starter | 336,338 | 2 | same |
| " | publish_page | 364,366 | 2 | same |
| " | withdraw_version | 421,423 | 2 | same |
| " | restore_version | 442,444 | 2 | same |
| " | delete_custom_page | 462,464 | 2 | same |
| " | upload_page_image | 477,496 | 2 | same |
| apps/marketing/services/_common.py | import | 8 | 1 | imports `is_owner` |
| apps/marketing/services/_common.py | require_owner | 15,22 | 2 | as content, raises `PermissionDeniedError("... is for the owner only.")` |
| apps/marketing/services/coupons.py | create_coupon / update_coupon / _set_status / end_now | 292,324,370,395 | 4 | owner gate (`_set_status` = pause and resume) |
| apps/marketing/services/offers.py | create_offer / update_offer / end_now / delete_offer | 415,420,492,497,600,602,624,626 | 8 | owner gate, twice each |
| apps/marketing/services/personal.py | create_personal_coupon / send_sorry_coupon | 56,74,130 | 3 | owner gate; `send_sorry_coupon` calls `create_personal_coupon`, so both checks must accept the same grant |

Services/selectors: **52 lines**.

### Portal views
| file | functions : lines | n | decides |
|---|---|---|---|
| content/views_banner_actions.py | banner_publish 79, banner_end 133, banner_unpublish 139, banner_delete 147, banner_duplicate 156 | 5 | `require_role(OWNER)` |
| content/views_banner_preview.py | banner_preview 129 | 1 | owner |
| content/views_banners.py | banner_list_page 143, banner_new 263, banner_edit 295 | 3 | owner |
| content/views_page_actions.py | page_publish 157, page_history 213, page_version 268, page_version_restore 275, page_version_withdraw 327, page_delete 348 | 6 | owner |
| content/views_page_images.py | page_image_upload 22 | 1 | owner |
| content/views_page_preview.py | page_preview 80 | 1 | owner |
| content/views_pages.py | page_list 126, page_new 268, page_edit 291, page_starter 323 | 4 | owner |
| marketing/views.py | docstring 4 | 1 | comment only (documents require_role outermost) |
| marketing/views.py | coupons_list 117,121,142 | 3 | owner+staff; `owner` flag masks codes, shows actions |
| marketing/views.py | coupons_per_page_pref 162 | 1 | owner+staff |
| marketing/views.py | coupon_detail 176,180,198 | 3 | owner+staff; `owner` flag = emails, code, buttons |
| marketing/views.py | coupon_new 351, coupon_edit 383, coupon_pause 445, coupon_end 451, coupon_resume 472 | 5 | owner |
| marketing/views_offer_preview.py | offer_preview 146, offer_products 159, offer_product_lines 192, offer_category_lines 204 | 4 | owner |
| marketing/views_offers.py | offers_list 98, offers_per_page_pref 140, offer_detail 175+178, offer_new 313, offer_edit 362, offer_end 457, offer_delete 466 | 8 | owner; 178 = margin flag |
| marketing/views_preview.py | coupon_preview 65, coupon_generate_code 82, coupon_products 90 | 3 | owner |
| marketing/views_sorry.py | docstring 2 (comment), coupon_sorry 53 | 2 | owner |

Views: **51 lines**.

### Templates
| file | lines | n | decides (`is_owner` context variable) |
|---|---|---|---|
| templates/portal/coupons/_rows.html | 7 (comment), 27 | 2 | row "..." menu (edit/duplicate/pause/resume/end) |
| templates/portal/coupons/detail.html | 10, 41, 44 | 3 | Edit button; recipient emails vs count; Duplicate |
| templates/portal/coupons/list.html | 9, 38, 54 | 3 | New button; `has-menu` column; empty-state text |

Total: 52 + 51 + 8 = 111. **Coverage: 111 of 111**; no unexplained line (views.py:4 and views_sorry.py:2 are docstrings, _rows.html:7 a template comment).

## A2. Per view / service: roles today, protected thing, sensitivity, proposed capability

Order of guards everywhere (keep it for parity): `require_role` outermost (anonymous 302 login, wrong role 403, before method check 405 and before password), then `reauthentication_required()` where listed, then method decorator. `_has_role` also needs `is_active`.

| view (url name) | today | reauth | protects | sensitivity | capability |
|---|---|---|---|---|---|
| coupons_list (coupons) | owner, staff | - | list, "discount given" total; personal codes masked for staff | medium | coupons.view |
| coupons_per_page_pref | owner, staff | - | own preference | low | coupons.view |
| coupon_detail | owner, staff | - | detail; recipient count only for staff | medium | coupons.view |
| (flag) unmasked personal code + recipient emails | owner | - | PII / usable codes | high | coupons.view_personal |
| coupon_new, coupon_edit | owner | yes | discount creation (money) | high | coupons.manage |
| coupon_resume | owner | yes | re-activate discount | high | coupons.manage |
| coupon_pause, coupon_end | owner | - | stop discount | high | coupons.manage |
| coupon_preview, coupon_generate_code, coupon_products | owner | - | form helpers, no writes | low | coupons.manage |
| coupon_sorry | owner | yes | creates + mails a coupon | high | coupons.sorry (default: owner; can be folded into coupons.manage) |
| offers_list, offers_per_page_pref, offer_detail | owner | - | offer data | medium | offers.view |
| (flag) margin in offer_detail | owner | - | cost / profit | high | offers.view_margin (or one global cost/profit cap shared with stock/orders partitions) |
| offer_new, offer_edit | owner | yes | prices | high | offers.manage |
| offer_end, offer_delete | owner | - | prices | high | offers.manage |
| offer_preview, offer_products, offer_product_lines, offer_category_lines | owner | - | form helpers (show price + free stock) | low | offers.manage |
| banner_list_page, banner_new, banner_edit, banner_publish/end/unpublish/delete/duplicate, banner_preview | owner | - | public home page | medium-high | banners.manage |
| page_list, page_new, page_edit, page_starter, page_publish, page_history, page_version(+restore/withdraw), page_delete, page_image_upload, page_preview | owner | - | public and LEGAL texts, image upload | high | pages.manage (optional split pages.publish) |

| service function | gate today | capability |
|---|---|---|
| coupons.create_coupon / update_coupon / pause / resume (_set_status) / end_now | owner or SYSTEM | coupons.manage |
| personal.create_personal_coupon / send_sorry_coupon | owner or SYSTEM | coupons.sorry (create_personal_coupon is also meant for future jobs as SYSTEM) |
| offers.create_offer / update_offer / end_now / delete_offer | owner or SYSTEM | offers.manage |
| banners.* (7 writes) | owner or SYSTEM | banners.manage |
| pages.* (8 writes incl. upload_page_image) | owner or SYSTEM | pages.manage |
| offers.duplicate_input, coupons.generate_code, all selectors | no gate (the view is the gate) | - |
| content.selectors.active_owners (contact.py:91) | owner recipients | keep "system Owner role" (do NOT make it a capability without a decision) |

Menu (apps/portal/menu.py, not in S4 tsv): banners/pages/offers/new-offer/new-coupon OWNER_ONLY -> banners.manage / pages.manage / offers.view / offers.manage / coupons.manage; coupons ALL -> coupons.view.

## A3. Hidden role logic (role turned into a variable / selector argument)

| origin | consumers |
|---|---|
| marketing/views.py:121 `owner = present.is_owner(request)` | :130 `_row(c, now, owner)` -> :90 `sel.code_for_viewer(owner=)` (marketing/selectors.py:230-232), :104-106 can_pause/can_resume/can_end; :142 context is_owner -> list.html 9,38,54 and _rows.html 27 (included by list) |
| views.py:180 `owner` | :181 `coupon_detail(include_emails=owner)` (selectors.py:153-176), :189 code_for_viewer, :198 context -> detail.html 10,41,44 |
| views.py:358, :387 `include_emails=True` hard-coded | safe only because coupon_new/edit are owner-only. If coupons.manage is granted without coupons.view_personal, emails leak through the form |
| views_offers.py:178 `owner` | :179 `offer_detail(include_margin=owner)` (offer_selectors.py:327-383) -> `_groups` :161,166 -> templates/portal/offers/detail.html:27,41,50,53 gate on `d.margin is not None` (no `is_owner` in the template) |
| apps/portal/orders/views.py:425-427 `order_code_for_viewer(owner=role == Role.OWNER)` | order detail coupon code (marketing/selectors.py:235-241) |
| orders/views.py:435 `tax_free_present.card(owner=...)`, :437-441 owner branch | `sorry_ok` (:81-87) -> templates/portal/orders/_owner.html:32 link to coupon_sorry: the link is gated by the whole owner block, not by a coupon check |
| apps/portal/orders/reports.py:103 `receipt_data(..., owner=)` | code masked on receipt HTML / doc / PDF / XLSX (views_reports) |
| apps/portal/sales/views_counter.py:127-128 `_is_owner`, :341 | "sell again" drops a personal code for staff |
| templates/portal/products/edit.html:37 `{% if is_owner %}` | link to offer_detail (catalogue views/products.py:282 sets on_offer for all) -> offers.view |
| menu.py:125-143, 240-243; templatetags/portal_tags.py:26-70 | role -> groups_for/quick_add_for/bottom_bar_for, `is_owner` in nav context |
| apps/notify/selectors.py:23, shop_alerts.py:63, services.py:228,253; private_media.py:21-27 (`"owner","staff"` literals) | recipients / access, outside S4 but same pattern |

Note (existing behaviour, do not change in plan-027): coupon_list searches `code__icontains` (selectors.py:69), so staff can find a personal coupon by typing its code although it is shown masked.

## B4. How tests create portal users

Root factory `conftest.py`: `make_user(email, role="staff", password="pw-Str0ng!pass")`: "owner" -> `accounts.services.create_owner(..., force=True)`; "staff" -> `create_staff`; anything else -> `User.objects.create_user(role="customer")`. NOTE the default is staff.

| file | role fixtures / helpers |
|---|---|
| apps/accounts/tests/conftest.py | owner(15), owner2(20) owner; staff(25); customer |
| apps/catalogue, marketing, orders, shop, stock tests/conftest.py | owner, staff (+ customer / *_client in some) via make_user |
| apps/notify/tests/conftest.py | linked_user(make_user) staff |
| apps/portal/tests/catalogue_fixtures.py | owner(39), staff(44), customer, owner_client, staff_client, make_product (uses owner) |
| apps/portal/tests/stock_fixtures.py | owner(24), staff(33), staff2(42), customer, *_client (re-exported by orders_fixtures.py) |
| apps/portal/tests/orders_fixtures.py | reauth(client), stale(client); re-exports the stock ones |
| local helpers | reauth() again in test_money_panel_manual:47, test_payments_portal:50, test_settings_pages:68, test_users_pages:47; login(client, make_user, role) in test_portal.py |
| apps/orders/tests/svc.py | make_customer(verified, registered) (creates/uses an owner); confirmed_c(owner, staff, ...) |
| helpers taking an actor | marketing/tests/offer_helpers.make_offer(owner,...), content/tests/banner_helpers.make_banner/make_live(actor), page_helpers.make_custom/publish/draft(actor), stock/tests/purchase_helpers.receive(actor), return_helpers(owner), orders/tests/return_helpers(owner, staff) |
| tests/e2e | conftest owner_credentials (E2E_OWNER_*, created by `create_owner`), make_page = owner; ops_seed.py creates staff (:81, :181, :345); test_returns_ui.py:58 and test_stock_ui.py:161 create_staff; page/offer/banner seeds use `User.objects.filter(role=Role.OWNER)` (also offer_seed:163, ops_seed:266) |

Size (AST scan; counts test functions, not parametrized items): 5540 test functions in the repo; **3231 in 269 files use a role directly** (role fixture argument, role literal, create_owner/staff, or a tsv line); **4044 in 301 files** including indirect fixture chains (make_product -> owner etc.). part-tests.tsv: 482 lines / 125 files (111 of them test_*.py); heaviest test_users_pages 43, test_team_services 35, test_transitions 28, test_actions_matrix 26. Keeping `make_user(role=...)`, `User.role` semantics and `actors.is_owner` working avoids editing them.

Tests that pin the current design and WILL break if names change:
- `MenuItem.roles` / `menu.OWNER_ONLY` / `menu.ALL`: test_portal.py:61,85; test_coupon_pages.py:625-626; test_offer_pages.py:131-133; test_adjustment_pages.py:81; test_damaged_pages.py:79.
- `menu.groups_for(role)` / `bottom_bar_for("staff")` take a role string: test_payments_portal.py:158, test_home.py:106.
- tests/test_actors.py pins `is_owner` / `is_portal_user` and their re-export identity.
- **Data-migration risk**: many `transaction=True` tests (about 45 files, e.g. all race tests, migration tests) flush seeded rows (see the comment on `shop_ready`). If Owner/Staff become DB rows seeded by migration and capability checks read them, these tests (and `make_user`) must get-or-create the system roles, or system roles must be resolved from code, not from rows.

## B5. Enumerating every portal URL

No complete list exists today. Partial ones: test_placeholder_routes.ROUTES (36 orders/sales/returns routes, anon + customer), test_catalogue_permissions.ROUTES (33 name/method rows, 4 roles: the best template), test_catalogue_taxonomy.ROUTES, test_banner_pages/test_page_pages `test_every_route_is_owner_only` (GET+POST), test_portal SECTION_ITEMS (catch-all per menu item), orders/checks.PORTAL_ROUTES (5). e2e test_mobile_layout lists pages for the owner only; test_spa_nav clicks 5 menu links.

Method: walk `django.urls.get_resolver().url_patterns` recursively and keep patterns starting with `portal/` (run with `DJANGO_SETTINGS_MODULE=config.settings.test`). Result: **195 routes** (portal urls, includes notify `portal/telegram/` x3, `portal/media/<path>`, the catch-all `<slug>/`, and one `re_path` customers/<id>/verified/(grant|revoke)). The harness should build each URL from a table {url name -> kwargs from a seeded `objs`} and **fail when a resolver name is missing from the table** (so new routes cannot slip in).

Parameters (route counts): number 40, product_id 19, supplier_id 10, page_id 8, variant_id 6, user_id 6, purchase_id 6, banner_id 6, coupon_id 5, offer_id 4, kind 4, term_id 3, option_id 3, action 3, image_id 2, payment_id 2, return_id 2, part_id 2, value_id 1, refund_id 1, lot_id 1, category_id 1, section 1, path 1, slug 1.

Objects needed (all have existing factories): product with image + option + variants (test_catalogue_permissions `objs`); category/occasion term (catalogue fixtures); supplier, purchase (draft and confirmed), purchase payment, supplier payment, refund, purchase return (stock/tests purchase_helpers, return_helpers); damaged lot; orders: C new, confirmed, counter sale, PayPal counter sale, delivered (orders/tests/svc + return_helpers); customer return + return refund part; customer user (for customers/<user_id>) AND a staff user (for users/<user_id>: same kwarg name, different object); coupon (make_coupon) ; offer (offer_helpers.make_offer); banner (banner_helpers.row); custom page + version 1 (page_helpers); a file in private storage for portal/media.

`number` has three meanings (order NR-, return RES-, `<str:number>` in payments/orders). `action` differs: owner order actions (converters.OWNER_ACTIONS, 7 values: record each), damaged `<slug:action>`, verified grant|revoke. `kind` = taxonomy kind string; `section` = shop|shipping|payments; `slug` = every menu key without a literal path (menu.all_items) plus one unknown.

Matrix: anonymous / customer / staff / owner (also inactive staff) x GET / POST. Record status AND redirect target class (login vs reauthenticate vs other), because `force_login` owner on reauth views gives 302 to reauthenticate; record both with and without `reauth(client)`. Also record the menu HTML hrefs per role and the masked/unmasked content flags (status codes alone will not catch A3: codes, emails, margin, cost columns).

Tricky URLs:
- POST mutates state (delete, void, pause, deactivate user, settings): isolate per request with `transaction.savepoint()` / rollback, or one parametrized test per cell. Empty POST gives 400/405/422 for allowed roles, which is fine as a recorded value.
- logged-in session may be changed by POSTs (re-auth replay state, messages): use a fresh Client per request.
- downloads: *.pdf / *.xlsx use FakePdfRenderer in config/settings/test.py; portal/media is 404 (not 403/302) for anonymous and customer; label.pdf needs a shipment label.
- PayPal / Sendcloud (counter_paypal_*, payments collect, return_part_retry, label*) use the fakes of test settings; states must exist or the result is 404/409 (still a stable record).
- htmx fragments (find/line/options/preview/pick/status): call with and without `HX-Request: true`.
- pytest settings: CSRF is off in the Django test client; `orders/online-badge/` is a polled fragment that writes a seen marker.

## B6. Query budgets

171 test functions count queries (AST scan; per-test table at the end of this section): portal 64, stock 25, storefront 22, orders 16, marketing 14, content 10, payments 7, accounts 4, catalogue 3, shop 3, audit 1, core 1, fulfilment 1. 14 of them only inspect SQL text, so about 157 carry a numeric or equality budget. "level" below is a regex heuristic (HTTP = goes through a view, where an extra per-request role/capability query adds +1); rows marked service/selector for test_counter_paypal_pages::test_status_query_count and test_online_badge::test_poll_query_count are in fact portal HTTP polls (exact 7 and exact 4).

Highest risk:
- exact counts through a view: test_banner_pages (exact 9), test_online_badge (exact 4), test_counter_paypal_pages (exact 7), test_activity_pages (<= 9).
- tight caps on portal pages (test_returns_pages <= 8/14, test_record_payment 8, counter_sale 8/14, users list 9).
- exact counts of services that call `require_owner`: apps/stock test_returns::test_query_counts_are_pinned (31/1/5), test_supplier_payments (24/1/4), test_refunds (11/1). `require_owner` must stay ONE query (join the role/capabilities into the fresh re-read).

The relative tests (few == many) survive a constant extra query; absolute ones do not. Zero-extra-query design: load the role with the user (join) and keep capabilities in a column of the role row. Two cautions: (1) changing `AUTHENTICATION_BACKENDS` paths (base.py:129-132) logs out existing sessions; (2) a default-manager `select_related("role")` would leak into `select_for_update()` queries such as accounts.services._lock (:270, no `of=`), locking role rows or failing on a nullable join.

### accounts (4 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_customer_level.py | test_customer_level_uses_at_most_two_queries (96) | service/selector | max 2 |
| test_customer_services.py | test_customer_overview_tells_when_verified_was_revoked (191) | service/selector | exact 3 |
| test_search_customers.py | test_limit_and_query_count (40) | service/selector | exact 1 |
| test_team_services.py | test_u11_team_list_excludes_customers_with_fixed_queries (327) | service/selector | exact 1 |

### audit (1 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_activity_page.py | test_one_query_whatever_the_size (51) | service/selector | exact 1 |

### catalogue (3 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_public_selectors.py | test_find_public_product_fixed_queries (112) | service/selector | max 6 |
| test_public_selectors.py | test_nav_terms_two_queries (156) | service/selector | exact 2 |
| test_selectors.py | test_query_counts_are_constant (148) | service/selector | assert small == large, (small, large) |

### content (10 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_banner_selectors.py | test_live_banners_is_one_query_and_matches_the_rule (14) | service/selector | exact 1 |
| test_banner_selectors.py | test_list_and_counts (29) | service/selector | exact 1; assert counts == {"all": 5, "live": 1, "scheduled": 1, "draft": 1, "ended": 1} |
| test_page_selectors.py | test_live_codes_is_one_query_with_the_builtin_fallback (21) | service/selector | exact 1 |
| test_page_selectors.py | test_contact_privacy_code_at_a_past_time (35) | service/selector | exact 1 |
| test_page_selectors.py | test_live_page_reads_are_one_query (72) | service/selector | exact 1 |
| test_page_selectors.py | test_page_links_is_one_query (87) | service/selector | exact 1 |
| test_page_selectors.py | test_system_pages_keep_the_order_and_skip_missing_rows (102) | service/selector | exact 1 |
| test_page_selectors.py | test_version_summary_is_two_queries (116) | service/selector | exact 2 |
| test_page_selectors.py | test_images_by_url (138) | service/selector | exact 0 |
| test_page_services.py | test_image_writes_take_the_image_lock (324) | service/selector | (SQL content check) |

### core (1 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_core.py | test_stale_tasks_uses_one_query (203) | service/selector | exact 1 |

### fulfilment (1 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_webhook.py | test_the_webhook_takes_no_order_lock (322) | service/selector | (SQL content check) |

### marketing (14 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_lifecycle.py | test_orders_without_a_coupon_cost_no_coupon_queries (113) | service/selector | exact 0 |
| test_middleware.py | test_the_link_does_no_coupon_lookup (110) | HTTP | max 6 |
| test_misc.py | test_the_list_is_one_query_with_use_counts_and_sums (63) | service/selector | exact 1 |
| test_offer_selectors.py | test_offer_prices_one_query_for_a_page_and_none_for_nothing (34) | service/selector | exact 1; exact 0 |
| test_offer_selectors.py | test_active_offers_shape_order_and_one_query (88) | service/selector | exact 1 |
| test_offer_selectors.py | test_list_filters_and_annotations (193) | service/selector | exact 1; assert sel.offer_list(status="bogus", now=now).count() == 3 |
| test_offer_selectors.py | test_pickers_give_variants_with_price_and_free_stock (245) | service/selector | exact 3 |
| test_offer_selectors.py | test_facts_loader_one_query_with_ids_none_without_and_window_edges (271) | service/selector | exact 1; exact 0 |
| test_offer_selectors.py | test_build_context_adds_exactly_one_offer_query_and_none_for_an_empty_basket (297) | service/selector | (SQL content check) |
| test_offer_uses.py | test_orders_without_offer_rows_cost_one_query_each_and_log_nothing (281) | service/selector | exact 2 |
| test_placement.py | test_facts_for_a_k1_invalid_code_cost_no_query (211) | service/selector | exact 0 |
| test_placement.py | test_ct14_facts_load_in_at_most_four_queries (217) | service/selector | max 4 |
| test_placement.py | test_unknown_code_is_one_query (235) | service/selector | exact 1 |
| test_presenter.py | test_preview_renders_both_languages_and_writes_nothing (128) | service/selector | assert Coupon.objects.count() == 0 |

### orders (16 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_balance_annotation.py | test_balances_equal_balance (97) | service/selector | exact 2 |
| test_balance_annotation.py | test_balances_of_nothing_is_empty_and_free (105) | service/selector | exact 0 |
| test_balance_annotation.py | test_annotate_balance_is_one_query (110) | service/selector | exact 1 |
| test_counter_contact.py | test_a_typed_email_lock_is_a_real_pg_advisory_lock (107) | service/selector | (SQL content check) |
| test_counter_paypal.py | test_the_strip_lists_waiting_and_just_paid_sales_in_one_query (497) | service/selector | exact 1 |
| test_customer_list.py | test_constant_queries (115) | service/selector | exact 2 |
| test_customer_list.py | test_card_query_count (137) | service/selector | exact 3 |
| test_customer_selectors.py | test_query_count_is_fixed (55) | service/selector | assert counts[0] == counts[1] <= 4 |
| test_owner_guards.py | test_order_activity_is_one_query (167) | service/selector | exact 1 |
| test_portal_selectors.py | test_t03_list_query_count_is_constant (205) | service/selector | exact 1 |
| test_portal_selectors.py | test_t04_home_counts_query_count (247) | service/selector | max 8 |
| test_portal_selectors.py | test_deliveries_query_count (279) | service/selector | max 3 |
| test_portal_selectors.py | test_order_page (336) | service/selector | max 14 |
| test_public_selectors.py | test_zero_when_nothing_sold_and_one_query (46) | service/selector | exact 1 |
| test_returns_create.py | test_return_list_filters_search_and_money (238) | service/selector | exact 2 |
| test_returns_create.py | test_return_page (258) | service/selector | exact queries |

### payments (7 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_inflight_bulk.py | test_the_bulk_hook_is_one_query (32) | service/selector | exact 1 |
| test_inflight_bulk.py | test_deliveries_rows_carry_in_flight_and_the_request_state (38) | service/selector | max 3 |
| test_return_refunds.py | test_start_refund_wants_a_part_exactly_for_returns (353) | service/selector | exact 0 |
| test_return_refunds.py | test_sync_without_return_parts_is_one_query (372) | service/selector | exact 1 |
| test_return_refunds.py | test_a_dropped_part_is_not_work_for_the_sync (455) | service/selector | exact 1 |
| test_return_refunds.py | test_a_flagged_second_refund_is_not_work_for_the_sync (463) | service/selector | exact 1 |
| test_views.py | test_not_configured_is_503_without_touching_the_db (258) | service/selector | exact 0 |

### portal (64 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_activity_pages.py | test_query_count_is_constant (115) | HTTP | exact small; assert small <= 9 |
| test_adjustment_pages.py | test_query_caps_do_not_grow_with_rows (397) | HTTP | (SQL content check) via snapshot |
| test_adjustment_pages.py | test_form_query_cap (429) | HTTP | max 16; max 10 |
| test_banner_activity.py | test_one_query_for_all_banner_names (51) | service/selector | exact 1 |
| test_banner_pages.py | test_list_query_count_does_not_grow (139) | HTTP | exact 9; exact len(captured) |
| test_catalogue_export.py | test_list_query_count_is_constant (131) | HTTP | assert few == many |
| test_catalogue_export.py | test_edit_page_query_count_is_constant (145) | HTTP | assert (plain.variants.count(), rich.variants.count()) == (2, 6) |
| test_catalogue_export.py | test_export_query_count_is_constant (164) | HTTP | assert count_queries(owner_client, path) == few |
| test_counter_paypal_pages.py | test_status_query_count (309) | service/selector | exact 7 |
| test_counter_sale.py | test_page_and_quote_query_counts_do_not_grow_with_the_lines (265) | HTTP | max 8; assert quote_queries([stocked, variant2]) == one; assert one <= 14 |
| test_coupon_pages.py | test_list_query_count_is_flat (252) | HTTP | assert len(many) == len(few) <= 10 |
| test_coupon_pages.py | test_preview_renders_the_storefront_partial_in_both_languages_and_writes_nothing (548) | HTTP | assert html.count("coupon-line--applied") == 2; assert (Coupon.objects.count(), ActivityLog.objects.count()) == before |
| test_customers_pages.py | test_list_query_count (119) | HTTP | assert len(many) == len(few) <= 11 |
| test_customers_pages.py | test_detail_query_count (152) | HTTP | max 10 |
| test_damaged_pages.py | test_list_queries_do_not_grow_with_rows (304) | HTTP | assert len(big) == len(small) <= 12 |
| test_damaged_pages.py | test_action_page_query_cap (320) | HTTP | max 12; max 16 |
| test_deliveries.py | test_page_query_count_does_not_grow (180) | HTTP | max 10 |
| test_home.py | test_query_budget (90) | HTTP | max 12 |
| test_offer_pages.py | test_list_query_count_is_flat (205) | HTTP | assert len(many) == len(few) <= 12 |
| test_offer_pages.py | test_preview_writes_nothing_and_shows_the_offer_price (500) | HTTP | (SQL content check) |
| test_offer_pages.py | test_products_table_has_an_offer_price_column_with_one_query (599) | HTTP | (SQL content check) |
| test_online_badge.py | test_poll_query_count (153) | service/selector | exact 4 |
| test_order_detail.py | test_query_budget (161) | HTTP | max 26 |
| test_order_labels.py | test_list_query_budget_with_several_rows (410) | HTTP | max 12 |
| test_order_labels.py | test_detail_query_budgets (424) | HTTP | max 25 |
| test_orders_list.py | test_to_collect_matches_the_due_filter (130) | HTTP | assert collect["count"] == due.count() == 3 |
| test_orders_list.py | test_query_cap (215) | HTTP | max 12 |
| test_orders_list.py | test_query_count_same_for_5_and_50 (224) | HTTP | assert count() == small |
| test_orders_list.py | test_counter_queries_stay_flat (371) | HTTP | assert count() == small |
| test_orders_list.py | test_query_cap_counter_tab (398) | HTTP | max 12 |
| test_orders_list.py | test_home_and_customer_page_rows_use_the_shared_extras (407) | HTTP | (SQL content check) |
| test_page_activity.py | test_one_query_for_all_page_names (49) | service/selector | exact 1 |
| test_page_pages.py | test_list_query_count_does_not_grow (149) | HTTP | max 20; max before |
| test_payments_portal.py | test_the_review_list_query_count_does_not_grow_with_the_page (437) | HTTP | assert len(five) == len(one) |
| test_purchase_pages.py | test_get_query_caps_do_not_grow (1065) | HTTP | max 18; assert counts() == small |
| test_purchase_return_pages.py | test_the_list_query_count_does_not_grow_with_the_rows (400) | HTTP | assert len(many) == len(one) |
| test_rate_pages.py | test_stock_list_queries_stay_flat_for_the_owner (297) | HTTP | assert len(big) == len(small) <= 14 |
| test_rate_pages.py | test_card_query_cap_with_the_panel (310) | HTTP | max 20 |
| test_record_payment_page.py | test_page_is_not_cached_and_query_count_is_small (77) | HTTP | max 8 |
| test_returns_pages.py | test_staff_create_waits_for_the_owner_and_a_replay_says_already_saved (154) | HTTP | assert CustomerReturn.objects.filter(order=sale).count() == 1 |
| test_returns_pages.py | test_list_pager (374) | HTTP | assert first.count(row) == 25 and "p-pager" in first and "page=2" in first; assert body(owner_client.get(f"{BASE}?page=2")).count(row) == 1 |
| test_returns_pages.py | test_query_counts_do_not_grow (384) | HTTP | assert count(client, path) == before, (who, path); assert one["staff", BASE] <= 8 and one["owner", BASE] <= 8; assert one["staff", url(ret)] <= 8 and one["owner", url(ret)] <= 14 |
| test_settings_pages.py | test_get_query_counts_are_fixed (513) | HTTP | max QUERY_CAPS[url] |
| test_settings_pages.py | test_domain_queries_of_the_form_pages (520) | HTTP | (SQL content check) |
| test_settings_pages.py | test_history_queries_do_not_grow (531) | HTTP | max 8; assert response.content.decode().count("p-histitem") >= 6 |
| test_stock_pages.py | test_stock_list_queries_do_not_grow_with_rows (303) | HTTP | assert len(big) == len(small); assert len(big) <= 14 |
| test_stock_pages.py | test_card_and_moves_query_caps (325) | HTTP | max cap |
| test_stock_pages.py | test_products_list_query_count_unchanged_by_the_column (357) | HTTP | assert len(ctx2) == len(ctx) |
| test_supplier_ledger_pages.py | test_constant_query_count (325) | HTTP | assert count() == before |
| test_supplier_ledger_pages.py | test_the_viewer_reads_the_count_not_the_rows (384) | HTTP | (SQL content check) |
| test_supplier_pages.py | test_create_supplier (126) | HTTP | assert ActivityLog.objects.filter(action="stock.supplier_created").count() == 1 |
| test_supplier_pages.py | test_create_duplicate_name_is_422_next_to_the_field (138) | HTTP | assert Supplier.objects.count() == 1 |
| test_supplier_pages.py | test_dialog_error_comes_back_as_the_open_dialog (170) | HTTP | assert "<html" not in html and html.count('id="supplier-new"') == 1; assert Supplier.objects.count() == 1 |
| test_supplier_pages.py | test_dialog_field_without_htmx_falls_back_to_the_page (194) | HTTP | assert page.status_code == 422 and page.content.decode().count("<html") == 1 |
| test_supplier_pages.py | test_quick_add_is_idempotent_for_an_existing_name (336) | HTTP | assert Supplier.objects.count() == 1 |
| test_supplier_pages.py | test_quick_add_errors_reopen_the_sheet_and_keep_the_selection (343) | HTTP | assert Supplier.objects.count() == 2 |
| test_supplier_pages.py | test_query_counts_do_not_grow (421) | HTTP | assert counts() == small |
| test_supplier_pages.py | test_list_query_count_is_fixed_for_many_suppliers (519) | HTTP | assert count() == small |
| test_supplier_refund_pages.py | test_the_ledger_query_count_does_not_grow (426) | HTTP | assert len(many) == len(few) |
| test_tax_free_pages.py | test_list_query_count_does_not_grow (228) | HTTP | assert count() == small |
| test_tax_free_pages.py | test_next_is_off_for_the_current_month (278) | HTTP | assert nav.count("<a ") == 1 and 'aria-disabled="true"' in nav |
| test_tax_free_pages.py | test_the_month_is_one_query (380) | service/selector | exact 1 |
| test_users_pages.py | test_list_queries_do_not_grow (180) | HTTP | max 9 |
| test_users_pages.py | test_page_queries_are_capped (190) | HTTP | max 12 |

### shop (3 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_selectors.py | test_get_settings_is_a_plain_get (14) | HTTP | exact 1 |
| test_selectors.py | test_t14_history_filters_by_section_and_has_fixed_query_count (30) | service/selector | assert len(ctx) == 1 |
| test_selectors.py | test_warnings_query_count_is_fixed (49) | service/selector | max 6 |

### stock (25 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_alerts_selectors.py | test_adjustment_list_query_count_is_fixed (113) | service/selector | max 1 |
| test_alerts_selectors.py | test_damaged_list_orders_newest_first_with_a_fixed_query_count (162) | service/selector | max 1 |
| test_checks.py | test_each_check_is_one_statement (62) | service/selector | exact 1 |
| test_locks_fifo.py | test_lock_stock_uses_few_queries (80) | service/selector | max 6 |
| test_public_stock.py | test_one_query_and_unknown_ids (39) | service/selector | exact 1 |
| test_purchase_payments.py | test_pay_summary_does_not_multiply_and_is_two_queries (455) | service/selector | max 2 |
| test_purchase_payments.py | test_list_sql_selects_no_money_column (503) | service/selector | (SQL content check) |
| test_rates.py | test_rate_jumps_uses_a_fixed_number_of_queries (221) | service/selector | max 1 |
| test_refunds.py | test_query_count_of_add_refund_is_pinned (273) | service/selector | exact 11; exact 1 |
| test_return_guards.py | test_the_check_is_registered_and_one_statement (997) | service/selector | exact 1 |
| test_return_read_selectors.py | test_returned_qty_has_no_money_and_one_query (40) | service/selector | exact 1 |
| test_returns.py | test_query_counts_are_pinned (670) | service/selector | exact 31; exact 1; exact 5 |
| test_returns_selectors.py | test_picker_is_one_query_and_honours_the_limit (88) | service/selector | exact 1 |
| test_returns_selectors.py | test_list_counts_lines_and_pieces_in_one_query (118) | service/selector | exact 1 |
| test_returns_selectors.py | test_detail_shows_lines_and_where_the_credit_went (155) | service/selector | exact 3 |
| test_selectors.py | test_show_counts_match_the_list_for_each_filter (113) | service/selector | exact 1; assert counts == {"all": 4, "low": 1, "out": 1, "never": 1}; assert counts[show or "all"] == len(stk.stock_list(show=show)), show |
| test_selectors.py | test_card_numbers_and_siblings (192) | service/selector | max 2 |
| test_selectors.py | test_purchase_list_query_count_does_not_grow (277) | service/selector | max 1 |
| test_selectors.py | test_purchase_list_filter_cards_and_their_counts (290) | service/selector | assert counts == {"all": 1, "mine": 0, "month": 1, "due": 1, "voided": 0}; assert len(ctx.captured_queries) == 1 and "unit_cost" not in ctx.captured_queries[0]["sql"] |
| test_selectors.py | test_supplier_detail_shows_totals_only_where_the_viewer_may (500) | service/selector | max 3 |
| test_selectors.py | test_annotate_product_stock (552) | service/selector | max 1 |
| test_supplier_balances.py | test_two_queries_for_many_suppliers (90) | service/selector | assert len(ctx) == 2 |
| test_supplier_ledger.py | test_query_count_is_constant_per_page (309) | service/selector | exact 3 |
| test_supplier_ledger.py | test_returns_and_refunds_do_not_add_queries_per_row (523) | service/selector | assert len(big) == len(small) |
| test_supplier_payments.py | test_query_counts_are_pinned (450) | service/selector | exact 24; exact 1; exact 4 |

### storefront (22 tests)

| file | test (line) | level | budget / assertion |
|---|---|---|---|
| test_cards.py | test_fixed_query_count (76) | service/selector | max 5 |
| test_cart_views.py | test_cart_count_makes_no_query_for_a_visitor_without_a_cart (242) | service/selector | assert cart_count(request) == 0; assert len(ctx) == 0 |
| test_checkout_legal.py | test_checkout_reads_the_page_versions_once_per_request (237) | HTTP | (SQL content check) via page_reads |
| test_content_pages.py | test_query_budget (167) | HTTP | assert len(sql) <= 6, sql |
| test_coupon_link.py | test_the_context_processor_reads_the_session_lazily (55) | service/selector | assert len(queries) == 0 |
| test_home.py | test_home_query_count_is_fixed (152) | HTTP | max 17 |
| test_home_banners.py | test_banners_cost_one_query (234) | service/selector | exact 1; assert before <= 17; assert home_queries() == before |
| test_offers_cards.py | test_one_offer_prices_call_for_a_page_of_cards (110) | service/selector | assert len(offer_queries) == 1 |
| test_offers_cards.py | test_product_page_query_budget_with_an_offer (172) | HTTP | max 17 |
| test_offers_cards.py | test_home_query_count_is_fixed_with_offers (257) | HTTP | max 22 |
| test_offers_cart.py | test_cart_page_costs_few_more_queries_with_an_offer (111) | HTTP | assert len(offered) - len(plain) <= 2 |
| test_offers_shop.py | test_shop_query_count_is_fixed_with_offers (211) | HTTP | max 20; assert len(big) == len(small) |
| test_product_views.py | test_query_count_is_fixed (184) | HTTP | max 17 |
| test_search.py | test_query_count_is_fixed (80) | service/selector | assert len(small) == len(big) <= 6 |
| test_shell.py | test_context_processor_is_lazy (90) | service/selector | exact 0; exact 1 |
| test_shell.py | test_context_processor_reads_once_when_used (102) | service/selector | assert len(ctx) == 3 |
| test_shell.py | test_portal_page_does_not_query_the_shell (112) | HTTP | (SQL content check) |
| test_shell_pages.py | test_pages_is_lazy_and_one_query (15) | service/selector | assert len(untouched) == 0; assert len(first) == 1; assert len(again) == 0 |
| test_shop_selectors.py | test_query_count_does_not_depend_on_product_count (233) | service/selector | assert count() == small; assert small <= 12 |
| test_shop_selectors.py | test_facets_no_distinct_in_count_queries (248) | service/selector | (SQL content check) |
| test_shop_views.py | test_query_counts_are_fixed (149) | HTTP | assert _queries(client, "/it/negozio/?occ=natale&sort=price") == full5; assert _queries(client, "/it/negozio/?occ=natale", headers=HX) == hx5; assert _queries(client, "/it/negozio/?page=2&more=1", headers=HX) <= 6 |
| test_wishlist.py | test_cards_query_count_is_fixed (120) | HTTP | max 5 |

## Appendix: the 195 portal routes (pattern, url name, view module)

```
portal/telegram/ status apps.notify.views
portal/telegram/link/ link apps.notify.views
portal/telegram/unlink/ unlink apps.notify.views
portal/media/<path:path> private_media apps.core.views.private_media
portal/ home apps.portal.views
portal/products/ product_list apps.portal.catalogue.views.products
portal/products/view/ product_view_pref apps.portal.catalogue.views.products
portal/products/edit-layout/ product_edit_layout_pref apps.portal.catalogue.views.products
portal/products/per-page/ product_per_page_pref apps.portal.catalogue.views.products
portal/products/export.xlsx product_export apps.portal.catalogue.views.products
portal/products/bulk/ product_bulk apps.portal.catalogue.views.bulk
portal/products/bulk/price/ product_bulk_price apps.portal.catalogue.views.bulk
portal/products/new/ product_new apps.portal.catalogue.views.products
portal/products/new/preview/ product_new_preview apps.portal.catalogue.views.products
portal/products/<int:product_id>/preview/ product_preview apps.portal.catalogue.views.products
portal/products/<int:product_id>/ product_edit apps.portal.catalogue.views.products
portal/products/<int:product_id>/active/ product_active apps.portal.catalogue.views.products
portal/products/<int:product_id>/duplicate/ product_duplicate apps.portal.catalogue.views.products
portal/products/<int:product_id>/delete/ product_delete apps.portal.catalogue.views.products
portal/products/<int:product_id>/history/ product_history apps.portal.catalogue.views.products
portal/products/<int:product_id>/images/ product_image_add apps.portal.catalogue.views.parts
portal/products/<int:product_id>/images/<int:image_id>/ product_image_edit apps.portal.catalogue.views.parts
portal/products/<int:product_id>/images/<int:image_id>/delete/ product_image_delete apps.portal.catalogue.views.parts
portal/products/<int:product_id>/options/ product_option_add apps.portal.catalogue.views.parts
portal/products/<int:product_id>/options/<int:option_id>/ product_option_edit apps.portal.catalogue.views.parts
portal/products/<int:product_id>/options/<int:option_id>/delete/ product_option_delete apps.portal.catalogue.views.parts
portal/products/<int:product_id>/options/<int:option_id>/values/<int:value_id>/delete/ product_value_delete apps.portal.catalogue.views.parts
portal/products/<int:product_id>/variants/generate/ product_variants_generate apps.portal.catalogue.views.parts
portal/products/<int:product_id>/variants/new/ product_variant_new apps.portal.catalogue.views.parts
portal/products/<int:product_id>/variants/<int:variant_id>/ product_variant_edit apps.portal.catalogue.views.parts
portal/products/<int:product_id>/variants/<int:variant_id>/default/ product_variant_default apps.portal.catalogue.views.parts
portal/products/<int:product_id>/variants/<int:variant_id>/delete/ product_variant_delete apps.portal.catalogue.views.parts
portal/categories/ taxonomy_list apps.portal.catalogue.views.taxonomy
portal/categories/<str:kind>/new/ taxonomy_new apps.portal.catalogue.views.taxonomy
portal/categories/<str:kind>/<int:term_id>/ taxonomy_edit apps.portal.catalogue.views.taxonomy
portal/categories/<str:kind>/<int:term_id>/move/ taxonomy_move apps.portal.catalogue.views.taxonomy
portal/categories/<str:kind>/<int:term_id>/delete/ taxonomy_delete apps.portal.catalogue.views.taxonomy
portal/settings-shop/ settings_shop apps.portal.shopsettings.views
portal/settings-shipping/ settings_shipping apps.portal.shopsettings.views
portal/settings-payments/ settings_payments apps.portal.shopsettings.views
portal/settings-<str:section>/history/ settings_history apps.portal.shopsettings.views
portal/users/ users apps.portal.team.views
portal/users/new/ user_new apps.portal.team.views
portal/users/<int:user_id>/ user_edit apps.portal.team.views
portal/users/<int:user_id>/role/ user_role apps.portal.team.views
portal/users/<int:user_id>/active/ user_active apps.portal.team.views
portal/users/<int:user_id>/reset-password/ user_reset apps.portal.team.views
portal/stock/ stock_list apps.portal.stock.views_stock
portal/stock/per-page/ stock_per_page_pref apps.portal.stock.views_stock
portal/stock/v/<int:variant_id>/ stock_card apps.portal.stock.views_stock
portal/stock/v/<int:variant_id>/movements/ stock_moves apps.portal.stock.views_stock
portal/stock/v/<int:variant_id>/price/ stock_price apps.portal.stock.views_rates
portal/stock/pick/ stock_pick apps.portal.stock.views_adjust
portal/purchases/ purchase_list apps.portal.stock.views_purchases
portal/purchases/new/ purchase_new apps.portal.stock.views_purchases
portal/purchases/find/ purchase_find apps.portal.stock.views_purchases
portal/purchases/line/ purchase_line apps.portal.stock.views_purchases
portal/purchases/suppliers/ purchase_supplier_options apps.portal.stock.views_purchases
portal/purchases/credit-hint/ purchase_credit_hint apps.portal.stock.views_purchases
portal/purchases/<int:purchase_id>/ purchase_detail apps.portal.stock.views_purchases
portal/purchases/<int:purchase_id>/edit/ purchase_edit apps.portal.stock.views_purchases
portal/purchases/<int:purchase_id>/void/ purchase_void apps.portal.stock.views_purchases
portal/purchases/<int:purchase_id>/confirm/ purchase_confirm apps.portal.stock.views_purchases
portal/purchases/<int:purchase_id>/pay/ purchase_pay apps.portal.stock.views_payments
portal/purchases/<int:purchase_id>/payments/<int:payment_id>/void/ payment_void apps.portal.stock.views_payments
portal/suppliers/ supplier_list apps.portal.stock.views_suppliers
portal/suppliers/new/ supplier_new apps.portal.stock.views_suppliers
portal/suppliers/quick/ supplier_quick apps.portal.stock.views_suppliers
portal/suppliers/<int:supplier_id>/ supplier_edit apps.portal.stock.views_suppliers
portal/suppliers/<int:supplier_id>/active/ supplier_active apps.portal.stock.views_suppliers
portal/suppliers/<int:supplier_id>/pay/ supplier_pay apps.portal.stock.views_supplier_pay
portal/suppliers/<int:supplier_id>/payments/<int:payment_id>/void/ supplier_payment_void apps.portal.stock.views_supplier_pay
portal/suppliers/<int:supplier_id>/refund/ supplier_refund apps.portal.stock.views_refunds
portal/suppliers/<int:supplier_id>/refunds/<int:refund_id>/void/ supplier_refund_void apps.portal.stock.views_refunds
portal/suppliers/<int:supplier_id>/ledger/ supplier_ledger apps.portal.stock.views_supplier_ledger
portal/suppliers/<int:supplier_id>/ledger/doc/ supplier_ledger_doc apps.portal.stock.views_supplier_ledger
portal/suppliers/<int:supplier_id>/ledger.pdf supplier_ledger_pdf apps.portal.stock.views_supplier_ledger
portal/suppliers/<int:supplier_id>/ledger.xlsx supplier_ledger_xlsx apps.portal.stock.views_supplier_ledger
portal/reports/supplier-ledger/ supplier_ledger_pick apps.portal.stock.views_supplier_ledger
portal/purchase-returns/ purchase_return_list apps.portal.stock.views_returns
portal/purchase-returns/new/ purchase_return_new apps.portal.stock.views_returns
portal/purchase-returns/lots/ purchase_return_lots apps.portal.stock.views_returns
portal/purchase-returns/line/ purchase_return_line apps.portal.stock.views_returns
portal/purchase-returns/suppliers/ purchase_return_supplier_options apps.portal.stock.views_returns
portal/purchase-returns/<int:return_id>/ purchase_return_detail apps.portal.stock.views_returns
portal/purchase-returns/<int:return_id>/void/ purchase_return_void apps.portal.stock.views_returns
portal/adjustments/ adjustment_list apps.portal.stock.views_adjust
portal/adjustments/new/ adjustment_new apps.portal.stock.views_adjust
portal/damaged/ damaged_list apps.portal.stock.views_damaged
portal/damaged/new/ damaged_new apps.portal.stock.views_damaged
portal/damaged/<int:lot_id>/<slug:action>/ damaged_action apps.portal.stock.views_damaged
portal/payments/review/ payments_review apps.portal.payments.views
portal/payments/orders/<str:number>/ payments_order apps.portal.payments.views
portal/payments/orders/<str:number>/collect/ payments_collect apps.portal.payments.views
portal/payments/orders/<str:number>/collect/status/ payments_collect_status apps.portal.payments.views
portal/orders/ orders apps.portal.orders.views
portal/orders/online-badge/ orders_online_badge apps.portal.orders.views
portal/orders/per-page/ orders_per_page_pref apps.portal.orders.views
portal/orders/tax-free/ tax_free_report apps.portal.orders.views_tax_free
portal/orders/tax-free/doc/ tax_free_doc apps.portal.orders.views_tax_free
portal/orders/tax-free.pdf tax_free_pdf apps.portal.orders.views_tax_free
portal/orders/tax-free.xlsx tax_free_xlsx apps.portal.orders.views_tax_free
portal/orders/<order_number:number>/ order_detail apps.portal.orders.views
portal/orders/<order_number:number>/tax-free/ order_tax_free_add apps.portal.orders.views_tax_free
portal/orders/<order_number:number>/tax-free/state/ order_tax_free_state apps.portal.orders.views_tax_free
portal/orders/<order_number:number>/details/ order_details apps.portal.orders.views_details
portal/orders/<order_number:number>/act/ order_act apps.portal.orders.views_actions
portal/orders/<order_number:number>/owner/<owner_action:action>/ order_owner_action apps.portal.orders.views_owner
portal/orders/<order_number:number>/label/ order_label apps.portal.orders.views_labels
portal/orders/<order_number:number>/label/void/ order_label_void apps.portal.orders.views_labels
portal/orders/<order_number:number>/label/lookup/ order_label_lookup apps.portal.orders.views_labels
portal/orders/<order_number:number>/label.pdf order_label_pdf apps.portal.orders.views_labels
portal/orders/<order_number:number>/slip/ order_slip apps.portal.orders.views_reports
portal/orders/<order_number:number>/slip/doc/ order_slip_doc apps.portal.orders.views_reports
portal/orders/<order_number:number>/slip.pdf order_slip_pdf apps.portal.orders.views_reports
portal/orders/<order_number:number>/slip.xlsx order_slip_xlsx apps.portal.orders.views_reports
portal/orders/<order_number:number>/receipt/ order_receipt apps.portal.orders.views_reports
portal/orders/<order_number:number>/receipt/doc/ order_receipt_doc apps.portal.orders.views_reports
portal/orders/<order_number:number>/receipt.pdf order_receipt_pdf apps.portal.orders.views_reports
portal/orders/<order_number:number>/receipt.xlsx order_receipt_xlsx apps.portal.orders.views_reports
portal/deliveries/ deliveries apps.portal.sales.views_deliveries
portal/deliveries/out/ deliveries_out apps.portal.sales.views_deliveries
portal/record-payment/ record_payment apps.portal.sales.views_record
portal/counter-sale/ counter_sale apps.portal.sales.views_counter
portal/counter-sale/find/ counter_find apps.portal.sales.views_counter
portal/counter-sale/quote/ counter_quote apps.portal.sales.views_counter
portal/counter-sale/customers/ counter_customers apps.portal.sales.views_counter
portal/counter-sale/done/<order_number:number>/ counter_done apps.portal.sales.views_counter
portal/counter-sale/paypal/<order_number:number>/ counter_paypal apps.portal.sales.views_counter_paypal
portal/counter-sale/paypal/<order_number:number>/qr/ counter_paypal_qr apps.portal.sales.views_counter_paypal
portal/counter-sale/paypal/<order_number:number>/status/ counter_paypal_status apps.portal.sales.views_counter_paypal
portal/counter-sale/paypal/<order_number:number>/check/ counter_paypal_check apps.portal.sales.views_counter_paypal
portal/counter-sale/paypal/<order_number:number>/switch/ counter_paypal_switch apps.portal.sales.views_counter_paypal
portal/counter-sale/paypal/<order_number:number>/cancel/ counter_paypal_cancel apps.portal.sales.views_counter_paypal
portal/returns/ return_list apps.portal.returns.views
portal/returns/new/ return_new apps.portal.returns.views_new
portal/returns/new/lines/ return_order_lines apps.portal.returns.views_new
portal/returns/<return_number:number>/ return_detail apps.portal.returns.views
portal/returns/<return_number:number>/approve/ return_approve apps.portal.returns.views_steps
portal/returns/<return_number:number>/reject/ return_reject apps.portal.returns.views_steps
portal/returns/<return_number:number>/receive/ return_receive apps.portal.returns.views_steps
portal/returns/<return_number:number>/close/ return_close apps.portal.returns.views_steps
portal/returns/<return_number:number>/refund/ return_refund apps.portal.returns.views_refund
portal/returns/<return_number:number>/parts/<int:part_id>/retry/ return_part_retry apps.portal.returns.views_refund
portal/returns/<return_number:number>/parts/<int:part_id>/drop/ return_part_drop apps.portal.returns.views_refund
portal/customers/ customers apps.portal.customers.views
portal/customers/<int:user_id>/ customer_detail apps.portal.customers.views
portal/^customers/(?P<user_id>\d+)/verified/(?P<action>grant|revoke)/$ customer_verified apps.portal.customers.views
portal/coupons/ coupons apps.portal.marketing.views
portal/coupons/per-page/ coupons_per_page_pref apps.portal.marketing.views
portal/coupons/new/ coupon_new apps.portal.marketing.views
portal/coupons/preview/ coupon_preview apps.portal.marketing.views_preview
portal/coupons/generate-code/ coupon_generate_code apps.portal.marketing.views_preview
portal/coupons/products/ coupon_products apps.portal.marketing.views_preview
portal/coupons/sorry/<order_number:number>/ coupon_sorry apps.portal.marketing.views_sorry
portal/coupons/<int:coupon_id>/ coupon_detail apps.portal.marketing.views
portal/coupons/<int:coupon_id>/edit/ coupon_edit apps.portal.marketing.views
portal/coupons/<int:coupon_id>/pause/ coupon_pause apps.portal.marketing.views
portal/coupons/<int:coupon_id>/resume/ coupon_resume apps.portal.marketing.views
portal/coupons/<int:coupon_id>/end/ coupon_end apps.portal.marketing.views
portal/offers/ offers apps.portal.marketing.views_offers
portal/offers/per-page/ offers_per_page_pref apps.portal.marketing.views_offers
portal/offers/new/ offer_new apps.portal.marketing.views_offers
portal/offers/preview/ offer_preview apps.portal.marketing.views_offer_preview
portal/offers/products/ offer_products apps.portal.marketing.views_offer_preview
portal/offers/lines/product/<int:product_id>/ offer_product_lines apps.portal.marketing.views_offer_preview
portal/offers/lines/category/<int:category_id>/ offer_category_lines apps.portal.marketing.views_offer_preview
portal/offers/lines/category/ offer_category_pick apps.portal.marketing.views_offer_preview
portal/offers/<int:offer_id>/ offer_detail apps.portal.marketing.views_offers
portal/offers/<int:offer_id>/edit/ offer_edit apps.portal.marketing.views_offers
portal/offers/<int:offer_id>/end/ offer_end apps.portal.marketing.views_offers
portal/offers/<int:offer_id>/delete/ offer_delete apps.portal.marketing.views_offers
portal/banners/ banners apps.portal.content.views_banners
portal/banners/new/ banner_new apps.portal.content.views_banners
portal/banners/preview/ banner_preview apps.portal.content.views_banner_preview
portal/banners/<int:banner_id>/ banner_edit apps.portal.content.views_banners
portal/banners/<int:banner_id>/publish/ banner_publish apps.portal.content.views_banner_actions
portal/banners/<int:banner_id>/end/ banner_end apps.portal.content.views_banner_actions
portal/banners/<int:banner_id>/unpublish/ banner_unpublish apps.portal.content.views_banner_actions
portal/banners/<int:banner_id>/delete/ banner_delete apps.portal.content.views_banner_actions
portal/banners/<int:banner_id>/duplicate/ banner_duplicate apps.portal.content.views_banner_actions
portal/pages/ pages apps.portal.content.views_pages
portal/pages/new/ page_new apps.portal.content.views_pages
portal/pages/preview/ page_preview apps.portal.content.views_page_preview
portal/pages/images/ page_image_upload apps.portal.content.views_page_images
portal/pages/<int:page_id>/ page_edit apps.portal.content.views_pages
portal/pages/<int:page_id>/starter/ page_starter apps.portal.content.views_pages
portal/pages/<int:page_id>/publish/ page_publish apps.portal.content.views_page_actions
portal/pages/<int:page_id>/history/ page_history apps.portal.content.views_page_actions
portal/pages/<int:page_id>/versions/<int:number>/ page_version apps.portal.content.views_page_actions
portal/pages/<int:page_id>/versions/<int:number>/restore/ page_version_restore apps.portal.content.views_page_actions
portal/pages/<int:page_id>/versions/<int:number>/withdraw/ page_version_withdraw apps.portal.content.views_page_actions
portal/pages/<int:page_id>/delete/ page_delete apps.portal.content.views_page_actions
portal/activity-log/ activity_log apps.portal.activity.views
portal/<slug:slug>/ section apps.portal.views
```
