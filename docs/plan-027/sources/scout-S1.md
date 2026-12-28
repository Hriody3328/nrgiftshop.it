# plan-027 scout S1: accounts, core, audit, notify, shop, portal shell/team/activity/settings, storefront, config, static JS

Coverage: **175 of 175** TSV lines accounted for (46 files). None unexplained. Read-only; no tests were run.

Legend: O = owner, S = staff, C = customer, A = anonymous, SYS = the `SYSTEM` actor.
Kind: **INV** = invariant, must stay outside configurable roles. **KIND** = "portal user vs customer" test. **CAP** = becomes a capability. **DECL** = declaration / import / docstring.

## 1. Line-by-line account (all 175 lines)

### apps/accounts
| File:lines | n | What it decides | Today | Data | Class / key |
|---|---|---|---|---|---|
| actors.py:17,19 | 2 | `is_owner(actor)`: active owner or SYS. Root of every `require_owner`; used by 11 apps | O, SYS | all | CAP: replace with `has_cap(actor, key)`; SYS = all |
| actors.py:26 | 1 | `is_portal_user`: owner, staff or SYS | O,S,SYS | all | KIND (keep) |
| adapters.py:24 | 1 | `_is_customer` -> login / signup / password-change redirects; else LOGIN_REDIRECT_URL `/portal/` | C vs rest | - | INV |
| admin.py:29 | 1 | UserAdmin `list_display` `is_staff` (read-only admin) | O | users | INV (DECL) |
| context_processors.py:15 | 1 | `auth_layout`: allauth pages use portal shell for owner/staff | O,S | - | KIND; literal tuple, a new role value would get the storefront layout |
| customer_services.py:98 | 1 | `_lock_account`: only live customers | C | PII | INV |
| customer_services.py:369 | 1 | password notice mail to customers only | C | PII | INV |
| forms.py:71 | 1 | reset form: team always gets a reset link; customer without password gets Google hint | O,S | users | KIND (INV) |
| language.py:12 | 1 | `_STAFF_ROLES`: English for owner/staff (mail, portal pages) | O,S | - | KIND; literal set |
| management/.../create_demo_customer.py:33,37 | 2 | dev command refuses non-customer email; creates customer | - | - | INV |
| managers.py:26,27 | 2 | `createsuperuser` drops is_staff / is_superuser and calls `create_owner(force=True)` | CLI | users | INV |
| models.py:13,14,15 | 3 | `Role` choices | - | - | DECL; recommend keep as account KIND |
| models.py:32,44 | 2 | `is_staff` docstring + field | O | admin | INV |
| models.py:41 | 1 | `role` column, default customer, max_length=10 | - | - | DECL; custom role keys would not fit / would violate :64 |
| models.py:60 | 1 | DB check: is_staff only when role="owner" | O | admin | INV (keep) |
| models.py:64 | 1 | DB check: role in owner/staff/customer | - | - | INV if role stays the kind |
| models.py:78,79 | 2 | `User.is_owner` property | O | all | used widely (views, templates); becomes per-capability checks |
| models.py:92,93,95,96 | 4 | `has_perm` / `has_module_perms`: owner only (Django admin) | O | admin | INV: never a capability |
| models.py:101 | 1 | `VerifiedSource.OWNER` = how a customer was verified | - | - | not a role check (false positive) |
| permissions.py:16 | 1 | `require_role` decorator: anon -> login, wrong role -> 403 | - | - | replace with `require_cap` keeping the same 302/403 contract |
| permissions.py:35,36,38,44 | 4 | `RoleRequiredMixin` / `allowed_roles` (only PortalHome and PortalSection use it) | - | - | same |
| privacy_services.py:79 | 1 | erasure only for customers (staff never erased) | C | PII | INV |
| selectors.py:32,36 | 2 | `active_owner_exists` / `_count` | - | users | INV (last owner) |
| selectors.py:40 | 1 | `list_portal_users` | O,S | users | KIND |
| selectors.py:43,57,58 | 3 | users list filter cards owner / staff / inactive; "staff" = role==STAFF | - | users | custom-role users must appear; cards become per role |
| selectors.py:48,89 | 2 | `_team` / `team_member`: only owner/staff listed or editable (else 404) | O,S | users | KIND; a custom role stored in `role` would be invisible |
| selectors.py:70 | 1 | sort owners first | - | - | display |
| selectors.py:94 | 1 | `user_edit_token` hashes role -> role change makes open edit form stale | - | users | add the new role id to the token |
| selectors.py:131 | 1 | `_active_customer` (customer level) | C | PII | INV |
| selectors.py:266 | 1 | `search_customers` returns customers only | - | PII | INV |
| services.py:19 | 1 | import `is_owner` | - | - | DECL |
| services.py:32 | 1 | `TEAM_ROLES` | O,S | users | KIND |
| services.py:144 | 1 | `_create`: is_staff only for owner | O | admin | INV |
| services.py:165,166 | 2 | `create_owner` (CLI only; no actor check) + log | CLI | users | INV |
| services.py:179,180 | 2 | `create_staff` (tests/CLI, no actor) + log | - | users | takes a role id (default system Staff) |
| services.py:203,207 | 2 | `_guard_last_owner` with row locks | - | users | INV |
| services.py:217,221,224,225,230,231,232 | 7 | legacy `set_role` (no actor): last owner guard, second owner needs force, keeps is_staff | - | users | INV; grep callers before changing |
| services.py:272,278 | 2 | `_lock`: locks actor, target, all owners; **actor must be active owner or SYS** (re-read) | O | users | CAP `users.manage` (+ escalation rules, section 3) |
| services.py:285 | 1 | target must be owner/staff (customers never managed) | - | users | INV |
| services.py:298 | 1 | `_owners_other_than` | - | users | INV |
| services.py:369,382 | 2 | `add_staff` creates STAFF with invite link + log data | O | users/PII | CAP `users.manage`; takes chosen role |
| services.py:407 | 1 | `update_user`: email editable only if target.role == STAFF, else StaleUserError | O | users | "not owner" rule; with custom role values it would break |
| services.py:446,451,455,457,458,459,460,467 | 8 | `change_role`: TEAM_ROLES only, no self change, last owner, is_staff sync, log | O | users/admin | CAP `users.assign_role`; INV parts stay |
| services.py:482,493 | 2 | `set_active`: cannot deactivate last owner; log role | O | users | INV + CAP `users.manage` |
| services.py:607,609 | 2 | `grant_verified(source=owner)` needs owner (fresh read); only customers can be Verified | O,SYS | money rules (COD / pay-later trust) | CAP `customers.verify`; :609 INV |
| signals.py:45 | 1 | reauth stamp only for customers | C | - | INV |
| sites.py:17 | 1 | Django admin: active + is_staff + role "owner" | O | everything | INV: tie to the system Owner role only |
| social.py:36,111 | 2 | Google sign-in only for live customers; a team e-mail is refused (`staff_email`) | C | auth | INV |
| social.py:180,181 | 2 | new Google user = customer, is_staff False | C | auth | INV |

