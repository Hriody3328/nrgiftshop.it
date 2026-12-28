# plan-027 v1.0: adversarial review (architect, 2026-12-28) — verdict: NOT build-ready

Main-session checks in code: no time-machine / freezegun in pyproject (only pytest-cov) ✔; `transitions.py` has "system"
rows (:78, :80, :83, :94, :98-100) and guards (:145, :164), `apply_transition` computes the role itself (:261) ✔;
46 files use `transaction=True` / `live_server` ✔. **Correction to 7(b):** allauth's default `set_password` calls
`user.save()`, but our `apps/accounts/adapters.py:68` override already writes only the password on a locked fresh row; the
deploy.md shell `u.save()` path is still real.

1. **Blocker — no completeness measure for states.** §5 "green when … a hand check" (3 mutations); §8 relies on manual
   world review. Missing states (examples): PayPal capture/refund in flight; option A/B/C × method × deposit-in;
   `pin_blocked`, expired C order, Cancelling with/without ledger rows, `customer_verified`, `manual_confirm` off; Tax Free
   added after 7 days and each state; return outside window / non-returnable item; refund part failed/unknown;
   supplier-payment allocation; priced and unpriced variant; `users/<id>` targets self, a second owner, an inactive owner.
   Missed code: `apps/orders/actions.py:118-200`, `views_actions.py:61,233,277-283`.
   Fix: run the harness under coverage and fail Phase 0 unless every inventory production line runs in both an owner and
   a staff cell; record each role flag's value via the `template_rendered` signal and require both True and False;
   automated mutation sweep over ≥ 50 inventory lines, every mutant must fail the harness.
2. **Blocker — one-request cells cannot reach the "cancel paid" gates; redirect-after-POST results look the same.**
   `order_act` (views_actions.py:257-287) handles 12 actions by a POST field; success and refusal both 303 to the same
   target + a message (214 `messages.*` calls in apps/portal); owner actions and the money panel need one-time keys /
   a signed `issued` from an earlier GET; `on_commit` in settings, banners, offers, catalogue.
   Fix: "flows" (ordered requests, one savepoint, one client: GET then POST with the key, StaleOrder fallback, reauth then
   confirm); a payload per POST-field value (`order_act` × action × order state, money panel × operation, verified
   grant/revoke); record `get_messages()` text, `mail.outbox`, fake Telegram / PayPal / Sendcloud calls; each cell inside
   `captureOnCommitCallbacks(execute=True)`.
3. **Blocker — recorded values not deterministic.** Clock not frozen (Home "today", Tax Free month, month spend, D3 24 h,
   expiry); every static link carries `?v=<digest>` (`apps/core/templatetags/core_tags.py`) so CSS edits change every
   fingerprint; random media names and `coupon_generate_code`; process caches (Site, ContentType) cost extra queries in
   the first cell; SAVEPOINT/RELEASE counted. Fix: add time-machine, pin the world to a fixed mid-month instant, set DB-
   filled timestamps explicitly; strip `/static/`, media URLs, `v=`; normalise random tokens; clear caches / warm up per
   cell; exclude SAVEPOINT/RELEASE; record writes as (verb, table) from captured SQL; parametrise per route for `-n`.
4. **Major — freeze rule contradicts the plan.** AST table keyed on function names; Phase 1 helpers and WP6 removing
   per-app `require_owner` change names; Phase 2 adds routes, a Roles link and new 403 text. Fix: key frozen outcomes on
   url names and on public entry points that exist at Phase 0; new entries in a separate additive file + a script that
   checks existing entries unchanged; define and review the allowed Phase 2 diff.
5. **Major — scans cover too little.** Service AST covers `apps/*/services*` + `rules.py` calls only; misses
   `orders/actions.py`, `transitions._staff_only_unpaid`, `details_selectors.access_for`, `return_selectors`,
   `customer_list_selectors`, `marketing.selectors.code_for_viewer`, stock `clean_stock_params`, `orders/emails.py:178`,
   `stock/tasks.py:77`, `notify/*`, and attribute/filter checks (`.role ==`, `Role.OWNER`, `role__in`). Route walk is
   `portal/` only; misses the allauth layout (`accounts/context_processors.py:15`), login redirect, `/admin/`, storefront
   header, checkout and wishlist API, session length, portal language. Fix: scan all non-test modules under apps/ for
   those calls and attributes; a small probe set for the non-portal pages.
6. **Major — WP1 cannot pass its own gate.** WP1 adds CHECK + trigger but `ensure_system_roles` and the refresh go into
   `apps/accounts/services.py` (WP5); 46 transactional files flush `accounts_staffrole`. Fix: move those edits into WP1;
   autouse root-conftest fixture calling `ensure_system_roles` for transactional tests (covers `create_user(role=STAFF)`
   and `.update(role="staff")`); trigger raises a clear error when the Staff row is missing.
