# Plan 017 — Portal settings forms
Status: approved by the owner 2026-12-11; v2 = v1 + independent adversarial review amendments (section 'Review amendments v2' overrides anything above it). Built in two runs: Build A (shop + money screens), Build B (users / identity) · Created: 2026-12-11 · Requirement: [BRD 04 §3–4](../BRD/04-portal.md), [02 §1–1.1](../BRD/02-orders-payments.md), [01 §6](../BRD/01-storefront.md), [08 §6](../BRD/08-menus.md), [00 Q1–Q4, Q8, Q16, Q22, Q23, Q26, D1, D8](../BRD/00-overview.md) · Decisions D0002, D0006, D0008, D0009 · Architecture [data-model](../architecture/data-model.md) · Feeds plan-003, 004, 005 (WP1 / F13), 008

> **Owns:** the `shop` app (`ShopSettings` singleton, `ShippingMethod`, `CapZone`) and four owner-only portal screens: **Shop info, Shipping, Payments, Users**. They replace the "Coming in plan-008" placeholders.
> **Not in this plan:** order / cart / pricing / deposit logic (plan-005), Telegram link page (built), Activity log page (plan-008), Sendcloud keys (plan-008), storefront display of shop info (plan-003).
> **D0006 holds:** no setting can confirm an order or record money. `auto_confirm_on_deposit` only removes the staff click *after* a verified PayPal deposit (plan-005/006).
> **Id note:** 007–016 are reserved by the ROADMAP for other plans, so this plan takes 017.

## Goal and acceptance criteria

### Functional
| # | Criterion |
|---|---|
| F1 | New app `apps/shop`: `ShopSettings` (one row, DB-enforced), `ShippingMethod` (3 fixed rows: standard / express / pickup), `CapZone` (kind `express\|cod`, CAP). A data migration seeds: free from €60.00; standard €5.90, express €9.90, pickup €0.00; deposit 30 %, minimum €10.00, full-below €0.00 (off); auto-confirm on; pay-later limit €150.00; options A/B/C on; purchase rates include IVA = yes (Q23). |
| F2 | **Shop info** `/portal/settings-shop/`: shop name, legal name, P.IVA, address (street, CAP, city, province), phone, email, opening hours IT/EN, logo (camera or gallery, replace, remove). |
| F3 | **Shipping** `/portal/settings-shipping/`: free-shipping threshold (empty = never free). Per method: name IT/EN, fee, active. Express also has a cut-off time and the Express CAP list. |
| F4 | **Payments** `/portal/settings-payments/`: options A (always on in v1), B (deposit + cash on delivery), C (pay later) on/off; deposit % (0–100), minimum deposit, "full payment when total ≤"; auto-confirm; pay-later limit; COD CAP list; "purchase rates include IVA". Note: changes apply to new orders only. |
| F5 | **Users** `/portal/users/`: list owners and staff (never customers), add staff, edit name / email (staff only) / username / language, make owner / make staff, deactivate / reactivate, send a password-reset link. |
| F6 | Every save writes **one** `ActivityLog` row with old → new values. A save that changes nothing writes no row and shows "Nothing changed." Each settings page links to its History page. The user edit page shows the last 10 changes for that user. |
| F7 | A stale form never overwrites newer data. One stamp per settings page, so saving Shipping never blocks an open Payments form. A stale save returns 409 and keeps the typed values. |
| F8 | Menu items `settings-shop`, `settings-shipping`, `settings-payments`, `users` point to the real pages (URLs unchanged, label `plan-017`). |
| F9 | Login page gets a "Forgot password?" link to allauth's reset page. The reply is identical for known and unknown emails. |