### apps/core, apps/notify
| File:lines | n | What it decides | Today | Class / key |
|---|---|---|---|---|
| core/views/private_media.py:20,21 | 2 | `/portal/media/<path>`: owner+staff see every private file, others 404; `fulfilment/labels/` blocked | O,S | KIND/`portal.access`. Today only labels are stored in private storage (and they are blocked), so effectively nothing else; new private files need their own cap |
| notify/selectors.py:23 | 1 | `owner_chat_ids`: watchdog Telegram recipients | O | recipient rule: `alerts.owner` or fixed to Owner role |
| notify/services.py:228 | 1 | `create_link_code`: only owner/staff may link Telegram | O,S | `portal.access` (opt. `telegram.link`) |
| notify/services.py:253 | 1 | `complete_link` re-checks the same at bot time | O,S | same |
| notify/shop_alerts.py:63 | 1 | payments settings change -> alert other active owners (amounts, CAPs) | O | recipient rule, security control: keep on Owner (at least) |
| notify/views.py:18,25,38 | 3 | status / link / unlink pages | O,S | `portal.access` |

### apps/portal shell
| File:lines | n | What it decides | Today | Data | Key |
|---|---|---|---|---|---|
| activity/labels.py:35 | 1 | area filter "Customers" label (`customer` action prefix) | - | - | not a role check |
| activity/labels.py:154 | 1 | actor shown as "Customer #id" instead of name/email | - | PII | INV |
| activity/views.py:31 | 1 | Activity log | O | audit (PII, money, settings) | `activity.view` |
| activity/views.py:44 | 1 | actor filter list = owner+staff | - | - | KIND |
| menu.py:11,12 | 2 | `ALL`, `OWNER_ONLY` tuples; `MenuItem.roles` | - | - | `MenuItem.cap` |
| menu.py:103 | 1 | Needs review (payments) | O | money | `payments.review` |
| menu.py:118 | 1 | Categories | O | catalogue | `catalogue.categories` |
| menu.py:125 | 1 | Home & banners | O | site content | `content.banners` |
| menu.py:129 | 1 | Pages | O | legal content | `content.pages` |
| menu.py:136 | 1 | Offers | O | prices | `marketing.offers` |
| menu.py:150 | 1 | Purchase returns | O | cost/money | `stock.purchase_returns` |
| menu.py:158 | 1 | Adjustments | O | stock/cost | `stock.adjust` |
| menu.py:177 | 1 | Supplier ledger | O | cost/money | `reports.supplier_ledger` |
| menu.py:184 | 1 | Tax Free report | O | money/PII | `reports.tax_free` |
| menu.py:187 | 1 | Profit (placeholder) | O | profit | `reports.profit` |
| menu.py:188 | 1 | Rate change (placeholder) | O | cost | `reports.rate_change` |
| menu.py:198 | 1 | Settings: Payments | O | settings/money | `settings.payments` |
| menu.py:205 | 1 | Settings: Shipping | O | settings | `settings.shipping` |
| menu.py:212 | 1 | Settings: Shop info | O | settings | `settings.shop` |
| menu.py:216 | 1 | Users | O | users | `users.manage` |
| menu.py:219 | 1 | AI chat bot (placeholder) | O | settings | `ai.manage` |
| menu.py:223 | 1 | Activity log | O | audit | `activity.view` |
| menu.py:240 | 1 | quick add New offer | O | prices | `marketing.offers` |
| menu.py:242 | 1 | quick add New coupon (the Coupons list itself is ALL) | O | money | `marketing.coupons` |
| placeholder.py:25 | 1 | stub view for unbuilt routes; **no per-item check** | O,S | - | `portal.access`; real view's cap must replace it |
| views.py:8,18,22 | 3 | PortalHome: portal users | O,S | PII, sales totals | `portal.access` (see finding 3) |
| views.py:14 | 1 | `PORTAL_ROLES` constant (imported by many modules) | O,S | - | KIND |
| views.py:26,35 | 2 | `owner` -> `home_counts(owner=)`, profit, `is_owner` context | O | profit/cost/money | `reports.profit`, `payments.review`, `stock.see_cost` |
| views.py:62,65 | 2 | PortalSection: portal users | O,S | - | `portal.access` |
| views.py:72 | 1 | per menu item `visible_to(role)` else 403 | per item | - | item cap |
| templatetags/portal_tags.py:24,25 | 2 | nav `show` only for owner/staff (decides the whole portal shell, hx-boost, bottom bar, report modal) | O,S | - | KIND |
| templatetags/portal_tags.py:48 | 1 | `nav.is_owner` | O | - | **unused** by any template (dead) |
| shopsettings/history.py:114 | 1 | `Role(actor.role).label` when actor has no full name | - | - | **crashes (ValueError) if role holds a custom key** |
| shopsettings/views.py:118 | 1 | Shop info page (no reauth: logo upload) | O | settings | `settings.shop` |
| shopsettings/views.py:135 | 1 | Payments settings + reauth | O | money settings | `settings.payments` |
| shopsettings/views.py:179 | 1 | Shipping settings + reauth | O | settings | `settings.shipping` |
| shopsettings/views.py:192 | 1 | settings history (all 3 sections, one gate) | O | settings audit | same cap as the section (or `settings.history`) |