7. **Major — trigger can widen a user or undo a demotion.** (a) "Staff with NULL role → Staff" also on UPDATE widens a
   narrow user on any stray `staff_role=None`; (b) a full-row save of a user loaded before a reassignment writes the old
   `staff_role_id` (e.g. deploy.md:74 shell `u.save()`); (c) `AFTER UPDATE OF capabilities` fires on any full role save and
   locks every member; (d) deadlock: `change_role` locks all owners in `_lock` (services.py:269-274) then FOR SHARE on
   Staff in the trigger, while a role edit locks role then owner actor. Fix: auto-assign only on INSERT or when OLD.role
   <> 'staff', else raise; keep OLD.staff_role_id unless a `SET LOCAL` flag set by the role services is on; `WHEN
   (OLD.capabilities IS DISTINCT FROM NEW.capabilities)`; lock the target StaffRole before `_lock`.
8. **Major — `acting_role` and SYSTEM.** transitions.py:78, 80, 94, 98-100, 145, 164 have "system" rows/guards;
   `apply_transition` computes the role (:261), the plan needs an undefined signature change; `has_cap(SYSTEM)` = yes.
   Risk: SYSTEM mapped to "owner" makes `_confirm_money` refuse option-A auto-confirm (D0006 path) and lets SYSTEM start a
   cancel. Fix: `apply_transition(..., unlock_cap=None)`; SYSTEM keeps `actor_role`; only staff kind is upgraded, only on
   rows :85/:86 and :95/:96; name the key for each `owner` use in `actions.py` (:123 needs cancel_paid AND
   payments.review; :162; :172-186; :200).
9. **Major (Phase 2) — sock-puppet accounts by a delegated user manager.** `add_staff` invites any address
   (services.py:349-388); `forbid_own_order` (_common.py:85) checks only the actor's own account/email. Fix: only owners
   create accounts, or a non-owner's new account stays inactive until an owner approves; Telegram alert to owners on every
   team/role change by a non-owner; when an owner narrows a manager, list the users that manager created or assigned;
   users whose role holds a (G) key are owner-only targets.
10. **Major — AC8 / AC15 do not prove narrow roles see less.** AC8 only checks 403 / PermissionDenied; many keys act
    inside a page (personal codes, Customers totals, supplier money, return cost/money block returns/views.py:71-92,
    activity block, sorry-coupon link, history links). AC15 contradicts D3 (staff see cost of their own fresh purchase
    without `costs.view`, rules.py:35-39). Dependencies enforced only in the editor. Fix: minimal-role sentinel run with
    PII and money sentinels per key; carve D3 out of AC15; `has_cap` requires a key's dependencies.
11. **Minor — guard semantics.** `require_cap` is any-of only; `stock_price` needs products.price AND costs.view, collect
    needs payments.record AND orders.fulfil: add an all-of form. `required_caps` cannot express keys picked by a POST
    field: list those routes.
12. **Minor — rollback and startup order.** `migrate accounts 0005` must run with the new code (old code lacks 0006-0008);
    deploy.md:50 restoring the pre-deploy dump loses orders since the deploy, prefer keeping the schema; `tick` and
    `watchdog` can start new code before `web` migrated: make them wait for migrations.
13. **Minor — test edits missing from the allowed list:** `tests/test_actors.py:9-10` (re-export identity),
    `test_portal_selectors.py:276,346` (`state(role=)`); `require_cap` must run the kind check first so today's messages stay.
14. **Minor — sentinels:** match thousands separators, decimal commas and raw values; derive stock value / at-risk
    sentinels from the world.
15. **Minor — process:** working tree not clean (`apps/payments/services/reconcile.py` modified): Phase 0 freezes on a clean
    commit; build WPs 2-5 in separate worktrees; WP3 and WP5 both claim the digest recipients (`stock/tasks.py`).
16. **Note — layering:** `.importlinter` layers hold; `core` below `accounts` so `private_media` needs an allow-list entry.
    Phase 2 makes texts untrue: "Price set by the owner", "The owner refunds the money".

## Re-review of v1.1 (architect, 2026-12-28) — verdict: NOT build-ready (text fixes only, no design change)
A1 resolved (§5.6; mutation rule unmeetable, see N2) · A2 resolved · A3 partly (N4) · A4 partly (N8) · A5 resolved ·
A6 resolved · A7 resolved (flag gaps N5) · A8 resolved · A9 resolved · A10 resolved in text (matrix size N3).
- **N1 Major — undeclared-view middleware vs merge order.** WP5 owns `CapabilityDeclaredMiddleware`; views still on
  `require_role` carry no `required_caps`; `MIDDLEWARE` is in `config/settings/base.py`, owned by no WP. If WP5 merges
  before WP2-4 every unconverted view is 403. Class-based views: `as_view()` does not copy class attributes; read
  `view_func.view_class`. Fix: WP1 makes `require_role` / `RoleRequiredMixin` record a declaration, or switch the
  middleware on only in WP6; assign `base.py` to one WP.
- **N2 Major — no mutant can catch a removed re-read.** Stock services check the actor early and again via `fresh_actor`
  under the lock (`stock/services/refunds.py:93,104`, `supplier_payments.py:208,221`, `returns.py:162,174`); removing the
  re-read gives the same denial with fewer queries (`<=` accepts). Fix: service actors "owner demoted in the DB after load"
  and "staff deactivated after load" (pattern `test_t6_actor_demoted_after_the_request_began`); reviewed "equivalent
  mutant" only with a written reason; run each mutant only against the entries the §5.5 scan maps to its line, own
  `TEST_DB_NAME`, `--reuse-db`.