### Security
| # | Invariant (each has a test) |
|---|---|
| S1 | **Owner only, checked twice.** Views: `require_role(Role.OWNER)` (anonymous → login, customer/staff → 403). Every write service takes `actor` and refuses None, customers, staff and inactive owners. Shop models are **not** in the Django admin. |
| S2 | **Last owner and self.** Nobody can demote/deactivate themselves; no change may leave zero active owners. The service locks actor, target and all active owners `FOR UPDATE` in pk order, then re-reads the actor's role. |
| S3 | **Re-authentication.** Every POST on the Users screen needs the owner's password within 5 min (allauth `reauthentication_required`; the POST is replayed after the prompt). |
| S4 | **Password reset without leaks.** Owner-triggered resets use allauth's `ResetPasswordForm` (single-use token). Max one link per user per 60 s. Public reset keeps `PREVENT_ENUMERATION`. `ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False`: unknown addresses get no mail. |
| S5 | **Deactivation is immediate.** The user is anonymous on the next request. Their Telegram link is removed through a new `accounts.hooks.user_deactivated` hook that notify registers in `ready()`. |
| S6 | **Logo upload:** type from content (no SVG), ≤ 5 MB, ≤ 40 MP, re-encoded to WebP (EXIF dropped), random name `shop/logo/<uuid4>.webp`. Old file deleted only after commit. |
| S7 | **No PII in logs.** User actions log ids, role, active flag, language, `has_username`; never email or name. Settings values are logged in full (shop's own public business data). |
| S8 | CSP unchanged: no inline script/style, no `hx-on`. Texts autoescaped; opening hours shown with `linebreaksbr`. |
| S9 | **Money bounds.** `parse_money` in the form; the service re-checks (finite, ≥ 0 or > 0, < 10^8, 2 dp); DB CHECKs back it. |
| S10 | DB rule: option B cannot be on with deposit 0 % **and** minimum €0 (PayPal cannot charge €0). |

### Quality (D0008)
| # | Criterion |
|---|---|
| Q1 | Layers: `shop/models.py` (data + CHECKs), `shop/services/*` (writes, locks, logs), `shop/selectors.py` (reads), `shop/validators.py` (pure). Portal views in `apps/portal/shopsettings/` and `apps/portal/team/` only parse, call, render. No file over ~400 lines. |
| Q2 | import-linter layers: `portal\|storefront > catalogue > notify > shop > accounts > audit > core` (v2: shop below notify; see A18). |
| Q3 | Fixed query counts on every GET (`django_assert_max_num_queries`). Users list does not grow with user count. |
| Q4 | `ruff`, `ruff format --check`, `mypy`, `lint-imports`, `makemigrations --check`, `pytest` all green. |
| Q5 | `apps.catalogue.services._common.SYSTEM is apps.accounts.actors.SYSTEM`. |

### Mobile (D0009)
| # | Criterion |
|---|---|
| M1 | All new pages pass at 360 / 390 / 768 / 1280 px: no horizontal scroll, taps ≥ 44 px on touch, inputs ≥ 16 px on touch, no console errors. |
| M2 | One column on phones. Sticky slim top bar with Save (`button[form=…]`). Keyboards: `inputmode=decimal` money, `numeric` % and CAP, `tel` phone, `email`, `time` cut-off. Errors next to the field. |
| M3 | A second tap on top-bar Save does not submit twice (`portal.js` disable-on-submit also covers `form=` buttons outside the form). |

## Approach (and rejected alternatives)
1. **App `shop`** as named in data-model §1 / plan-005 WP1. plan-005 later only **adds** fields (`ab_expiry_minutes`, `c_expiry_hours`, `max_open_unpaid`, `refused_deposit_default`, `ShippingMethod.cost_to_shop`, `carrier`) with additive migrations.
2. **Layer:** `shop` sits below catalogue, above notify. It imports accounts (actors), audit, core; never catalogue. A future per-category deposit override lives in orders/catalogue.
3. **Singleton:** `id SmallIntegerField(primary_key=True, default=1)` + `CHECK (id = 1)`, seeded by migration; `get_settings()` uses `get_or_create(pk=1)`.
4. **No cross-request cache** (stale money rules across workers). plan-003 reads once per request; plan-005 reads fresh in `place_order` and freezes the result on the order.
5. **Stale edits:** one stamp per page (`shop_info_updated_at`, `shipping_updated_at`, `payments_updated_at`), hidden `loaded_at` (full-precision isoformat), service locks the singleton `FOR UPDATE`, compares, bumps only when something changed. Methods and CAP lists are covered by their page's stamp.
6. **Audit:** one row per save: `action="shop.settings_changed"`, `object_type="shop.settings"`, `object_id="1"`, `data={"section", "changes": {field: [old, new]}, "methods": {...}, "caps": {kind: {"added", "removed"}}}`. Text cut to 200 chars. Users: existing `user.staff_created`, `user.role_changed` (now with `from`), `user.deactivated`, plus new `user.reactivated`, `user.profile_updated`, `user.password_reset_sent`.
7. **Owner helpers** move to `apps/accounts/actors.py` (`SYSTEM`, `Actor`, `is_owner`, `is_portal_user`); `catalogue/services/_common.py` re-exports them.
8. **Money input** reuses `MoneyField` (portal) over `catalogue.services.prices.parse_money`; services check `core.money.MAX_AMOUNT = 10**8`.
9. **P.IVA optional** while Q8 is open. When given: strip spaces and `IT`, exactly 11 digits, not all zeros, valid checksum. Valid test value `12345678903`.
10. **Payment options are three booleans** `option_a/b/c_enabled` (replaces data-model `options_enabled`). A cannot be off in v1 (service rule, no DB constraint). "COD off" = B and C off.
11. **CAP lists** are rows `CapZone(kind, cap)` with `UNIQUE(kind, cap)`, edited as one textarea; service diffs and logs added/removed. **Empty list is fail-closed** (B and C only with Pickup; Express offered to nobody); the page warns.
12. **Users:** new owner actions in `apps/accounts/services.py`. Role/active changes post the *target state* (idempotent). Profile edit carries an edit **token** (sha256 of full_name/username/email/language, 16 hex) compared under a row lock (no new `User.updated_at`).
13. **Passwords:** "New staff" accepts an optional first password; empty → unusable password + reset link by email. For existing users the owner can only **send a reset link**.

**Rejected:** (a) portal-only settings model now, moved to `shop` later (destructive migration + rewrite); (b) key/value `Setting` table (no types or CHECKs); (c) settings in `core` (below accounts, cannot check owners) or `portal` (top layer, lower apps could not import); (d) django-solo (extra dependency; `CHECK (id=1)` is stronger); (e) one `updated_at` for all pages (false 409s); (f) owner sets another user's password (owner would know it).

## Work packages (non-overlapping files)
Order: WP2 `actors.py` first → WP1 ∥ rest of WP2 → WP3 ∥ WP4 → WP5. WP6 any time.

| WP | Files (C create / M modify) | Content |
|---|---|---|
| **WP1 Shop domain** | C `apps/shop/{__init__,apps,models,errors,validators,selectors}.py`, `services/{__init__,_common,settings,shipping}.py`, `migrations/0001_initial.py`, `0002_seed_defaults.py`, `tests/{conftest,test_models,test_validators,test_services_settings,test_services_shipping,test_selectors}.py` · C `apps/core/files.py` (`delete_files_on_commit`), `apps/core/tests/test_files.py` · M `apps/core/money.py` (+`MAX_AMOUNT`) · M `config/settings/base.py` (`apps.shop` between notify and catalogue; `ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS=False`) · M `.importlinter` · M `tests/test_architecture.py` | Models, CHECKs, seed, rules, locks, audit, warnings, history selector. Not in admin. |
| **WP2 Accounts** | C `apps/accounts/actors.py`, `hooks.py`, tests `test_team_services.py`, `test_password_reset.py`, `apps/notify/tests/test_user_deactivated_hook.py` · M `apps/accounts/services.py`, `selectors.py`, `apps/catalogue/services/_common.py`, `apps/notify/apps.py` | Owner-only user lifecycle (S2–S5). |
| **WP3 Portal settings screens** | C `apps/portal/shopsettings/{__init__,forms,views,urls,history}.py`, `templates/portal/settings/{_tabs,_caps,_stale,shop_info,shipping,payments,history}.html`, `static/portal/settings.css`, `apps/portal/tests/test_settings_pages.py` · M `apps/portal/urls.py` (include before catch-all), `apps/portal/menu.py`, `static/portal/portal.js` | Pages F2–F4, F6, F8. |
| **WP4 Portal users screen** | C `apps/portal/team/{__init__,forms,views,urls}.py`, `templates/portal/users/{list,_card,form,confirm}.html`, `static/portal/users.css`, `apps/portal/tests/test_users_pages.py` · M `templates/account/login.html` | Page F5, F9. |
| **WP5 e2e + translations** | C `tests/e2e/test_settings_ui.py` · M `locale/it/LC_MESSAGES/django.po` (+ `.mo` via polib) | E1–E8; IT strings for every new msgid. |
| **WP6 Docs** | M `docs/architecture/data-model.md`, `docs/plan-005/plan.md` (F13 UI in plan-017; WP1 adds remaining fields; `options_enabled` → `option_a/b/c_enabled`), `docs/ROADMAP.md` (plan-017 row) | — |

### Contracts
```python
# apps/accounts/actors.py
SYSTEM; Actor = User | _System
def is_owner(actor) -> bool; def is_portal_user(actor) -> bool

# apps/shop/selectors.py
def get_settings() -> ShopSettings
def shipping_methods() -> list[ShippingMethod]
def cap_list(kind: str) -> list[str]
def warnings_for(section: str) -> list[str]
def settings_history(section: str) -> QuerySet[ActivityLog]

# apps/shop/services/settings.py  (errors: PermissionDeniedError 403, ValidationFailed 422,
#   ImageRejectedError 422, StaleEditError 409)
def update_shop_info(*, actor, loaded_at, shop_name, legal_name, vat_number, address_street,
    address_cap, address_city, address_province, phone, email, opening_hours_it,
    opening_hours_en, logo=None, clear_logo=False) -> ShopSettings
def update_payments(*, actor, loaded_at, option_b_enabled, option_c_enabled, deposit_pct,
    deposit_min, deposit_full_below, pay_later_limit,
    purchase_rates_include_vat, cod_caps, option_a_enabled=True) -> ShopSettings
# apps/shop/services/shipping.py
def update_shipping(*, actor, loaded_at, free_shipping_threshold, methods: Mapping[str, MethodInput],
    express_caps) -> ShopSettings      # error keys "<code>.<field>", "express_caps", "cod_caps"
# apps/shop/validators.py (pure)
normalize_vat_number, parse_caps(text, limit=500), normalize_phone

# apps/accounts/services.py (new; existing unchanged)
TeamError -> NotAllowedError 403, LastOwnerError 409, SelfChangeError 409, StaleUserError 409,
  TooSoonError 409, MailNotSentError (warning), InvalidUserInputError 422
add_staff(*, actor, email, full_name, language, username=None, password=None)
update_user(user, *, actor, expected_token, full_name, username, language, email=None)
change_role(user, role, *, actor); set_active(user, active, *, actor)
send_password_reset_link(user, *, actor, request)   # allauth ResetPasswordForm under translation.override
# apps/accounts/selectors.py (new): team_list, team_member, active_owner_count,
#   user_edit_token, reset_link_sent_recently, user_history
# apps/accounts/hooks.py: register_user_deactivated, fire_user_deactivated, clear_hooks
```

### Routes (all owner only: anonymous 302 login, customer/staff 403)
| Method | Path (name) | Request | Responses |
|---|---|---|---|
| GET/POST | `/portal/settings-shop/` (`settings_shop`) | multipart F2 fields + `logo`, `clear_logo`, `loaded_at` | 200 · 302 "Saved."/"Nothing changed." · 422 · 409 stale banner |
| GET/POST | `/portal/settings-shipping/` (`settings_shipping`) | `free_shipping_threshold`, `<code>-name_it/-name_en/-fee/-active`, `express-cutoff_time`, `express_caps`, `loaded_at` | same |
| GET/POST | `/portal/settings-payments/` (`settings_payments`) | `option_b_enabled`, `option_c_enabled`, `deposit_pct`, `deposit_min`, `deposit_full_below`, `pay_later_limit`, `cod_caps`, `purchase_rates_include_vat`, `loaded_at` | same |
| GET | `/portal/settings-{shop\|shipping\|payments}/history/?page=N` | — | 200 (50 per page) |
| GET | `/portal/users/?page=N` (`users`) | — | 200 |
| GET/POST | `/portal/users/new/` (`user_new`) | `full_name`, `email`, `username`, `language`, `password1/2` | 302 → edit · 422 · re-auth redirect |
| GET/POST | `/portal/users/<id>/` (`user_edit`) | `full_name`, `email` (staff only), `username`, `language`, `token` | 302 · 422 · 409 · 404 |
| GET/POST | `/portal/users/<id>/role/` (`user_role`) | `role`, `confirm=1` (to promote) | confirm page · 302 · 422 · 409 |
| GET/POST | `/portal/users/<id>/active/` (`user_active`) | `active=0\|1` | confirm page · 302 · 409 |
| POST | `/portal/users/<id>/reset-password/` | — | 302 · 409 (too soon / inactive) |

Users POST decorator order: `require_role(OWNER)` → method check → `reauthentication_required`.

### Validation rules
| Field | Rule |
|---|---|
| shop_name | required, ≤ 80, CHECK not blank |
| legal_name / street / city | optional, ≤ 120 / 150 / 80 |
| vat_number | optional; checksum (approach 9); CHECK `'' or ^[0-9]{11}$` |
| address_cap / province | `^[0-9]{5}$` / 2 letters upper-cased; CHECKs |
| phone / email | strip separators then `^\+?[0-9]{6,15}$` / Django validator, lower-cased |
| opening hours | ≤ 500 chars, ≤ 10 lines |
| logo | S6, long side ≤ 800 px |
| free_shipping_threshold | empty = never; else > 0 |
| method fee / name | fee ≥ 0; name_it required ≤ 60; ≥ 1 active method; cut-off only for express |
| CAP lists | tokens `^[0-9]{5}$`, de-duplicated, sorted, ≤ 500; UNIQUE(kind, cap) |
| options | A stays on; at least one on |
| deposit_pct | integer 0–100 (`"30%"` accepted) |
| deposit_min / full_below | ≥ 0 |
| B on | needs deposit_pct > 0 or deposit_min > 0 |
| pay_later_limit | > 0 |
| user | full_name required ≤ 150; email unique (case-insens.), editable for staff only; username `USERNAME_RE`; language it\|en; password optional, equal, Django validators |

## Data / migrations
```text
shop.ShopSettings (one row, id=1; CHECK id=1)
  shop info: shop_name(80,"NR Gift Shop"), legal_name, vat_number(11), address_street, address_cap(5),
             address_city, address_province(2), phone(20), email, opening_hours_it/en(500), logo (null),
             shop_info_updated_at
  shipping:  free_shipping_threshold numeric(10,2) null default 60.00 (null or > 0), shipping_updated_at
  payments:  option_a/b/c_enabled (CHECK a or b or c), deposit_pct smallint 30 (0..100),
             deposit_min 10.00 (>=0), deposit_full_below 0.00 (>=0) true,
             pay_later_limit 150.00 (>0), purchase_rates_include_vat true,
             CHECK not option_b or deposit_pct > 0 or deposit_min > 0, payments_updated_at
shop.ShippingMethod: code UNIQUE (standard|express|pickup), name_it, name_en, fee (>=0),
  cutoff_time (express only), active, sort, updated_at
  seed: standard 5.90 · express 9.90 · pickup 0.00
shop.CapZone: kind (express|cod), cap ^[0-9]{5}$, UNIQUE(kind, cap); seed: none
```
Migrations `shop/0001_initial` (generated) and `0002_seed_defaults` (RunPython, reverse no-op). No change to accounts, notify, catalogue, portal models. Run on local dev and e2e DBs only; ask before any shared DB.

## UI (phone layout at 360 px)
Shared: sticky slim `.p-edithead` (back, title, Save `button[form=<id>]`), chips row `_tabs.html` (Shop info · Shipping · Payments · Users), cards in one column, two columns from 1024 px, fields via `portal/products/_field.html`. No new JS (logo preview reuses `[data-imgbox]`).

| Page | Phone layout | States |
|---|---|---|
| Shop info | History link · cards Shop, Address, Contact, Opening hours, Logo | Save disabled while busy · first-run hint (Q8) · 422 under fields · 409 `_stale.html` banner with Reload, values kept · "Saved."/"Nothing changed." |
| Shipping | Free-shipping card · 3 method cards (name IT/EN, fee, active; Express: cut-off + CAP textarea with count) | warning "Express is on but has no CAPs" · 422 per field |
| Payments | note "applies to new orders only" · Payment options (A "Always on", B, C) · Deposit · Pay later · COD area · Accounting (IVA) | warning on empty COD list · 422 (B with 0 %/€0) |
| History | cards: date · who; lines "Deposit %: 30 → 35"; pager | empty "No changes yet." |
| Users list | "+ New staff" · cards (avatar, name, email, role/active pills, "You", last sign-in), inactive last | hint when only the owner exists |
| New / Edit user | Profile card (language segmented) · New: first-password card · Edit: Access card (reset link, role, deactivate; reason line for self/last owner) · Recent changes | re-auth prompt · 422 · 409 · mail-failure warning |
| Confirm role / active | `.p-confirm`, consequences, "I understand" tick to promote, stacked buttons | 422 without tick · 409 with reason |

## Risks
- **Security:** privilege escalation via "Make owner" (owner-only twice, re-auth, confirm tick, log); lock-out (last-owner rule under row lock); staff email takeover (email change and reset need re-auth); reset spam (60 s per user, no mail to unknown); Host-header poisoning (`ALLOWED_HOSTS`); logo (S6); Telegram alerts to former staff (hook; plan-008 must filter `is_active` owner/staff because `notify()` falls back to email).
- **Money:** settings never change existing orders (plan-005 freezes them); CHECKs block €0 deposit with B, > 100 %, negatives, no options; empty CAP list is fail-closed.
- **Performance:** settings GET ≤ 4 domain queries; users list 1 query + count; synchronous reset email acceptable.
- **Compatibility:** menu URLs unchanged; existing accounts signatures unchanged; `SYSTEM` moved + re-exported (identity test); `portal.js` change also affects the product-edit Save, so the product e2e suite must stay green; plan-005 must use `option_a/b/c_enabled`.
- **Library:** only public allauth API; POST replay after re-auth is internal behaviour (test W3). context7 was not available to the architect; allauth 65.23.1 APIs were checked in the installed package. Django 6.1 `CheckConstraint` regex lookups were not re-checked in docs (test T3 covers them).
- **Other:** WebP logo not shown by some mail clients (plan-009/015 make a PNG copy); orphaned logo file if the transaction rolls back (low); seed rows vanish in `transactional_db` tests (fixture calls `get_settings()` and creates methods).

## Verification
**Unit/integration** (`apps/shop/tests`, `apps/accounts/tests`, `apps/portal/tests`, `tests/test_architecture.py`):
- T1 singleton · T2 seed · T3 every CHECK/UNIQUE · T4 P.IVA (`12345678903` ok, `IT 123 456 789 03` normalised, `12345678901` and zeros refused) · T5 `parse_caps` · T6 owner-only on all services · T7 stale (and independent stamps) · T8 audit exact old/new, no-op writes nothing · T9 payment rules · T10 shipping rules + CAP diff · T11 COD vs express lists independent · T12 logo (WebP, SVG/oversize refused, old file deleted on commit) · T13 normalisation · T14 history filter + query count · T15 not in admin.
- U1 owner-only · U2 last owner (even by SYSTEM) · U3 self change · U4 demoted actor · U5 promote/demote flips `is_staff`, logs `from` · U6 deactivate unlinks Telegram, idempotent · U7 deactivated user's session ends · U8 `add_staff` with/without password, duplicates · U9 stale token, log JSON has no `@`/name · U10 reset link (1 mail, 2nd within 60 s refused) · U11 `team_list` excludes customers, fixed queries · U12 public reset same reply known/unknown, unknown → 0 mails · U13 `SYSTEM` identity.
- V1/W1 role matrix on every route · V2 `loaded_at` present · V3 valid POST · V4 `1,240` → 422 · V5 stale 409 keeps values · V6 missing `loaded_at` 422 · V7 logo upload · V8 menu links real, staff menu hides them · V9 CSP / no inline code · V10 query caps · V11 history "30 → 35" · W2–W9 users flows incl. re-auth replay (W3) and 404 for customer/unknown ids · architecture test catalogue < shop < notify.

**e2e** `tests/e2e/test_settings_ui.py` (marker `mobile`): E1 layout at 4 widths on all new pages · E2 deposit 30→35 save, reload, history, restore · E3 two tabs, second save → 409 · E4 Express fee `10,90` → `10.90` · E5 COD CAPs good/bad · E6 add staff with re-auth, deactivate, reactivate · E7 double tap on Save · E8 staff sign-in sees 403 on settings/users and no Settings menu.

**Commands**
```bash
.venv/Scripts/python.exe manage.py check
.venv/Scripts/python.exe manage.py makemigrations --check --dry-run
ruff check apps tests && ruff format --check apps tests
.venv/Scripts/python.exe -m mypy
.venv/Scripts/lint-imports
.venv/Scripts/python.exe -m pytest apps -q -p no:cacheprovider
# e2e on a separate port with the e2e DB (see .x/RESUME.md 2026-12-11)
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py migrate
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py runserver 8001 --noreload
E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python.exe -m pytest tests/e2e -m mobile --browser-channel chrome
```
**ui-verifier:** at 360/390/768/1280 px, owner signed in: payments save + history; shipping `10,90` + empty-CAP warning; shop info logo upload/remove and bad P.IVA; users add / deactivate / reactivate; own card has no demote/deactivate; staff sees no Settings items and gets 403 by URL; Lighthouse mobile on payments (report only, Accessibility ≥ 90).

## Owner questions (none block the build; default shown)
1. Q8 company data: also PEC, REA, codice fiscale, share capital? (Default: not now, plan-015.)
2. COD and Express CAP lists: Florence city only or nearby towns too? (Default: empty = fail-closed.)
3. Express cut-off time? (Default: none.)
4. Can "Pay in full (PayPal)" ever be switched off? (Default: no.)
5. More than one owner allowed? (Default: yes, with password check and confirm tick.)
6. New staff: owner may type a first password or leave empty to email a link; existing users get only a reset link. OK? (Default: yes.)
7. Do all staff have an email address? (Default: required.)

## Hand-off to later plans
- **plan-003:** context processor `shop_settings` (one `get_settings()` per request) for footer, announce bar, logo.
- **plan-004:** copy `purchase_rates_include_vat` into the purchase when entered (Q23).
- **plan-005 v2.1:** WP1 becomes "add remaining fields"; use `get_settings()` in `place_order` without caching; CAP lookup via `CapZone.objects.filter(kind=..., cap=...).exists()`.
- **plan-008:** alert recipients must be active owners/staff; Activity log page can reuse `shop.selectors.settings_history`.
- Suggestions (not in this plan): point catalogue's `delete_files_on_commit` at `core.files`; move `MoneyField` to `apps/portal/fields.py`; live deposit example on Payments; owner Telegram alert when payment settings change.

## Review amendments v2 (2026-12-11, independent architect review; these OVERRIDE the text above)

### Build split (A25)
- **Build A** (money settings): `accounts/actors.py` + SYSTEM move, WP1 (shop domain), WP3 (Shop info, Shipping, Payments, History pages), WP5 e2e E1–E5 + E7 for those pages, WP6 docs. The Users menu item stays a placeholder; `_tabs.html` uses the menu item `.url` (no reverse of `portal:users`).
- **Build B** (identity): team services, hooks, deactivation/session end, reset + invite mail, `/accounts/email/` closure, WP4 Users screens, auth-page templates, E6/E8. Own review/fix loop and checkpoint.
- Sequential: WP3 then WP4 (no parallel edits of `apps/portal/urls.py`). WP2's reset tests run after WP1 (needs `ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS=False`).

### Build A changes
- **A4 Deposit (replaces S10):** CHECK `NOT option_b_enabled OR deposit_min >= 1.00` (floor is owner question 9, default €1.00). `warnings_for('payments')` shows "Example: €60 order → deposit €X · on delivery €Y" and warns when the €60 example deposit is under €5 or `pay_later_limit` > €1,000. Hand-off to plan-005: `deposit = min(total, max(round_half_up(total × pct / 100), deposit_min))`; `total ≤ deposit_full_below → deposit = total`; never 0.
- **A5:** F4's "new orders only" is true only if plan-005 copies `auto_confirm_on_deposit` onto the Order at placement and `on_payment_recorded` reads the order copy. plan-005/006 never re-check `option_*_enabled`, CAP lists or `pay_later_limit` for existing orders (WP6 writes this into plan-005).
- **A6 Checkout lock-out / D1:** service rule: at least one of Standard / Pickup active, or Express active with ≥ 1 CAP. Warning "N COD CAPs are not in the Express list (B/C impossible there, D1)" + test T10b. Hand-off: B/C allowed iff pickup, or express AND cap ∈ express_caps ∩ cod_caps.
- **A7 CAP input:** textareas have no `inputmode` (iOS numeric pad has no separator), `autocapitalize=off`; separators whitespace / comma / semicolon; hint "one per line or comma-separated"; E5 types two CAPs at 390 px.
- **A9 Menu:** set `path=` on the four MenuItems (like products/categories) so the catch-all can never serve them; update `apps/portal/tests/test_portal.py` (it asserts `item.plan` text for path-less items); add that file to WP3.
- **A17 Re-auth on money:** Payments and Shipping POSTs also use `reauthentication_required(allow_get=True)`; Shop info does NOT (file upload would be dropped on replay). Each Payments save fires `shop.hooks.settings_changed`; notify registers an alert to the other active owners.
- **A18 Layers:** `portal|storefront > catalogue > notify > shop > accounts > audit > core`; shop talks to notify only through `shop.hooks`; update `.importlinter` and `tests/test_architecture.py`.
- **A19** After locking the singleton, `update_*` re-reads `User.objects.filter(pk=actor.pk, role=OWNER, is_active=True).exists()`; each service saves only its section's fields (`update_fields`).
- **A20** `*_updated_at` NOT NULL default now; `get_settings()` = `ShopSettings.objects.get(pk=1)` (selectors never write); model defaults = seed values; pytest fixture creates the row.
- **A21** `update_payments` takes a `PaymentsInput` dataclass so plan-005 can add an "Order limits" card (expiry minutes/hours, open-order limit, refused-deposit default) without a signature rewrite.
- **A22 Logo:** ≤ 12 MB (`PRODUCT_IMAGE_MAX_BYTES`); the new file is deleted if the transaction raises.
- **A13 Concurrency proof:** T7b parallel Shipping + Payments saves (PostgreSQL threads) keep both. Lock query used for owners in Build B: `User.objects.select_for_update(no_key=True).filter(Q(pk__in=[actor,target]) | Q(role=OWNER, is_active=True)).order_by("pk")` (`no_key=True` because `ActivityLog.actor` is an FK).
- **A24** Test command: `.venv/Scripts/python.exe -m pytest apps tests --ignore=tests/e2e -q -p no:cacheprovider`.
- **A8 Gates:** Lighthouse mobile on Payments and Users list is a gate: Performance ≥ 85, Accessibility ≥ 90.

### Build B changes (identity)
- **A1 / S11 No self-service email change:** `/accounts/email/` answers 404 (route before `include("allauth.urls")`, like signup). `update_user` deletes the user's `allauth.account.EmailAddress` rows in the same transaction. Tests U14 (GET/POST 404), U15 (owner changes a staff email: public reset for the old address → 0 mails, new → 1). Add `config/urls.py` to WP4.
- **A2 First password dropped:** new staff always get an invite link (no `password1/2` fields, so no password can land in the session via the re-auth replay). Owner Q6 default becomes "link only".
- **A3 Sessions:** `set_active(False)` calls `user.set_unusable_password()` (kills every session; old password unusable). Reactivation sends the reset link in the same action; the user must set a new password. Test U7b: deactivate → reactivate → old client session is anonymous.
- **A11** `notify(user=…)` with an inactive user → no row, info log (WP2 modifies `apps/notify/services.py`).
- **A12** Team services refuse role=customer targets and accept only owner/staff. `change_role` saves `role` + `is_staff` in one `save(update_fields=[...])` (does not call `set_role`). Legacy `set_role` / `deactivate_user` get the same last-owner guard (or are renamed `_unsafe_*`, used only by tests / `create_owner`). Test U16.
- **A13** U2b (TransactionTestCase, 2 threads): two owners demote each other concurrently → exactly one succeeds, an active owner remains.
- **A14 Re-auth replay edge cases:** `reauthentication_required(allow_get=True)`; Users forms are full-page posts (never hx-post), explicit `action="{% url … %}"` without query string, no file inputs; every Users GET pops `account_reauthentication_state`; pin `ACCOUNT_REAUTHENTICATION_TIMEOUT = 300` and `ACCOUNT_REAUTHENTICATION_METHODS = ("password","mfa")`. W3 extended: a 422 after replay posts back to the user URL. The first Users POST after every login always prompts (E6 expects it).
- **A15 Invite:** built by a dedicated function (allauth token generator + `get_reset_password_from_key_url`), not `ResetPasswordForm`'s email lookup, so it works for unusable passwords. Hand-off to plan-007: "Continue with Google" rule applies only to role=customer. WP4 adds IT/EN `templates/account/email/password_reset_key_{subject,message}.txt` plus separate `staff_invite_*` templates.
- **A16** Lock target → 60-s check → log `user.password_reset_requested` in a short transaction; send after commit, outside locks; on failure log `user.password_reset_failed` + warning. Timing difference known/unknown on the public reset page is an accepted v1 risk.
- **A23** Hook registration is idempotent; tests snapshot/restore the registry (no bare `clear_hooks()`). Lock-out recovery = `manage.py create_owner --force`. Promote confirm text says "also gets Django admin access".
- **A8** Add the five allauth auth pages (reauthenticate, password reset, reset done, reset key, reset key done) to UI, E1 and ui-verifier at 4 widths.
- Test W10: expired re-auth + POST leaves no `account_reauthentication_state` with a password and creates no user (kept for any future password field).

### New owner questions (defaults adopted unless the owner says otherwise)
8. A reactivated user must set a new password through a link? (Default yes.)
9. Lowest allowed minimum deposit when option B is on? (Default €1.00.)
10. Re-ask for the password on Payments and Shipping saves? (Default yes.)
11. First-password option for new staff? (Default removed; invite link only.)


## Amendment 2026-12-12: no deposit auto-confirm
The owner decided that only a verified **full** PayPal payment auto-confirms an order. `ShopSettings.auto_confirm_on_deposit` was removed (migration `shop.0003`), together with its Payments-page toggle and A5. Deposit (B) and pay-later (C) orders are always confirmed by staff.