### apps/portal/team (all `users.manage`; money/admin reachable through it)
| Lines | n | What |
|---|---|---|
| views.py:4 | 1 | docstring: every route require_role(OWNER) + method + reauth |
| :48,49 | 2 | filter chips Owners / Staff (hard-coded) |
| :55,66 | 2 | `_owner_get` / `_owner_write` (6 routes: list, new, edit, reset, role, active); POSTs need reauth |
| :113 | 1 | `_block_reason`: only active owner cannot be demoted/deactivated (INV) |
| :270 | 1 | email field editable only for STAFF target |
| :356,359 | 2 | role page is a binary toggle owner <-> staff |
| :373 | 1 | promoting to owner needs confirm checkbox |
| :387 | 1 | success text "Now an owner / staff member" |

### apps/shop (all `settings.*`; money settings)
| File:lines | n | What |
|---|---|---|
| services/_common.py:10 | 1 | import is_owner |
| :25,26 | 2 | `require_owner` service guard |
| :41 | 1 | `lock_settings` re-reads `role=OWNER, is_active` under row lock (A19). Must become a capability re-read inside the transaction |
| services/settings.py:179 | 1 | update_shop_info: `settings.shop` |
| services/settings.py:328 | 1 | update_payments: `settings.payments` |
| services/shipping.py:84 | 1 | update_shipping: `settings.shipping` |