- **N3 Major — run cost not feasible.** §5.4 rebuilds the §5.1 world in each of 195 per-route tests × 3 runs + coverage +
  ≥ 50 mutants + leak matrix 68 keys × 2 roles. Fix: build the world once per worker inside a module/session transaction
  rolled back at the end, each cell in a savepoint; parity suite as its own pytest run on its own test DB; leak matrix runs
  every GET / export / fragment per key, POSTs and flows only on the routes of that key and its dependents.
- N4 Minor — fully frozen clock: equal `created_at` ties can reorder after a Phase 1 query change; Phase 2 "newer than the
  issue time" never passes when equal. Fix: time-machine `tick=True` from the fixed instant or tie-breakers; `>=` + counter.
  DB clock only in number functions (`orders/0001`, `0012`, `stock/0006`, `0011`), already normalised; D3 fine.
- N5 Minor — read the flag with `current_setting('nr.role_assign', true)`; `SET LOCAL` outside a transaction does
  nothing: helper asserts `in_atomic_block`; role services compare `staff_role_id` after refresh and raise on mismatch.
- N6 Minor — migration 0007 writes an ActivityLog row but the table is append-only (`audit/0002`): reverse must not
  delete it; depend on the audit app; the `0005` round trip writes it twice.
- N7 Minor — allauth not pinned (`django-allauth[mfa]>=65`): add an upper bound; prefer the suspend/resume of
  `reauthentication_required` (used on the users pages) over raising `ReauthenticationRequired` (middleware handling unverified).
- N8 Minor — store the baseline commit sha in `expected/`, `check_frozen` compares to it; Phase 1 coverage re-run needs a
  fresh scan at HEAD (line numbers in `lines.json` move).
- N9 Minor — the "no `save()` without `update_fields`" test cannot see types and already hits
  `apps/accounts/management/commands/create_demo_customer.py:42`; INSERTs (`managers.create_user`) must be allowed.
- N10 Minor — worktrees need their own `TEST_DB_NAME` and a `.env`; `/checkpoint` only on the plan branch.
  **Main session decision:** `config/env.py` reads `.env` only from the checkout's own BASE_DIR and the project forbids
  copying `.env`, so **no worktrees**: WPs 2-5 run in the main tree with strictly non-overlapping files and their own
  `TEST_DB_NAME` (the pattern used safely in plan-009 fix round 2); the full suite runs once all four are done.

## Confirmation re-check of v1.2 (2026-12-28) — Verdict: build-ready (all new findings Minor)
N1-N9 resolved; N10 safe as written (no worktrees, own TEST_DB_NAME per WP, sweep needs a clean tree).
1. Minor (WP1) — fresh-password nonce keyed by url name loops on allauth resume (`httpkit.py:40-49`,
   `reauthentication.py:95-99`: `resolver_match` stays the reauth view's). Key on the decorated view
   (`__module__` + `__qualname__`) or `resolve(request.path_info)`; test the whole POST → password → replay flow.
   (Same as security F1, found independently.)
2. Minor (WP1) — `add_staff` deadlock: `apps/accounts/services.py:361` `_lock(actor)` locks owner rows before the INSERT,
   whose trigger takes `FOR SHARE` on the Staff role row; a concurrent role edit locks role then users. Add `add_staff`
   (and its assign step) to the §3.2 lock-order list: `ensure_system_roles`, lock the role row(s) `FOR SHARE` before
   `_lock`. (Orchestrator verified :359-361.)
3. Minor (WP1) — after reset `current_setting('nr.role_assign', true)` returns '' not NULL; use
   `NULLIF(current_setting('nr.role_assign', true), '')`, compare to `NEW.id::text`; test assign then save another user.
4. Minor (WP5) — refusal row on a separate connection: in non-transactional tests the actor row is invisible to the other
   connection (`apps/audit/models.py:8` FK), row silently lost. Tests asserting `user.escalation_refused` use
   `transaction=True`; helper logs a lost row at warning, closes the connection in `finally`.
5. Minor (§6, before WP2-5) — shared test files (`apps/portal/tests/test_coupon_pages.py`, `test_offer_pages.py`,
   `test_adjustment_pages.py`, `test_damaged_pages.py`, `test_payments_portal.py`) have no owner. WP5 keeps
   `MenuItem.roles` / `OWNER_ONLY` / `groups_for(str)` working until WP6, which updates those pins.
6. Minor (Phase 0) — world clock: build the world at T, run cells at T + 1 h (else late build rows have `auto_now` after
   the cell's "now").
7. Minor (WP1) — the flag rule must allow `apps/accounts/migrations/*` (same set/save/reset pattern) for later data
   migrations.
8. Minor (§6) — whole-project ruff/mypy/lint-imports trip over sibling WPs; run per-WP files, whole project at the gate.
   Given the no-regression priority: WP2-5 one after another with the harness after each; parallel only when it saves real
   time.