### apps/storefront (all KIND = customer vs everyone else; none becomes a capability)
| File:lines | n | What |
|---|---|---|
| coupon_context.py:29 | 1 | dict key "customer" (pricing identity), not a role check by itself |
| decorators.py:28 | 1 | `is_customer`: live customer only (account pages) |
| templatetags/wishlist_tags.py:16 | 1 | wishlist owner hash only for customers ("" for staff/guest) |
| views/checkout.py:127 | 1 | `_customer`: staff check out as guests |
| views/checkout.py:303,320 | 2 | context key "customer" (saved addresses); follow from :127 |
| views/contact.py:90 | 1 | prefill name/email for customers only |
| views/wishlist.py:86 | 1 | wishlist API 403 `not_customer` for owner/staff |

### templates
| File:lines | n | What |
|---|---|---|
| portal/home.html:21 | 1 | owner block: needs review, rate jumps, today's profit |
| portal/users/_row.html:9,14 | 2 | `role != 'owner'` tone; pill "Owner"/"Staff" (a custom role would show "Staff") |
| portal/users/form.html:36,52 | 2 | same pill; "Make staff"/"Make owner" link |
| storefront/partials/header.html:28 | 1 | customer -> account icon; any other logged-in user -> "Staff portal" link |
| storefront/partials/mobile_menu.html:23,34 | 2 | customer account links |

Line totals by area (= 175): apps/accounts 89, core 2, notify 7, portal 54, shop 7, storefront 8, templates/portal 5, templates/storefront 3.
`accounts/middleware.py:20` (1 line): `_is_customer` drives the 7-day customer session, `Cache-Control: private`, and the customer-only allauth guard. INV; team keeps the 12 h default.

## 2. Hidden role logic (not or only partly in the TSV)
| Where | What | Consumers |
|---|---|---|
| portal/views.py:26 `owner` | `portal_selectors.home_counts(owner=)` (orders/portal_selectors.py:276-298: rate_jumps queried only for owner; :272 needs_review computed for all, shown to owner) | home.html:21-27; `owner_selectors.profit_between` (views.py:53-56) |
| portal_tags `portal_nav` | `menu.groups_for/bottom_bar_for/quick_add_for(role)` take the role **string** | base.html (44-84), sidebar.html (incl. group item count), bottom_bar.html:19 (more + quick-add sheets) |
| `User.get_role_display` | shows the role name from choices | partials/bottom_bar.html:33, partials/profile_menu.html:7 |
| `data-totals` = `is_owner` | templates/portal/purchases/form.html:24 -> static/portal/stock.js:123 (money totals in JS). purchase_returns/form.html:20 sets it always (route owner-only) | stock.js:100-135 |
| `is-staff` CSS class = `not is_owner` | suppliers/list.html:38 | static/portal/stock.css:1132-1151 (column layout depends on owner columns) |
| `language.is_staff_role` | used by accounts/forms.py:76, `language_of` (middleware, shop_alerts, invite/reset mails) | literal owner/staff |
| `auth_layout` | accounts/context_processors.py | templates/allauth/layouts/base.html:1 |
| `user_edit_token` | includes role | team/forms EditUserForm |
| Login / createsuperuser | managers.py, adapters.py | - |
| `is_owner` in templates (other partitions) | 28 template files, 71 lines in all (counter, coupons, damaged, orders/_request, products, purchases, returns, stock, suppliers) | S2-S4 to cover; the context variable is named `is_owner` almost everywhere |
| `is_portal_user` / `is_owner` in services of other apps | catalogue, content, marketing, orders, stock `_common`/rules/details_selectors | S2-S4 |
| Stored settings history | `stock/services/credit.py:57` stamps SYS voids with "first active owner"; `content/selectors.py:19` owner list | INV: needs an owner to exist |

Static JS (`static/portal`, `static/shared`): no role reads; only ARIA `role=` attributes. The only role-driven JS switch is `data-totals`. `integrations/`, `apps/audit`: no role logic (audit stores actor id only). `apps/core/services.py:73-83` watchdog: recipients = owner chats + `OWNER_ALERT_EMAIL`.

### Alert recipients by role (includes other partitions)
| Who | Where |
|---|---|
| owners only | notify/selectors.py:23, notify/shop_alerts.py:63, orders/services/_common.py:182, stock/tasks.py:120 |
| owner + staff | orders/services/_common.py:187, orders/emails.py:178, stock/tasks.py:77 (low-stock digest) |
| env address | OWNER_ALERT_EMAIL (base.py:211, required in prod.py:24) |
A custom role that may not see orders would still receive order alerts and the digest if these stay "role != customer".

## 3. Must NOT become configurable (invariants)
1. At least one active owner: `_guard_last_owner`, `_lock` + `_owners_other_than`, `set_active`, `_block_reason`; Owner role locked, cannot be edited/deleted/emptied.
2. Nobody changes own role or deactivates self (`SelfChangeError`). Extend: nobody edits the capabilities of the role they hold.
3. Django admin (`is_staff`, `has_perm`, `has_module_perms`, OwnerAdminSite, DB check) = system Owner only. Never derived from a capability.
4. Customer vs portal separation: Google sign-in customers only, team e-mail refused, wishlist/checkout/account pages customer only, erasure customers only, `_lock` refuses customer targets, portal views 403 for customers, anon -> login. No role can be given to a customer.
5. Reauth (300 s) on user management, payments and shipping settings POSTs; new role editor and assignment need it too. Customer reauth stamp customer-only.
6. Sessions: customer 7 days, everyone else 12 h idle (SESSION_COOKIE_AGE), keyed on kind=customer.
7. `create_owner` / `createsuperuser` CLI bypass actor checks (bootstrap/recovery).
8. SYSTEM actor has all capabilities.
9. Activity log labels: customers by number only.
10. Money: PayPal verification gate (D0006) is not a role.

### Escalation rules needed when `users.manage` becomes grantable (all safe today only because it is owner-only)
- `update_user` can change a non-owner's e-mail, then "send reset link" goes to the new address = account takeover. Require actor caps >= target caps for edit, e-mail change, reset link, (re)activate, role change.
- `add_staff` / assign: assigned role caps must be a subset of actor caps; Owner role assignable by owners only.
- Role editor: may add/remove only capabilities the actor holds; editing a role affects all its members (lock role rows; re-check actor inside the transaction like `_lock` / `lock_settings`).
- `activity.view`, `settings.payments`, `users.manage` are high-sensitivity; consider owner-only (not grantable).

## 4. Data model risk and recommendation
Custom roles stored in `User.role` break: DB checks (models.py:60,64), max_length=10, `Role(actor.role)` in history.py:114, `get_role_display`, TEAM_ROLES / team_member / activity people / telegram link / private_media / language / auth_layout literal tuples, `email_editable == STAFF`.
**Recommendation:** keep `User.role` as the account kind (owner / staff / customer, unchanged) and add a nullable FK `staff_role` (required for kind=staff, null otherwise, DB check). Owner = all capabilities in code, no query. All KIND checks stay untouched; only CAP checks change. This also keeps rollback simple.

## 5. Per-request cost
- `request.user` is Django's lazy user: a request with a session costs 1 session query + 1 user query (DB sessions), cached on the request. It is evaluated on **every** request with a session, storefront included (SessionPolicyMiddleware, CustomerAuthGuard when resolver matches). PortalLanguageMiddleware reads it on /portal/ and /accounts/. Anonymous without a session cookie: 0. AuditContextMiddleware is lazy.
- Role today = a column on the user row: 0 extra queries everywhere. No role caching exists.
- Capabilities: load lazily, once per request, memoised on the user object; skip for customers, anonymous and owners; no cross-request cache (the only cache is DatabaseCache = a query anyway, and revocation must apply on the next request). Store caps on the role row (array/JSON) so one query suffices.
- Do **not** solve it by swapping the auth backend class paths for a `select_related` backend: the session stores the backend path, so existing sessions would be logged out (verify with Django docs before deciding).
- Query budgets (grep counts): apps/portal/tests: 8 exact `django_assert_num_queries`, 27 `max`, 36 `CaptureQueriesContext` blocks, in 32 files. apps/storefront/tests: 3 exact, 10 max, 20 capture, 17 files. Staff-client exact budgets break with +1: test_online_badge.py:157 (4 queries: session, user, marker, COUNT; also the poll endpoint runs every few seconds), test_counter_paypal_pages.py:312 (7). test_banner_pages.py:141 (9, owner: unaffected if owner needs no query). Max budgets with staff (home 12, order detail 26, orders list 12, deliveries 10, counter 8, record payment 8, stock card 16 ...) may be at the limit: parity phase should measure. test_shell.py:91 (storefront context processor 0 queries) must stay.

## 6. Tests
- `part-tests.tsv`: 482 lines in 125 files in all. In S1-type areas (accounts, audit, core, notify, shop, storefront, tests/, portal shell/team/settings/activity tests): 293 lines in 57 files.
- By app (all partitions): accounts 135 lines/20 files, portal 117/25, orders 85/14, stock 30/15, notify 28/4, storefront 18/12, payments 16/12, content 12/6, e2e 11/7, audit 8/2, shop 8/2, others small.
- Status asserts repo-wide: 446 lines assert 403 or 302; 163 of them assert 403, in 54 files.
- Fixtures: the single factory is root `conftest.py` `make_user` (owner -> `services.create_owner(force=True)`, staff -> `services.create_staff`, customer -> `create_user(role="customer")`); `owner/staff/customer` fixtures in conftest.py of accounts, catalogue, marketing, orders, shop, stock. So if `create_staff` assigns the seeded Staff role automatically, most tests keep working. The seeded Staff role must exist in the test DB (data migration; watch `transactional_db` / e2e flushes, which drop migration data).
- Key parity tests in area: portal/tests/test_portal.py (menu by role, owner-only 403), test_users_pages.py (21 user creations, 43 TSV lines), test_settings_pages.py, test_activity_pages.py, test_home.py, test_placeholder_routes.py (customer 403 per route), accounts/tests/test_team_services.py (35 lines), tests/test_actors.py.

## 7. Doc vs code notes
- BRD 04 §4 says staff may cancel unpaid orders, see sales reports etc.; BRD 08 says reviews hiding "staff if allowed". The parity test must follow the code, not the BRD.
- menu: Coupons list is ALL but "New coupon" quick add is owner-only (separate view/create powers: `marketing.coupons_view` vs `marketing.coupons`).
- Every ALL menu item (orders, deliveries, returns, customers, reviews, counter sale, products, stock, purchases, suppliers, damaged, coupons, 5 reports, telegram) needs a view capability too, or a new restricted role would see them all.
