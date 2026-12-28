# Plan 027 — Dynamic roles and capabilities

Status: **v1.5 (G-pre done, §13; build-ready on the owner's word)**, not built · Created 2026-12-28 · approved defaults (owner 2026-12-28) · v1.4 2026-12-28: §1a hard gates; §1a is stricter than any other section and wins where they differ
Catalogue: [capabilities.md](capabilities.md) · Decision: [D0015](../decisions/0015-dynamic-roles-and-capabilities.md) · Inventory: [inventory.md](inventory.md) · Rules: D0006, D0008, D0009, D0011, D0012 · BRD 04 §4, BRD 08
Review 1 (adversarial + security, 2026-12-28) and its re-check are folded in ([Review 1](#review-1-2026-12-28), [Review 2](#review-2-2026-12-28), [Review 3](#review-3-2026-12-28): adversarial **build-ready**, security **buildable**). An independent adversarial review (CLAUDE.md §6) runs again after Phase 1 and Phase 2.

## 1. Goal and acceptance criteria

The owner sees what each role contains, edits the Staff role, creates new roles and assigns one role to each portal user, without breaking anything that works today.

| # | Criterion (each has a test) |
|---|---|
| AC1 | Phase 0 records today's answer of every portal route for every actor, the multi-request flows, the guarded services, the alert recipients and a probe set of non-portal pages, before any production code changes. |
| AC2 | Phase 0 is complete by measurement: every production line of the inventory runs in an owner cell and a staff cell (or is listed with a reason), every role-derived template flag is seen True and False (or listed), and every mutant of a sweep over at least 50 inventory lines fails the harness, except a mutant reviewed as equivalent with a written reason. |
| AC3 | After Phase 1 the harness passes with its frozen entries unchanged; no recorded query count grows; all existing query-budget tests pass with their numbers unchanged. |
| AC4 | No session is lost by the deploy: `AUTHENTICATION_BACKENDS` is not changed. |
| AC5 | The Owner has every capability, including keys added later, without any stored list. |
| AC6 | After migration every staff user is in the system Staff role, which holds exactly the `staff_default` keys (today's powers). |
| AC7 | Every `/portal/` view declares what it needs; a test walks the URL resolver, and at runtime an undeclared portal view answers 403. |
| AC8 | For each capability K: a role with all keys but K and its dependents is refused on K's routes and services, and receives none of K's data; a role with K and its dependencies is not refused. |
| AC9 | Every order, payment, refund, stock, supplier, settings, coupon, offer, content and user / role write service checks its capability or owner rule on the actor **re-read from the database**. Catalogue services check the actor of the request (as today). |
| AC10 | Removing a capability takes effect on the members' next request, and in the services of AC9 as soon as the change commits, with no logout and no cache. Messages already queued are still sent. |
| AC11 | Every password step that exists today still happens for whoever holds the capability; no paid cancel or paid-deposit decision by its key holder is accepted outside the confirm page. |
| AC12 | Nobody can grant, assign or manage what they do not hold; nobody changes their own role or edits the role they are in; only an owner adds or reactivates portal users or changes an email; the last active owner stays. |
| AC13 | Every role create / change / delete, assignment, refused escalation and data migration that changes a role writes an Activity log row. |
| AC14 | No role changes a money invariant: PayPal money only through `record_verified_capture`, own-order ban, append-only ledger, stock and refund guards. |
| AC15 | A role without a data key never receives that data in HTML, JSON, HTMX fragments, error re-renders, Excel, PDF, `data-*` attributes or notifications. **Carve-outs, as today:** (a) D3: the author sees the money of their own purchase for 24 h without `costs.view`; (b) selling prices; (c) "To collect" on Home and Orders is part of `orders.view` (`customers.see_totals` covers the Customers page). |
| AC16 | Roles pages work at 360 / 390 / 768 / 1280 px (no horizontal scroll, targets ≥ 44 px, no console errors), after a boosted click and on direct load. |
| AC17 | **Parity invariant (owner, v1.4).** Until the owner creates a second role or changes the Staff role, every owner, staff user and customer sees and can do exactly what they see and do today, on every page, fragment, export, alert and service, after Phase 1, after Phase 2 and after each deploy. The only exceptions are the listed Phase 2 changes (§5.7), and each of them needs the owner's OK before it is built. |

## 1a. Non-regression contract (owner direction 2026-12-28)

The owner's rule: making roles dynamic must not disturb today's roles and privileges in any way. **No conversion without the harness, and no step forward without full testing.** These rules beat the schedule and every other section of this plan.

**R1 Harness first.** No production file changes until gate G0 is green and the frozen `expected/` files are committed. The order is fixed: G-pre → Phase 0 → G0 → WP1 → G1 → WP2 → G2 → WP3 → G3 → WP4 → G4 → WP5 → G5 → WP6 → G6 → reviews → Phase 2 → G7. Nothing runs in parallel, and no step is skipped "because it is small".

**R2 Plan check before the harness (gate G-pre).** Everything this plan says without having checked it (§11 "Not checked while planning") is checked against the code at the baseline commit before the harness is written:
- line references in capabilities.md and inventory.md;
- the query budgets (online badge 4, PayPal status 7, service counts 31 / 24 / 11, team 9 / 12);
- allauth 65.23 suspend / resume, and the `time-machine` and coverage-context APIs (context7);
- every `User.save()` caller in `apps/`, management commands, `deploy/`, `docker/` and `docs/ops/`;
- every caller of `start_cancel`, `refuse_delivery` and `cancel_held` that is not a view (commands, tasks, scripts);
- every `role` / `is_owner` test the inventory missed (fresh scan at HEAD).

Each wrong claim is fixed in the plan (version bump, change log at the end) before Phase 0 starts.

**R3 Full gate after every step.** Gates G0-G7 each run **all** of the following, on a clean committed tree:
1. `manage.py check`, `makemigrations --check --dry-run`, the migration round trip (from G1 on);
2. whole-project `ruff`, `ruff format --check`, `mypy`, `lint-imports`;
3. the full unit suite;
4. the parity harness, the 2-key matrix slice, `check_frozen`;
5. the full e2e suite;
6. a manual smoke test with a real owner and a real staff account on the dev server, at 360 and 1280 px: Home, an order flow (confirm, ship, record payment), a counter sale, a purchase, stock card, suppliers, the menus.

G0 and G6 run the harness three times in a row, then coverage and the mutation sweep. G6 also runs the full leak matrix. The per-package checks in §6 are only a minimum while a package is being built; they never replace a gate.

**R4 Known failures are frozen too.** G-pre records the baseline: today `test_env_example_lists_every_settings_key` fails, and `test_hostile_input_is_fast[lt]` is flaky under `-n 6` (re-run it alone). Any other failing or newly skipped test blocks the gate, even if it looks unrelated.

**R5 Frozen files are never changed to make a test pass.** A harness difference is either a bug, so the code is fixed, or a gap in the plan, so the build stops (R6). A test that asserts who is allowed or refused is never weakened (§6).

**R6 Fix as you go, and say so.** When a step or a gate shows that the plan is wrong (a missed caller, a missing world state, a wrong budget, a guard in an unexpected place), the fix is made in the same step: in the code, the harness world or tables, or the plan text, with a change-log row. A fix that would change any visible behaviour, or any permission of owner, staff or customer, needs the **owner's OK before it is made**.

**R7 Stop rule.** A red gate stops the build: the next package does not start. If the failure cannot be fixed inside the package, the package is undone. Each package is its own commit on branch `plan-027`, committed with the owner's OK, so `git revert` restores the last green gate.

**R8 Gate log.** `docs/plan-027/gates.md` records each gate: the date, the commit sha, every command, its real result (passed / failed / skipped counts), the known failures, and the manual checks with their widths. A gate without a log entry did not happen.

**R9 `main` stays deployable.** All work is on branch `plan-027`. It is merged into `main` only after G6 and the reviewer, security-auditor and adversarial architect reviews, and only on the owner's word.

**R10 Deploy in two steps, each rehearsed.**
- **Step 1: Phase 1 alone.** It is invisible, and nobody holds a custom role yet. The rehearsal runs first:
  - a copy of the production DB (with the owner's OK; kept only in `.x/.tmp/`, never committed) is restored into a local database;
  - `migrate` runs on it, then the post-migrate check (R11);
  - an owner and a staff account sign in with their old sessions, and the smoke test of R3.6 runs;
  - the rollback is rehearsed (`migrate accounts 0005`, the old code, then forward again).
- Phase 1 then runs in production for a period the owner chooses, with no custom role.
- **Step 2: Phase 2**, with the same rehearsal.
- No deploy happens without the owner's word (§9.5).

**R11 Extra guards for the known risks.**
- `deploy/update.sh` runs a post-migrate check **before** the new containers take traffic, and stops the deploy if it fails. The check passes only if:
  - the system Staff row exists;
  - every staff-kind user has `staff_role`;
  - until Phase 2, every staff user's `capabilities` equals `STAFF_DEFAULT`.
- At G1, the resolver test shows **zero** undeclared portal views before any build with the runtime net (§4) reaches a server.
- At G1, every `User` save path found in R2 runs at least once with the triggers on, in the harness or in an existing test.
- At G4, every non-view caller of a service that gains `confirmed=` is listed and covered.
- CI is red on configuration (§10.9), so gates run locally. Fixing CI is a separate task, done only with the owner's OK.

## 2. Approach and rejected alternatives

**Chosen.** Capabilities are a registry in code. `User.role` stays the **account kind** (owner / staff / customer). A new table `StaffRole` holds the configurable roles; a staff user points to exactly one. The role's keys are **copied onto the user row by database triggers**, so reading them costs no query anywhere, including every existing re-read of the actor. A parity harness freezes today's behaviour before the first change.

| Rejected | Why |
|---|---|
| Django `Group` / `Permission` | Permissions are per model and CRUD ("can change order"), not per business action; `has_perm` is owner-only today and drives the admin; loading needs extra queries. |
| New values in `User.role` | Every `role in (owner, staff)` test would refuse a custom role; DB CHECKs, `max_length=10`, `Role(actor.role)` break. |
| Several roles per user | Not asked; union rules make "what can this person do" hard to read. |
| Roles only in code | The owner asked to edit them. |
| `select_related("staff_role")` in the default manager | Leaks into every `select_for_update()` on User (locks role rows; FOR UPDATE on the nullable side of a join fails). |
| Custom auth backend with a join | The session stores the backend's dotted path; `django.contrib.auth.get_user` ignores a path that is not in `AUTHENTICATION_BACKENDS` (checked in Django 6.1.4 source), so everyone would be signed out. It also would not cover `fresh_actor`, `_lock`, `lock_settings`. |
| Lazy `user.capabilities` query | +1 query per staff request; breaks exact budgets (online badge 4, PayPal status 7, service counts 31 / 24 / 11). |
| Permission cache across requests | Revocation would be late. |
| A stored Owner row | Nothing to store: Owner = the account kind, all keys in code. The Roles page shows it as a locked card. |

## 3. Data and migrations

### 3.1 Models (`apps/accounts/models.py`)

`StaffRole` (table `accounts_staffrole`): `name` (max 60, unique on `Lower(name)`), `description` (max 200, blank), `capabilities` (`JSONField`, default list), `system_key` (`""` or `"staff"`), `created_at`, `updated_at`.
Constraints: unique `system_key` where not empty; `system_key IN ('', 'staff')`; `name` not empty; `lower(name) NOT IN ('owner', 'admin')`; `jsonb_typeof(capabilities) = 'array'`. A trigger refuses DELETE of a row with `system_key <> ''` and any change of `system_key`. The system role's keys and description are editable, its name is not (service rule).

`User` gets:
- `staff_role = ForeignKey(StaffRole, null=True, blank=True, on_delete=PROTECT, related_name="members")`
- `capabilities = JSONField(default=list, db_default=[], editable=False)`: a **derived copy**, never written by application code.

### 3.2 Invariant with `User.role`

| `role` | `staff_role` | `capabilities` |
|---|---|---|
| owner | NULL | `[]` (not read: owner has everything) |
| customer | NULL | `[]` |
| staff | NOT NULL | equals `staff_role.capabilities` |

Enforced by `CHECK ((role = 'staff') = (staff_role_id IS NOT NULL))` and two triggers.

**`BEFORE INSERT OR UPDATE ON accounts_user`** acts only on INSERT or when `role`, `staff_role_id` or `capabilities` differ from OLD (so `last_login`, password and language saves take no lock).

**The flag** `nr.role_assign` holds the **id of the one target user**. It exists so that an ordinary ORM write cannot move a user between roles by accident; it is **not** a security boundary (any SQL session can set it). One helper module, `apps/accounts/role_flag.py`, is the only application code that writes it (a later data migration in `apps/accounts/migrations/*` may write it with the same set / save / reset pattern): it asserts `connection.in_atomic_block` (a transaction-local setting outside a transaction does nothing), calls `set_config('nr.role_assign', '<id>', true)`, saves inside an inner savepoint, and resets the setting to empty in a `finally` outside that savepoint. The trigger reads it as `NULLIF(current_setting('nr.role_assign', true), '')` (after a reset the setting is `''`, not NULL): "flag empty" = that is NULL, "flag matches" = it equals `NEW.id::text`. Test: assign a role, then an ordinary save of another user in the same transaction succeeds. After the save the role service refreshes the object and **raises if `staff_role_id` is not the one asked for**. An architecture test allows the string `nr.role_assign` only in the helper module and in `apps/accounts/migrations/*`.

| Case (only when the trigger acts) | Result |
|---|---|
| flag not empty and not `NEW.id`, and `role` or `staff_role_id` change | RAISE |
| new kind is not staff | `staff_role_id` NULL, `capabilities = []` |
| INSERT of staff, NULL | the system Staff role |
| INSERT of staff, a value | RAISE (the id is not known before the insert: `add_staff` inserts, then assigns with the flag, in one transaction) |
| kind becomes staff (OLD.role <> 'staff'), flag matches, a value | accepted |
| kind becomes staff, flag empty, NULL | the system Staff role |
| kind becomes staff, flag empty, a value | RAISE |
| staff stays staff, flag matches, a value / NULL | accepted / RAISE |
| staff stays staff, flag empty, same `staff_role_id` | unchanged |
| staff stays staff, flag empty, a different value (NULL included) | RAISE (a stale full `save()` can neither widen a user nor undo a demotion) |

Then `capabilities := (SELECT capabilities FROM accounts_staffrole WHERE id = NEW.staff_role_id FOR SHARE)`. No Staff row, or no role row for the id: **RAISE** with "accounts: the system Staff role is missing; run ensure_system_roles". `FOR SHARE` makes an assignment wait for a running role edit and read the committed keys.

**`AFTER UPDATE OF capabilities ON accounts_staffrole ... WHEN (OLD.capabilities IS DISTINCT FROM NEW.capabilities)`**: `UPDATE accounts_user SET capabilities = NEW.capabilities WHERE staff_role_id = NEW.id`. A full save of a role that changes no key locks no member.

**Lock order (every path):** first the StaffRole row(s) involved, by id (`FOR SHARE` for an assignment, `FOR UPDATE` for a role edit), then User rows in one ordered query. `change_role` / `assign_role` / `set_role` lock the target StaffRole **before** `_lock` (which locks all owners); otherwise the trigger's `FOR SHARE` can deadlock with a role edit. The same applies to **`add_staff` and its assign step** (today `_lock(actor)` locks the owner rows before the INSERT): call `ensure_system_roles`, then lock the role row(s) involved (system Staff and the chosen role) `FOR SHARE` **before** `_lock`.

**In-memory objects** are not updated by a trigger: `create_staff`, `add_staff`, `set_role`, `change_role` and the role services `refresh_from_db(fields=["staff_role", "capabilities"])` the object they return or were given.

**Missing Staff row.** `role_services.ensure_system_roles()` (get-or-create by `system_key="staff"` with `STAFF_DEFAULT`) is called by `create_owner`, `create_staff`, `add_staff`, `set_role`, `change_role`. About 45 `transaction=True` / `live_server` files empty the tables, and some create staff by `create_user(role=STAFF)` or `.update(role="staff")`: an **autouse fixture in the root `conftest.py`** calls it for every transactional or live-server test. These edits belong to WP1. A system check (database tag) reports a missing Staff row.

**Architecture test (heuristic; the trigger is the real guard):** an AST pass over `apps/` flags `.save()` without `update_fields` on User objects only (receivers named `user`, `target`, `owner`, `member`, `actor`, `request.user`, or built from the User model). INSERTs (`managers.create_user`) are allowed, and an allow-list file records each other exception with its reason (today `accounts/management/commands/create_demo_customer.py:42`, a customer row). The shell command in `docs/ops/deploy.md` that does `u.save()` becomes `save(update_fields=["password"])` (WP1; `ClosedAccountAdapter.set_password` already writes only the password).

### 3.3 Migrations (`apps/accounts/migrations/`)
1. `0006_staffrole`: table, `staff_role`, `capabilities` (no CHECK yet).
2. `0007_seed_staff_role` (RunPython; depends on `audit` `0002_append_only_trigger`): get-or-create Staff with a **frozen literal** key list (no import of the registry), set `staff_role` + `capabilities` for all staff users, active or not, and write an Activity row (system actor). Its reverse leaves that row (the table is append-only), so the `0005` ↔ `0008` round-trip test expects **two** rows.
3. `0008_role_guards`: CHECKs and the triggers (`RunSQL` with reverse SQL).

Separate migrations because PostgreSQL refuses ALTER TABLE with pending deferred FK trigger events in one transaction.

**A key added by a later plan** does not reach Staff by itself. That plan ships a data migration that appends it **with its dependencies** (the owner's other edits stay) and writes an Activity row. A fresh-database test asserts `Staff.capabilities == STAFF_DEFAULT`, so a forgotten migration fails. A retired key is removed from stored roles by migration and is **never reused**.

### 3.4 Rollback and startup
- **Default rollback keeps the schema:** redeploy the old code. `User.role` is untouched, and `db_default` and the triggers let old code create and change users. Do **not** restore the pre-deploy dump just to remove these migrations (it loses every order since the deploy). WP1 updates the rollback text in `deploy/update.sh` and `docs/ops/deploy.md`.
- Only if the schema must go: run `migrate accounts 0005` **while the new code is still deployed** (the old code does not have the 0006-0008 files), then redeploy the old code.
- **After Phase 2, old code gives every staff-kind user the full old Staff powers.** Before switching code, deactivate (with the new code) the users whose role is narrower than Staff; the runbook lists them with one query.
- **Startup order:** `tick` and `watchdog` wait until migrations are applied: in `docker/compose.prod.yml` their command becomes `until python manage.py migrate --check; do sleep 5; done; exec /app/docker/loop.sh ...` (WP1). `depends_on: service_healthy` alone does not cover a container restarted by the Docker daemon.

## 4. Capability engine

| Piece | File | Notes |
|---|---|---|
| Registry | `apps/accounts/capabilities.py` | Pure module, imports no model. `Capability(key, area, label, help, sensitivity, depends, staff_default, owner_grant_only)`, `ALL_KEYS`, `STAFF_DEFAULT`, `RETIRED_KEYS`, `REQUIRES[key]` (transitive closure, precomputed). |
| Check | `apps/accounts/actors.py` | `has_cap(actor, key)`: unknown key raises `ValueError` (even for the owner); `SYSTEM` yes; not a `User` or inactive no; owner yes; staff: **the key and every key in `REQUIRES[key]`** are in `actor.capabilities`; anything else no. `has_any_cap`, `has_all_caps`, `capabilities_of(user)`. `is_owner` and `is_portal_user` keep their meaning (kind). |
| Integrity | system check (database tag) + test | Every stored role is closed under dependencies and holds only registry keys; `RETIRED_KEYS` and `ALL_KEYS` are disjoint. |
| View guard | `apps/accounts/permissions.py` | `require_cap(*keys)` (any of), `require_all_caps(*keys)` (all of: stock price apply needs `products.price` and `costs.view`; collect needs `payments.record` and `orders.fulfil`), `require_portal`, `require_owner_kind`, `CapabilityRequiredMixin`. Same contract and position as `require_role`: anonymous 302 login, otherwise 403, before the method check and before reauth. Keys are validated **when the decorator is applied**. Each wrapper stores `required_caps` and a **private marker object** only these wrappers can set (both kept by `functools.wraps`, also when allauth resumes a request after reauth, which calls the decorated view). **From WP1 `require_role` and `RoleRequiredMixin` set the same marker** with a `legacy_role` declaration derived from their role set, so unconverted views stay allowed. |
| Keys chosen by the request | `require_cap_for(resolver, base=...)` | Routes: `order_act` (POST `action`), `order_owner_action` (URL action), the money panel (POST operation), `customer_verified` (action), `stock_per_page_pref` (POST `key`), `stock_pick` (`?to=`), `settings_history` (section), `damaged_action`, section `slug`. Each declares the base "any of" set. An unknown value never opens: a caller with none of the base keys gets 403, others get today's answer (404; the per-page pref keeps its 400). |
| Runtime net | `apps/portal/middleware.py` `CapabilityDeclaredMiddleware.process_view` (added by **WP1**, on from WP1; `config/settings/base.py` `MIDDLEWARE` is edited by WP1 only) | Any resolved view under `/portal/` without the private marker answers 403. For class-based views it reads `view_func.view_class` (`as_view()` does not copy class attributes). Allow-list: `private_media` (`core` is below `accounts` and keeps its own kind check). WP6 removes the `legacy_role` declaration, and the resolver test then proves every portal view has a real capability, portal-user or owner declaration. |
| Service guard | each app's `services/_common.py` | `require_cap(actor, key, what=...)` runs the existing kind check **first** (so today's messages stay), then the key, raising the app's own error. `fresh_actor(actor, cap=..., what=...)`. Keys are plain strings; `.importlinter` layers hold. The completeness scan recognises a guarded entry by these calls and by the wrappers' marker. |
| Template | `apps/accounts/templatetags/capability_tags.py` | Filter `user\|can:"key"` for pure link visibility; a test lints every `\|can:"..."` literal in `templates/` against the registry. Where a view also chooses data, the view computes a named flag (`see_cost`, `can_price`, ...) and the template uses that flag. |
| Menu | `apps/portal/menu.py` | `MenuItem.cap: str \| None` replaces `roles`; `groups_for(user)`, `bottom_bar_for(user)`, `quick_add_for(user)`, `visible_to(user)`; `ALL` / `OWNER_ONLY` removed. |
| Recipients | `apps/accounts/selectors.py` | `portal_users_with(key)`: one query as today, filtered in Python on the loaded row. |

**Where checks live: view and service, both.** The view gives the right HTTP answer; the service is the real guard. A key is checked in the service that is the **entry point** of the user's action. Inner services called by another service keep `require_actor` (for example `customer_returns.take_back`). Selectors take flags.

**Row and time rules (D3).** `apps/stock/rules.py` stays the single place: `edit_window_open(...)`: `purchases.manage_all` any row any time; else needs `purchases.receive`, own row, under 24 h. `can_see_purchase_costs(...)`: `costs.view` or `purchases.manage_all`, else the same own-window rule.

### 4.1 Orders: action matrix and transitions

`ActionState` gets `caps: frozenset[str] = frozenset()` (empty = nothing offered). The gate "role is owner or staff" stays. Every `owner` use in `actions.py` gets a key:

| `actions.py` | Today | Becomes |
|---|---|---|
| :123-124 cancel a held counter sale | owner, or unpaid and unflagged | `sales.counter` and (paid = 0 or `orders.cancel_paid`) and (not flagged or `payments.review`) |
| :162 cancel / approve cancel | owner, or unpaid | `orders.cancel` and (paid = 0 or `orders.cancel_paid`) |
| :165 decline cancel | portal | `orders.cancel` |
| :168 retrack; SHIP, READY, DELIVER, REFUSE | portal | `orders.fulfil` |
| CONFIRM, REJECT | portal | `orders.process` |
| PAY; COLLECT | portal | `payments.record`; `payments.record` and `orders.fulfil` |
| :172-186 SWITCH_TO_C, RESET_PIN, ABORT_CANCEL, REMOVE_VERIFIED | owner | `orders.switch_pay_later`, `orders.reset_pin`, `orders.abort_cancel`, `customers.verify` |
| :200 `needs_owner_confirm` | owner role | an owner-only action that is offered; CANCEL / APPROVE_CANCEL with money and `orders.cancel_paid`; REFUSE with money and `orders.refusal_deposit` |

**Transitions.** `TABLE` and the guards are unchanged. `apply_transition(order, to_status, actor, ..., unlock_cap: str | None = None)` computes `role = actor_role(actor)` as today. **Only if** `role == "staff"`, `unlock_cap` is held, **and** the row is a cancel (New / Confirmed → Cancelling, `unlock_cap="orders.cancel_paid"`) or an abort (Cancelling → New / Confirmed, `"orders.abort_cancel"`), the rule and its guards see `"owner"`. `SYSTEM` always stays `"system"` (auto-confirm of a paid option-A order and every other system row are untouched, D0006). The only callers that pass `unlock_cap` are `start_cancel` and `abort_cancel`.

**Password step enforced in the service.** `lifecycle.start_cancel` and `refuse_delivery` (and `counter_paypal.cancel_held`) get `confirmed: bool = False`. If the actor is a person who holds the unlocking key (`orders.cancel_paid`; `orders.refusal_deposit`) and the order holds money and `confirmed` is false, the service raises `StaleOrder` (the view already answers that with the redirect to the confirm page). Only the confirm page behind reauth passes `confirmed=True`, **as an explicit argument** (`views_owner._run` hands it to the shared handlers; `/act/` never does); it is never derived from `request.resolver_match`. A caller without the key behaves as today (a staff refusal of a paid delivery with the default deposit outcome stays on `/act/`). `_guards(request, cap)` uses the same keys. Its own `resolver_match.url_name` test **stays** in plan-027: on a request replayed after the password prompt it sees the reauth view and forces `expected_paid = 0`, which refuses as stale (fails closed); changing it would change a flow Phase 0 records, so it is listed in §10.

**Caching and cost.** No cache. The keys are on the user row that is already loaded by `request.user`, `fresh_actor`, `_lock`, `lock_settings` and the marketing / content re-reads. **Extra queries: zero.**

**Invariants that are never capabilities:** D0006 and the ledger constraints; own-order ban; no money while a capture or refund is in flight; balance-zero and review guards; confirmed purchase never edited; used-lot locks; replay keys and stale checks; customer / portal separation; Django admin, `is_staff`, `has_perm` (owner kind only); making or removing an owner, adding and reactivating portal users, changing an email (owner only); last active owner; owner alert recipients; `create_owner` CLI; 12 h staff / 7 d customer sessions.

## 5. Phase 0: parity harness (no production change)

**Precondition:** a clean, committed working tree (another session had `apps/payments/services/reconcile.py` modified on 2026-12-28). Every number below is taken from that commit.

**Files, all new except the dev dependency:** `tests/parity/{__init__,conftest,world,actors,routes,payloads,flows,service_table,probes,inventory}.py`, `test_url_parity.py`, `test_flow_parity.py`, `test_service_parity.py`, `test_recipient_parity.py`, `test_probe_parity.py`, `test_completeness.py`, `check_coverage.py`, `mutants.py`, `mutate.py`, `check_frozen.py`, frozen `expected/{urls,flows,services,recipients,probes,lines}.json` and `expected/baseline.txt` (the commit sha the baseline was taken from). `inventory.py` moves here from the git-ignored `.x/.tmp/plan027/` so both PCs have it. `time-machine` is added to the **dev** dependency group only.
**Its own pytest run.** `tests/parity/conftest.py` collects nothing unless `PARITY=1`, so the normal `pytest -q` is unchanged; the harness runs with its own `TEST_DB_NAME`.
The harness uses stable interfaces (HTTP client, `make_user`, public service functions, ORM). It imports no menu internals and no capability names.

**Actors:** anonymous, customer, inactive staff, `staff_author` (author of the D3 purchases), `staff_other`, owner; SYSTEM and `None` for services; **services also run with "owner demoted in the database after the object was loaded" and "staff deactivated after load"** (as `test_t6_actor_demoted_after_the_request_began`), which is what catches a removed re-read under lock (`stock/services/refunds.py`, `supplier_payments.py`, `returns.py` check early and again).

### 5.1 World
One of each object every route needs, plus **every state that changes what is shown or allowed**:
- products with option, priced and unpriced variants, image; category / occasion / recipient terms; active and inactive suppliers;
- purchases: fresh by `staff_author`, the same aged 25 h, one by the owner, confirmed, voided; payments (one added by the owner on the staff purchase), a supplier payment with allocations, refund, purchase return; damaged lot;
- orders in every status, for payment options A / B / C crossed with delivery methods, deposit in and not in, unpaid / part paid / paid / overpaid / flagged / open cancel request; **a PayPal capture and a refund in flight**; `pin_blocked`; an expired pay-later order; Cancelling with and without ledger rows since; `customer_verified` true and false; `manual_confirm` on and off; held PayPal counter sale (flagged and not), counter sale done; the staff user's own order; a paid order with an address; live shipment and none;
- returns in every step, outside the window, with a non-returnable item, with a refund part pending / failed / unknown;
- Tax Free records added in time and after 7 days, in every state;
- personal and public coupon, offer, banner, custom page with a version, private media file, verified and unverified customer;
- `users/<id>` targets: the actor, another staff user, a second owner, an inactive owner, an inactive staff user, a customer.

**Sentinels** that cannot appear by accident, for money (unit cost, bill total, supplier due and credit, profit, margin, refund amount, Customers total) and PII (personal code, recipient email, paid-order street and phone, movement note, void reason, staff email). Matched in raw form, with a decimal comma and with thousands separators. Computed values (stock value, at-risk, month spend) are **derived from the world** by the harness, not typed.

### 5.2 Routes and matrix
Recurse `get_resolver()`, keep patterns under `portal/` (195 today). `ROUTES[url_name] = RouteSpec(kwargs builders for each object variant, query variants, htmx flag, payloads)`. `test_completeness` fails on a resolver name missing from the table and on a table name with no route.
GET and POST per actor. Query variants include `show=rate_up`, `sort=-value`, supplier `show=due`, `to=damaged` and unknown values, every per-page key, `keep=<inactive supplier>`, `ch=online`, `HX-Request` for fragments. POST payloads: empty, invalid (422 re-render), and **one valid payload per value of each field that selects behaviour** (`order_act` × every `action` × every order state where the handler differs; money panel × every operation; verified grant / revoke; damaged actions; owner actions).

### 5.3 Flows (`flows.py`)
Actions that need more than one request run as ordered requests with **one client inside one savepoint**: GET the page then POST with its one-time key or signed `issued`; `order_act` → redirect to the confirm page → reauth → confirm; the StaleOrder fallback (the order gets money between GET and POST); money panel; return refund steps; counter sale (quote, create, switch, cancel); reauth and replay on settings and users.

### 5.4 What is recorded, and determinism
Per request: status; redirect class (`login`, `reauth`, or the path with object ids replaced by world names); **control fingerprint** (sorted `href`, form `action`, `hx-get` / `hx-post`, field names, role-dependent classes and attributes); sentinels present (HTML, JSON, Excel cell text, and the HTML handed to the fake PDF renderer, wrapped by the harness if the fake does not keep it); hash of the normalised visible text; **`messages`** shown; **`mail.outbox`**; calls to the fake Telegram / PayPal / Sendcloud clients; ActivityLog actions; writes as **(verb, table)** from the captured SQL; query count (compared `<=`, everything else equal).
Every cell runs inside `captureOnCommitCallbacks(execute=True)` so `on_commit` effects are seen, then rolls back.

Determinism:
- the world is built and every cell runs from one **fixed mid-month instant** with `time_machine.travel(..., tick=True)`: **the world is built at T and the cells run at T + 1 h** (so no late world row has `auto_now` after a cell's "now"), and rows created in order do not tie; ordering assertions that could still tie get an explicit tie-breaker in the harness (never by changing production ordering); timestamps filled by the database are set explicitly; queries that use the database clock exist only in number functions (`orders` 0001 / 0012, `stock` 0006 / 0011), whose output is normalised;
- `/static/`, media URLs and `v=` are stripped; CSRF tokens, one-time keys, signed values, generated codes, random file names and ids are normalised;
- caches are reset and warmed the same way before each cell; SAVEPOINT / RELEASE are left out of the query count; fake adapters are reset per cell;
- **the world is built once per worker**, in a session-scoped fixture that opens a transaction through `django_db_blocker` and rolls it back at the end; every cell runs in its own savepoint inside it. Tests are **parametrised per route** (one test per url name, all actors and variants), so `-n` works.

On a difference the test prints cell and field and saves both bodies under `.x/.tmp/parity/`.

### 5.5 Services, scans, probes, recipients
- **Services:** outcomes keyed by **public entry points that exist at Phase 0** (`module.function`), each called with each actor (`ok`, `denied:<message>`, or the exception name), D3 cases included. Where a later signature accepts `confirmed`, the caller passes it (detected with `inspect.signature`), so the frozen outcome stays comparable.
- **Scan:** an AST pass over **all non-test modules under `apps/`** for calls (`require_*`, `fresh_actor`, `is_owner`, `is_portal_user`, `has_cap`, `_lock`, `code_for_viewer`, ...) and attribute or lookup checks (`.role`, `Role.`, `role__in`, `is_staff`, `owner=`), plus the template lines of the inventory. Each hit maps to the route, flow or service entry that covers it; an unmapped hit fails. This includes `orders/actions.py`, `transitions._staff_only_unpaid`, `details_selectors`, `return_selectors`, `customer_list_selectors`, `marketing.selectors`, `clean_stock_params`, `orders/emails.py`, `stock/tasks.py`, `notify/*`.
- **Probes** (non-portal): account pages layout for owner / staff / customer, login redirect target, `/admin/`, storefront header links, checkout and wishlist API, session expiry age, portal language.
- **Recipients:** new-order alert, money alerts, settings-change alert, low-stock digest, stock check, contact mail.

### 5.6 Completeness measure (Phase 0 is green only when all hold)
1. The harness runs under coverage with a **context per cell and role** (`coverage.Coverage.current().switch_context`). `check_coverage.py` requires every production Python line of `expected/lines.json` (the inventory at the Phase 0 commit) to run in **at least one owner cell and one staff cell**. Lines a test cannot reach this way are listed in `unreachable.py`, each with its reason (import / declaration run at import; a decorator counts when both roles requested its route; a body behind an owner-only branch cannot run for staff; CLI commands). A listed line that is reached fails too.
2. Every role-derived template flag (`is_owner`, `owner`, `show_money`, `can_*`, ...) is read from the `template_rendered` signal and must be seen **True and False**; constant ones (for example the purchase-return form) are listed with the reason.
3. **Mutation sweep** (`mutants.py`, `mutate.py`): at least 50 inventory lines, at least 5 per area and 10 in templates (decorator swapped, guard deleted, re-read deleted, `is_owner` negated or forced, role constant swapped). Each mutant is applied **in the main tree**, alone, and restored in a `finally` (the original bytes are first saved under `.x/.tmp/parity/`, and a leftover backup is restored on start); the sweep refuses to touch a file with uncommitted changes unless it is the gate run on the finished package files, and nobody else works in the tree meanwhile. It runs only the harness entries the §5.5 scan maps to the mutated line, with its own `TEST_DB_NAME` and `--reuse-db`. **Every mutant must fail**; the only exception is an equivalent mutant with a written reason in the mutation report, checked by the reviewer. A survivor otherwise means the world or a table is incomplete. At the Phase 1 gate a second list (`mutants_phase1.py`, from a fresh inventory scan at HEAD) mutates the new guards.
4. Three green runs in a row.

**Run-time budget (estimate, to be measured at Phase 0 and recorded):** one harness run ≤ 5 min with `-n 6` (roughly 3,500-5,000 requests plus about 2,000 service calls), ≤ 10 min under coverage, the mutation sweep ≤ 60 min (one mutant at a time, ≤ 1 min each), the leak matrix ≤ 15 min with `-n 6` (about 17,000 GET-type requests for all keys plus about 3,500 POSTs for the data keys). More than twice a figure means the design of that step is revisited before Phase 1.

### 5.7 Freeze rule
Keys are url names, flow names and Phase-0 public entry points, never private helpers. `check_frozen.py` compares with the sha in `expected/baseline.txt`; line numbers in `lines.json` belong to that commit, so the coverage re-run after Phase 1 uses a **fresh inventory scan at HEAD**. `PARITY_REGENERATE=1` rewrites and then **fails** the run. The base files change only (a) at the end of Phase 0, or (b) for a deliberate change merged from `main`, regenerated from code **without** the conversion, in its own commit that says why. New entries (new routes, `confirmed=False` refusals, roles) go to `expected/added/*.json`; `check_frozen.py` compares the base files with that commit and fails if any existing entry differs. Regenerating for (b) while conversion work is in progress needs that work committed on the plan branch first (with the owner's OK), then `main` is checked out in the same tree.

**Allowed Phase 2 diff** (`phase2_allowed.py`, each item listed per url, actor and field, reviewed; anything else fails):
1. new roles routes (added files);
2. the "Roles" menu entry and tab for holders of `roles.manage` (removed from the HTML before fingerprint and hash);
3. the role chooser, role pill and "added by / changed by" on user pages;
4. enumerated text replacements: "... is for the owner only.", "Price set by the owner", "The owner refunds the money" and similar;
5. coupon search by code on personal coupons for staff (§7.5);
6. refusals that are now owner-only for delegates (no visible change for owner or seeded Staff).

## 6. Phase 1: conversion, no visible change

WP1 runs alone on the plan-027 branch. **WP2-WP5 build in the main working tree, ONE AFTER ANOTHER, with the harness after each** (the owner's no-regression priority). No git worktrees: `config/env.py` reads `.env` only from the checkout's own directory, and it is never copied. Running two packages in parallel needs a later explicit decision (then strictly non-overlapping files and a `TEST_DB_NAME` each). `/checkpoint` is run only by the main session.

| WP | Owns (no other WP edits these) | Content |
|---|---|---|
| **1 Engine** (first) | `apps/accounts/{capabilities,actors,permissions,models,role_services,role_flag,selectors,checks}.py`, `apps/portal/middleware.py`, `config/settings/base.py`, `pyproject.toml` + `uv.lock` (`django-allauth[mfa]>=65.23,<66`; the mypy `files` list, §13), `apps/accounts/services.py` (only `ensure_system_roles` calls, StaffRole locks, refresh), migrations 0006-0008, `capability_tags.py`, root `conftest.py` fixture, `docker/compose.prod.yml`, `deploy/update.sh`, `docs/ops/deploy.md` | Registry, models, triggers, `has_cap`, guards, `require_role` / mixin declaring themselves, `CapabilityDeclaredMiddleware` switched on, fixture, architecture tests, startup wait. Nothing converted. Gate: full suite + harness. |
| **2 Catalogue, marketing, content** | `apps/catalogue/services/*`, `apps/marketing/{services/*,selectors*}`, `apps/content/services/*`, `apps/portal/{catalogue,marketing,content}/*`, their templates, `apps/portal/tests/` catalogue, coupon, offer, banner and page tests | `columns_for(user)`; `owner=` flags become `can_price`, `can_slug`, `view_personal`, `see_cost`. |
| **3 Stock** | `apps/stock/{rules,tasks}.py` (digest recipients: **only here**), `apps/stock/services/*`, `apps/stock/selectors/*`, `apps/portal/stock/*`, their templates, `apps/portal/tests/` stock, purchase, supplier, damaged, adjustment and rate tests | D3 shape; sale column = `products.price` and `costs.view`; `is-staff` and `data-totals` keep their names; per-key map of the per-page pref. |
| **4 Orders, payments, returns** (one agent: "cancel paid" moves in one piece) | `apps/orders/*`, `apps/payments/*`, `apps/fulfilment/*`, `apps/portal/{orders,sales,payments,returns,customers}/*`, `tests/e2e/ops_seed.py` (calls `start_cancel` :164 and `cancel_held` :189 directly; pass `confirmed=True` where the order holds money, §13), their templates, `apps/portal/tests/` order, counter, delivery, record-payment, payments, returns, customers, Tax Free and online-badge tests | §4.1; `_refuse`, `_owner_confirm_redirect`, stale fallback; the order-page activity block uses the §7.5 area filter; `order_owner_action` requires the key of its slug **before** reauth; `views_owner._state` passes the user's keys; the order-detail owner block splits into cost / activity / money / coupon / action flags; `alert_portal_users` and `orders/emails.py` use `portal_users_with("orders.view")`. |
| **5 Shell, settings, team, accounts, activity** | `apps/portal/{menu,views,templatetags}*`, `apps/portal/{shopsettings,team,activity}/*`, `apps/shop/services/*`, `apps/audit/services.py`, `apps/accounts/services.py` (after WP1), `apps/notify/*`, `templates/portal/{home.html,base.html,partials,users,settings}`, `apps/portal/tests/` portal, home, users, settings, activity and placeholder tests | Menu by key (**`MenuItem.roles`, `OWNER_ONLY` / `ALL` and `groups_for(str)` / `bottom_bar_for(str)` keep working** as a shim until WP6: a string means the owner, or the seeded Staff keys); Home cards per key (profit and rate jumps `costs.view`; needs review `payments.review`; order cards `orders.view`; low stock `stock.view`); `lock_settings(actor, ..., cap)`; `_lock` requires `users.manage` and applies §7.4; `add_staff`, reactivation and email change become owner-kind rules; `grant_verified` needs `customers.verify`; activity rules of §7.5 except the search change; the detached refusal row of §7.3. |
| **6 Cleanup and proof** (last) | removal of the `legacy_role` declaration and the menu shim, updating the menu pins in the five shared test files (`test_coupon_pages.py`, `test_offer_pages.py`, `test_adjustment_pages.py`, `test_damaged_pages.py`, `test_payments_portal.py`, plus `test_portal.py`, `test_home.py`), of `present.is_owner` / `role_of`, per-app `require_owner`, unused `require_role`; `apps/portal/tests/test_capability_matrix.py`; `tests/test_architecture.py` | No `Role.OWNER` / `is_owner` outside an allow-list; every portal view declares; AC8 / AC15 leak matrix (below); BRD 04 §4 updated. |

Order (v1.4, §1a): G-pre → Phase 0 → **G0** → 1 → **G1** → 2 → **G2** → 3 → **G3** → 4 → **G4** → 5 → **G5** → 6 → **G6** → reviewer + security-auditor + **adversarial architect** → max 2 fix rounds, each followed by a full gate again. Every Gn is the full gate of §1a R3: whole-project checks, the full suite, the harness, e2e and the manual smoke test, after **every** package, not only after WP5.
Shared signatures (`home_counts(owner=)`, `detail_context`) stay until the owning package renames them. A package never edits another's file; it reports the need.
**Each package proves parity** by: its app tests, `ruff` and `mypy` **on its own files**, and the harness when it is finished. Whole-project `ruff`, `mypy` and `lint-imports`, the full suite and e2e run at the gate after WP5; then coverage and the mutation sweep again.

**Leak and refusal matrix (WP6, AC8 / AC15).** For every key: a role with **all keys except that key and its dependents** (assigned through the helper, `users.manage` / `roles.manage` included). It runs **every GET, export and fragment** (with PDF input and the notify outbox). For the **data keys** listed below it also runs the **invalid and valid POSTs on every route the role can reach** (AC15 covers error re-renders); for the other keys, POSTs (empty / valid / invalid) and flows run on the routes of that key and its dependents. The key's routes are refused and none of its sentinels appears anywhere. Plus minimal roles (the key and its dependencies only): not refused. Data keys with sentinels: `costs.view`, `coupons.view_personal`, `suppliers.see_money`, `customers.see_totals` (Customers pages), `returns.refund`, `taxfree.report`, `activity.view`, `payments.*`, `customers.view`, `suppliers.view`, `orders.view`. The D3 carve-out uses its own sentinels on the probe user's own fresh purchase. **Run switch (orchestrator, v1.3):** the full matrix in `apps/portal/tests/test_capability_matrix.py` is collected only with `PARITY=1` (the harness switch, own `TEST_DB_NAME`), so the normal `pytest -q` stays as fast as today; a 2-key smoke slice (`costs.view`, `orders.view`) runs always. The full matrix runs at the WP6 gate, after every Phase 2 slice and before any deploy that contains plan-027.

**Existing tests that may change, and only so:**
- menu pins on `MenuItem.roles` / `menu.OWNER_ONLY` / `ALL`: `test_portal.py`, `test_coupon_pages.py`, `test_offer_pages.py`, `test_adjustment_pages.py`, `test_damaged_pages.py` (same expectation, asked of `visible_to(user)`);
- `groups_for("staff")` / `bottom_bar_for` with a string: `test_payments_portal.py`, `test_home.py`;
- `ActionState(role=...)` / `state(role=)` builders (`apps/orders/tests/test_actions_matrix.py` local `state()` :25 / `acts()` :36; `apps/orders/tests/test_portal_selectors.py` :276 and :346 call the selector methods `state(role=...)` at `apps/orders/portal_selectors.py:383` / `:512`; `ActionState` is `apps/orders/actions.py:72`): add `caps=` (all keys for owner, `STAFF_DEFAULT` for staff); expected action sets unchanged;
- `tests/test_actors.py` re-export identity (:9-10) if a `_common` re-export goes;
- service tests where an owner cancels or refuses a paid order directly: add `confirmed=True`;
- tests calling `columns_for(role)` or a renamed `owner=` argument;
- root `conftest.py`: the autouse fixture only;
- Phase 2 only: coupon search and owner-only wording tests.
No assertion about who is allowed or refused may be weakened. Any other test edit is a finding.

## 7. Phase 2: UI

Settings → **Roles** (`roles.manage`), tabs shared with Users.

| File | Content |
|---|---|
| `apps/accounts/role_services.py` | `create_role`, `update_role`, `delete_role`, `assign_role` (transaction, locks, escalation, log, alert hook) |
| `apps/accounts/role_selectors.py` | `role_list` (member counts), `role_detail`, `assignable_roles(actor)`, `changed_by_delegate(user_id)` |
| `apps/notify/team_alerts.py`, `apps/notify/shop_alerts.py` | owner alerts, registered on an `accounts.hooks` hook; `shop_alerts` today returns unless the section is payments and is widened for non-owner changes |
| `apps/portal/team/{views_roles,forms_roles,present_roles}.py`, `urls.py` | thin views, shape checks, grouping by area |
| `templates/portal/roles/{list,form,confirm}.html`, `static/portal/roles.css`, `static/portal/js/roles.js` (loaded by the base, init on `htmx:load`) | pages |

| Page | States | Phone (360 px) |
|---|---|---|
| Roles list `/portal/roles/` | Owner card (locked, "Everything"), Staff (system), custom roles, empty | One card per role: name, "N of 68 permissions", N users; whole card is the link; "New role" full-width button. |
| Role page `/portal/roles/<id>/`, new `/portal/roles/new/` | view, edit, read-only (actor does not cover it, or it is the actor's own role) with the reason, errors, stale edit (409), saved | One column; one `<details>` per area with "3 of 7"; each permission a full-width row ≥ 44 px with label, help and sensitivity pill; sticky Save bar above the bottom bar. Two columns from 1024 px. |
| Delete `/portal/roles/<id>/delete/` | confirm; blocked while any user (active or not) has the role, with a link to them | Confirm card. |
| User role `/portal/users/<id>/role/` | radio list of roles the actor may assign, plus Owner (owner actors only, keeps the "I understand" tick); blocked reasons | Stacked radio cards with the permission count. |
| New staff (owner only) / user page / list | role select, required in the form (Staff preselected); pill shows the role name; list shows "added by" and "changed by" (subqueries in the team selector: no extra query, caps 9 / 12 hold) | "added by / changed by" as a second line of the row. |
| Deactivate or narrow a delegate | the confirm page lists the users and roles that person created, changed or assigned | List under the consequences. |

- **Dependencies:** the script ticks what a permission needs and shows "needed by ..."; the server rejects a set that is not closed (422) and never adds keys silently.
- **Names:** "Owner" and "Admin" are reserved in any letter case.
- **D0011:** boosted forms with explicit actions, no inline script or style; e2e clicks in and asserts `window.__spa`. **D0012:** English only.
- **Fresh password for role and assignment POSTs** (not the shared 300 s window, and bound to this POST): a decorator `fresh_password_required` in `accounts/permissions.py`. The decorator keys the nonce on **the decorated view** (`view_func.__module__` + `__qualname__`, captured at decoration) **plus `request.path_info`**, never on `request.resolver_match` (on allauth's resume it is still the reauth view's, so a url-name key would prompt for ever). There is one pending nonce per key, it lives **at most 5 minutes**, and a new GET of the form drops it. The **first POST** stores that one-time nonce with its time in the server-side session and raises allauth's `ReauthenticationRequired`, which is exactly what `reauthentication_required` does, so allauth's own suspend / resume asks for the password and replays the POST (`allauth/account/middleware.py` handles the exception; checked in 65.23.1). The **resumed** request passes only if a re-authentication record (`reauthenticated`, password or MFA, read with `allauth.account.authentication.get_authentication_records`) has a time **at or after** the nonce's; the nonce is then consumed. A login record, or a password typed earlier for another action, does not count. allauth is capped at `<66`. Pinned test: POST → password → the replayed POST succeeds **once**; a second replay of it does nothing but ask for the password again.
- **Stale edit:** a hidden token over name, description and sorted keys, checked under the row lock. `user_edit_token` also covers `staff_role_id`.
- **Confirm page for money keys** lists what is added, and warns when the result holds a dangerous combination: (a) `orders.switch_pay_later` + `customers.verify` + `orders.process` (an unpaid PayPal order becomes a confirmed order with no money received); (b) `payments.adjust` + `orders.fulfil` (a balance can be credited away and the goods handed over); (c) `customers.verify` + `orders.process` (pay-later orders of a customer the same person trusted). The **same warning is in the owner alert** of rule 12.
- **403 wording:** "... is for the owner only." becomes "You do not have permission for this." Phase 1 keeps today's text.
- The profile menu keeps showing the kind (Owner / Staff).

### 7.3 Activity log rows
`user.access_role_created` (role id, name, description, **initial keys**), `_changed` (name and description before / after, added and removed keys), `_deleted` (**final keys**); `user.role_changed` with `from`, `to` (kind), `from_role_id`, `role_id`, role names; `user.staff_created` carries role id and name; `user.escalation_refused` (action, target id, role id), written **on a separate autocommit connection** (`connections.create_connection`, helper in `apps/audit/services.py`), so it survives even when a caller wraps the service in `atomic()` and rolls back; best effort; the helper **closes its extra connection in `finally`**, logs a lost row at **warning**, and writes **at most one row per actor / action / target per minute** (checked on the same connection; further refusals are counted in the logger). **Every test asserting `user.escalation_refused` uses `transaction=True`** (the other connection cannot see an uncommitted actor), one of them proving the row survives an outer rollback; data migrations that change a role write a row with the system actor. Object type `accounts.staffrole` or `accounts.user`; the `user.` prefix keeps them under "Team". Labels in `portal/activity/labels.py` and `team/texts.history_lines`.

### 7.4 Escalation and delegation rules (in the services, under locks)
1. Capability to call: `users.manage` for user actions, `roles.manage` for role actions; `assign_role` needs `users.manage`.
2. **Owner only (kind, not a capability):** adding a portal user, reactivating a user, changing anyone's email (their own included), making or removing an owner.
3. A delegate with `users.manage` may view, edit name / login name, send a reset link to the stored email, deactivate, and assign roles.
4. **Cover rule:** the actor's keys include every key of the target's current stored role and of the role being assigned.
5. **Owner-only targets:** users of kind owner, and users whose role holds an owner-grant-only key.
6. **Role edit:** the actor's keys include the role's keys before and after; nobody adds or removes a key they do not hold.
7. `users.manage` and `roles.manage` are `owner_grant_only`: only an owner adds or removes them, or assigns or edits a role containing them.
8. Nobody changes their own role, deactivates themselves, or edits or deletes the role they are in.
9. At least one active owner stays. Customers are never targets and never get a role.
10. The actor is re-read under lock. Lock order as §3.2.
11. **Every team or role change made by a non-owner alerts all active owners** (`notify()` as in `shop_alerts.py`, English, no email addresses in the text), and so does **every settings change made by a non-owner** (all sections).
12. **Any role edit that adds or removes a money key** alerts the other active owners, whoever made it, with the combination warning when it applies. Rules 11 and 12 ship with Phase 2.

### 7.5 Activity log access (`activity.view` is not a key to everything)
- The filter runs **in SQL, before paging** (otherwise pages come out empty and `next_before_id` reveals hidden row ids).
- The "people" filter shows **names only** to a viewer without `users.manage` (today it shows staff emails; the owner sees no change).
- The activity block on the order page uses the same filter.
- Coupon codes in object labels go through `code_for_viewer(personal=..., owner=<has coupons.view_personal>)`.
- Rows are filtered by the key of their area: orders and shipments `orders.view`; payments any `payments.*`; stock money rows `costs.view` or `suppliers.see_money`, other stock rows `stock.view`; products `products.history`; coupons / offers `coupons.view` / `offers.view`; content `banners.manage` / `pages.manage`; shop settings the matching `settings.*` (by section); Team and sign-in `users.manage`; customers `customers.view`; an unknown prefix: owner only. The owner holds everything, so nothing changes for the owner.
- **Coupon search by code** matches personal coupons only with `coupons.view_personal` (`marketing/selectors.py` list and picker; name search unchanged). This changes what seeded Staff can find, so it ships in Phase 2 as a listed, deliberate change.

## 8. Risks

| Risk | Mitigation |
|---|---|
| A conversion silently widens or narrows Staff | Frozen harness with fingerprints, sentinels, flows and valid payloads; coverage, flag and mutation measures (§5.6); AC8 / AC15 matrix. |
| The harness misses a state | §5.6 makes it measurable; a surviving mutant or unrun line blocks Phase 0. |
| "Cancel paid order" converted in part | One package, one agent; the service itself refuses without `confirmed=True`; flows cover the password route. |
| `apply_transition` change disturbs system paths (D0006) | Upgrade only for the staff kind on two row groups; SYSTEM untouched; transition tests unchanged. |
| Copy on the user row drifts, or a stale save restores a wider role | Only triggers write it; `FOR SHARE`; flag bound to one user id, any other change RAISEs; the save heuristic; consistency test after races. |
| Deadlock between role edit and assignment | One lock order (§3.2); PostgreSQL aborts one side, the user retries. |
| A narrow role sees data through a shared page or the Activity log | §6 leak matrix; §7.5. |
| Delegated user management used for takeover or sock puppets | §7.4: creation, reactivation and email are owner-only; owner alerts; "added / changed by". |
| Rollback after Phase 2 widens restricted users | §3.4 runbook step. |
| allauth changes (fresh password step) | Public `authentication` module and exception, version capped `<66`, a test. |
| The harness is slow | World once per worker, own run, scoped mutants, budgets of §5.6. |
| A mutant left in the tree after a crash | Backup restored on the next start; `git status` checked after the sweep. |
| Office PC changes collide | §9. |

## 9. Coordination with the office PC
1. Before Phase 0: the office PC commits and pushes; the build PC pulls. Phase 0 is frozen on that commit.
2. During Phase 0-1: the office PC does **not** edit `templates/portal/**`, `apps/portal/**`, or services listed in §6. `static/portal/**/*.css` only is safe.
3. If a template change cannot wait: it lands on `main` first; on a checkout **without** Phase 1 regenerate the expected files (own commit), then merge into the plan-027 work.
4. plan-026 (new portal page and migrations) is not built at the same time. No other session or package edits the tree while a work package or the mutation sweep runs (WP2-WP5 are sequential). Each PC pulls and runs `migrate` after the accounts migrations land.
5. No commit, push or VPS deploy without the owner's word. A deploy that copies a dev DB to the VPS also copies its roles: check them first.
6. Phase 0 is frozen only on a clean commit: other sessions' uncommitted changes (today `apps/payments/services/reconcile.py` and its test) are committed or set aside first.

## 10. Found, not changed (parity; for the owner to decide later)
1. Inside the D3 window staff may void any single (non-allocation) payment on their own purchase, including one the owner recorded.
2. Return approve / reject / close and the Tax Free correction ask no password.
3. (Changed in Phase 2, §7.5) coupon search by code lets staff find a personal code that is shown masked.
4. `purchase_supplier_options?keep=<id>` returns the name of an inactive supplier to staff.
5. Staff see the "To collect" total on Home and Orders but not on Customers.
6. Staff may refuse a paid delivery (default deposit outcome) and decline a cancel request on a paid order.
7. BRD 04 §4 differs from the code in places ("no prices" means no price editing; staff see selling prices). The harness follows the code.
8. Catalogue services (price writes included) do not re-read the actor under lock; queued Telegram messages are still sent after a key is removed.
9. CI is red on configuration (`.x/.ai-suggest-me/2026-12-27-ci-red-config.md`), so CI will not run the harness until fixed.
10. A paid cancel / refusal confirmed on a form older than the 5-minute password window is replayed after the password and refused as stale (`_guards` reads `resolver_match`, which is then the reauth view's); the user submits again. Fails closed; a later small fix.

## 11. Verification
```
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate accounts && python manage.py migrate accounts 0005 && python manage.py migrate
ruff check . && ruff format --check .
mypy                                          # the curated `files` list in pyproject.toml (237 files at b0eb691); WP1 adds the new accounts / portal middleware modules to it
lint-imports
PARITY=1 TEST_DB_NAME=nr_parity pytest -q -n 6 tests/parity     # three times in a row at the end of Phase 0
PARITY=1 TEST_DB_NAME=nr_parity pytest -q -n 6 tests/parity --cov=apps --cov-report= && python -m tests.parity.check_coverage
python -m tests.parity.mutate                 # every mutant fails or is a written equivalent (Phase 0 and 1 gates)
python -m tests.parity.check_frozen           # no frozen entry changed since expected/baseline.txt
pytest -q -n 6
pytest -q tests/e2e                          # as in docs/ops / .x notes for this PC
```
Known before this plan: `test_env_example_lists_every_settings_key` fails and `test_hostile_input_is_fast[lt]` is flaky under `-n 6`; record the baseline at Phase 0.
UI (Phase 2): `ui-verifier` at 360 / 390 / 768 / 1280, Lighthouse mobile.
Not checked while planning: the `time-machine` and coverage context APIs (look them up with context7 before writing the harness); no test was run.
Manual before deploy: owner and staff sign in (old session stays), one order flow, one purchase, the menus on a phone.

## 12. Owner questions
None open: answered by the approved defaults. **Chosen beyond the brief (say if wrong):**
1. Owner is not a stored role; it is shown as a locked card.
2. `users.manage` and `roles.manage` can be delegated only by an owner.
3. Only an owner adds portal users, reactivates them or changes an email; owners are alerted about every team or role change made by someone else.
4. One `costs.view` permission for cost, stock value, margin and profit everywhere.
5. The Staff role's name is fixed; its permissions and description are editable. "Owner" and "Admin" are reserved names.
6. Order alerts go to users whose role can view orders, the low-stock digest to those who can view stock.
7. A role with users cannot be deleted.
8. A new permission added by a later plan is given to Staff only if that plan says so.
9. Staff can no longer find a personal coupon by typing its code (Phase 2).
10. Role changes ask for the password every time.

## 13. G-pre: plan checked against the code (2026-12-28, office PC, baseline `b0eb691`)

R2 asked for every claim the plan had not checked to be checked against the code. The work was split this way:
- three read-only scouts: capability line references in two halves, and callers / budgets / test references;
- the main session: routes, versions, allauth source, context7, the inventory re-run, the test baselines.

Results are in `docs/plan-027/gates.md`.

| Claim | Result | Change |
|---|---|---|
| 195 portal routes | **195** (resolver walk) | none |
| allauth 65.23 suspend / resume | 65.23.1 installed. `allauth.account.authentication.get_authentication_records` is public; each record has `at` and `reauthenticated`. `ReauthenticationRequired` (`allauth.core.exceptions`) is handled by `AccountMiddleware.process_exception`, which calls `suspend_request`. `resume_request` replays the stored POST through `resolve(path).func` **inside the reauth view's request**. | New note (below): the runtime net does not see a resumed request, so the wrapper must keep its own check. |
| `time-machine` / coverage APIs (context7) | `travel(dest, tick=True)` as a context manager. `Coverage.current()` (≥ 5.0) and `switch_context()` (≥ 5.0; returns the previous context from 7.16), `CoverageData.contexts_by_lineno()`. Installed: coverage 7.18.0, pytest-cov 7.1.0; time-machine is not installed yet (Phase 0 adds it to the dev group). | §5.6: do **not** use pytest-cov `--cov-context` (it calls `switch_context` per test and would overwrite the harness's per-cell context); each xdist worker has its own `Coverage.current()`. |
| Query budgets | Online badge 4 (`test_online_badge.py:157`), PayPal status 7 (`test_counter_paypal_pages.py:312`), service counts 31 / 24 / 11 (`stock/tests/test_returns.py:677`, `test_supplier_payments.py:457`, `test_refunds.py:276`): exact, all match. Team 9 / 12 are **max** caps (`test_users_pages.py:181,185,192`). | wording only |
| `User.save()` callers | Full saves in non-test code: only `create_demo_customer.py:42` (customer row; already on the allow-list), the INSERT in `managers.create_user`, allauth `save_user` on Google sign-up (INSERT, customer), and `docs/ops/deploy.md:74` (WP1 changes it to `update_fields=["password"]`). Every other save names its fields; `set_role` / `change_role` save `[role, is_staff]`. No `post_save` receiver on User. No bulk `.update(role=)` outside tests. | none: the trigger cases of §3.2 cover these |
| Tests that make staff without a service | `.update(role=...)` in 9 test files; `create_user(role=STAFF)` in `test_users_pages.py`; `User.objects.create(role="staff")` at `accounts/tests/test_accounts.py:40`. Pytest runs migrations (no `--nomigrations`), so the seeded Staff row exists outside `transaction=True` tests. | none: the trigger gives these the system Staff role; 45 `transaction=True` modules (no `live_server`) get the §3.2 fixture |
| Non-view callers of `start_cancel` / `refuse_delivery` / `cancel_held` | `counter_paypal.cancel_held` → `start_cancel` (service to service) and `tests/e2e/ops_seed.py:164, :189`. No task, command or script. | WP4 owns `ops_seed.py` |
| Compose and deploy | `tick` (`docker/compose.prod.yml:100`) and `watchdog` (:113) run `loop.sh` directly; `deploy/update.sh:34-35` still says "restore the pre-deploy dump". | as planned in WP1 |
| capabilities.md references | 106 checked: 97 right, 9 corrected (`decline_cancellation`, the counter functions, `collect_status` / `paypal_status`, return approve and exception lines, Tax Free lines, the full `payments/services/gate.py` path, the meaning of `options.py:188`, the purchase history block) | capabilities.md fixed |
| inventory.md | The generator re-run at HEAD gives the same 692 production and 482 test lines (only line endings differ). The header names `inventory-notes.md`, which does not exist: the semantic notes are `sources/scout-S1..S4.md`. | note only |
| `mypy apps config integrations` (§11) | Wrong command: it checks every module and the tests, and gives 6797 errors in 437 files at `b0eb691`. The project runs `mypy` over the curated `files` list in `pyproject.toml`: no issues in 237 files. | §11 fixed; WP1 adds `apps/accounts/{capabilities,actors,permissions,role_services,role_flag,role_selectors}.py` and `apps/portal/middleware.py` to that list (owns `pyproject.toml` already) |
| Test baseline | Unit (`pytest apps tests --ignore=tests/e2e -n 6 -p no:randomly`): **8905 passed, 1 skipped, 2 failed**, exactly the two known ones of R4. e2e: see `gates.md`. | R4 baseline |

**New rule from G-pre (allauth resume).** Every capability wrapper and `fresh_password_required` checks inside the wrapped function, never only in middleware. A POST resumed after the password prompt runs inside the reauth view's request, where `CapabilityDeclaredMiddleware.process_view` has already passed. Test (WP1): a role without the key is refused on the resumed POST.

**e2e preconditions found in G-pre.** These hold for every gate:
- e2e runs only with `-m mobile`;
- the e2e DB must hold the demo customer (`create_demo_customer` with DEBUG on in the shell) whose newest order has no cancel request (`.x/.tmp/plan027/seed_customer_order.py`, rerun-safe; run it before every e2e run, because the cancel test uses up that order);
- the files run one after another (facts 2026-12-22), against the `--noreload` server, which is restarted after any template or Python change;
- `E2E_CUSTOMER_EMAIL` / `E2E_CUSTOMER_PASSWORD` are passed.

Before G-pre, 63 e2e failures came from stale tests, a missing seed, one race and one real tap-target bug (`gates.md`). They were fixed before the baseline was frozen, so G0 starts from a fully green e2e.

## 14. Before the first build step (checklist)
| # | Item | State |
|---|---|---|
| 1 | Plan claims checked against the code (G-pre, §13) | done 2026-12-28 |
| 2 | Unit, static and e2e baselines recorded (`gates.md`) | done 2026-12-28 |
| 3 | G-pre fixes (2 CSS fixes, 6 e2e test files) and plan v1.5 committed; e2e 636 / 636 green after the fixes (`gates.md`) | done 2026-12-28 |
| 4 | Push, so the other PC has the same commit (§9.1) | on the owner's word |
| 5 | The owner names the **build PC**; the other PC stops editing `apps/portal/**`, `templates/portal/**` and the §6 services (§9.2) | owner |
| 6 | The tree is clean at the freeze: uncommitted work of other sessions (on 2026-12-28 the plan-028 docs, `docs/plan-028/` and D0016) is committed or set aside first (§9.6) | owner |
| 7 | Branch `plan-027` from that commit; `expected/baseline.txt` = its sha | first build step |
| 8 | plan-026 and plan-028 are not built at the same time (§9.4; plan-028 depends on plan-027) | rule |

Items 4-6 need the owner. Then the build starts with Phase 0 (no production change) and stops at every red gate (R7).


## Review 1 (2026-12-28)
Sources: `.x/.tmp/plan027/review-adversarial.md` (A1-A16), `review-security.md` (S1-S10). `.x/.tmp/` is git-ignored, so the table says what each finding was.

| Id | Finding | Verdict | Where |
|---|---|---|---|
| A1 | No completeness measure for states | accepted | AC2, §5.1, §5.6 (unreachable lines and constant flags are listed with reasons) |
| A2 | One-request cells miss the cancel-paid gates | accepted | §5.2, §5.3, §5.4 |
| A3 | Recorded values not deterministic | accepted | §5.4, dev dependency time-machine |
| A4 | Freeze rule contradicts later phases | accepted | §5.5, §5.7 |
| A5 | Scans cover too little | accepted | §5.5 |
| A6 | WP1 cannot pass its own gate | accepted | §3.2, §6 WP1 |
| A7 | Trigger can widen or undo a demotion; deadlock | accepted | §3.2 (note 7(b): the adapter already writes only the password; the deploy.md shell line is fixed) |
| A8 | `acting_role` and SYSTEM | accepted | §4.1 (`unlock_cap`; `actions.py:123` uses cancel_paid for money and payments.review for a flag, which is finer than requiring both) |
| A9 | Sock puppets by a delegate | accepted | §7.4 (creation owner-only, chosen over an approval queue), §7 pages |
| A10 | AC8 / AC15 prove too little; D3 | accepted | AC8, AC15, §4 `has_cap`, §6 matrix |
| A11 | Guard semantics | accepted | §4 all-of form and request-chosen keys |
| A12 | Rollback and startup order | accepted | §3.4 |
| A13 | Test edits missing from the list | accepted | §6 list; kind check first (§4) |
| A14 | Sentinel formats | accepted | §5.1 |
| A15 | Dirty tree, separate trees, double claim | accepted (the separate-tree part is replaced by AN10) | §5 precondition, §6, §9.6 |
| A16 | Layering note; texts become untrue | accepted | §4 allow-list; §5.7 item 4 |
| S1 | Activity log leaks to `activity.view` | accepted | §7.5 (search change in Phase 2) |
| S2 | Leak test too narrow | accepted | §6 matrix |
| S3 | Delegated management undoes owner decisions | accepted | §7.4; the service keeps a default Staff role because only an owner can call it, the form requires a choice |
| S4 | Trigger fails open | accepted | §3.2 (without the flag the old role is kept, so only flag-on NULL raises; architecture test as well) |
| S5 | Paid-cancel password depends on the view | accepted | §4.1 `confirmed`; SYSTEM first |
| S6 | Dependencies and unknown keys not enforced | accepted | §4 `has_cap`, integrity check, lint, §3.3 retired keys |
| S7 | No runtime refusal for undeclared views | accepted | §4 middleware; unknown values answer 404 (403 without any base key, which is today's answer) |
| S8 | AC9 and AC10 contradict | accepted | AC9, AC10 |
| S9 | Audit gaps | accepted | §7.3, §3.3 |
| S10 | Shared reauth window, reserved names, money combination | accepted | §7 fresh password, names, warning (keys stay delegable; a warning, not owner-only) |

## Review 2 (2026-12-28)
Re-check of v1.1: adversarial (N1-N10, here **AN**) and security (N1-N4, here **SN**, plus gaps in S1, S7, S9). Sources: the last section of each review file in `.x/.tmp/plan027/`.

| Id | Finding | Verdict | Where |
|---|---|---|---|
| AN1 | Middleware would 403 unconverted views; `base.py` unowned; CBV attributes | accepted | §4 guard and runtime net, §6 WP1 / WP6 |
| AN2 | No mutant catches a removed re-read | accepted | §5 actors, §5.6.3, AC2 |
| AN3 | Run cost | accepted | §5 own run, §5.4, §5.6 budget, §6 matrix |
| AN4 | Frozen clock ties | accepted | §5.4 (`tick=True`), §7 (nonce, time at or after) |
| AN5 | Flag read and transaction | accepted | §3.2 |
| AN6 | Append-only log in 0007 | accepted | §3.3 |
| AN7 | allauth unpinned; prefer suspend / resume | accepted | §6 WP1 cap, §7 (allauth's suspend / resume, reached by the same exception its decorator raises, because the decorator alone cannot force a fresh password) |
| AN8 | Baseline sha; lines move | accepted | §5 files, §5.7 |
| AN9 | Save test too broad | accepted | §3.2 |
| AN10 | Worktrees cannot work | accepted (orchestrator decision) | §5.6.3, §6 |
| SN1 | Flag is not a boundary | accepted | §3.2 (bound to the user id, one helper module; this replaces v1.1's silent "keep the old role" with RAISE) |
| SN2 | Reauth not bound to the POST | accepted | §7 |
| SN3 | Delegate settings changes not alerted | accepted | §7.4 rules 11-12 |
| SN4 | Warning only for the editor; more combinations | accepted | §7, rule 12, capabilities.md |
| S1 gaps | Filter before paging; people emails; order block | accepted | §7.5, §6 WP4 / WP5 |
| S7 | Private marker | accepted | §4 |
| S9 | Refusal row must survive a rollback | accepted | §7.3 (separate connection) |

## Review 3 (2026-12-28)
Confirmation re-checks of v1.2: adversarial verdict **build-ready** (all new findings Minor, here **AC1-AC8** = items 1-8 of that section, not the acceptance criteria of §1); security verdict **buildable**, no Critical / High (here **SF1-SF4** = F1-F4). No design change.

| Id | Finding | Verdict | Where |
|---|---|---|---|
| AC1, SF1 | Nonce keyed by url name loops on allauth resume; confirm flag from `resolver_match` | accepted | §7 fresh password, §4.1 (`confirmed` explicit; `_guards` stays, reason there and §10.10) |
| AC2 | `add_staff` lock order | accepted | §3.2 lock order |
| AC3 | Reset flag is `''` | accepted | §3.2 |
| AC4, SF4 | Refusal row: connection, lost rows, flood, tests | accepted | §7.3 |
| AC5 | Shared test files without an owner | accepted | §6 table (WP5 shim, WP6 pins) |
| AC6 | World clock | accepted | §5.4 |
| AC7 | Flag in later data migrations | accepted | §3.2 |
| AC8 | Whole-project checks trip over sibling packages | accepted | §6 (sequential, per-package checks), §9.4 |
| SF2 | Nonce without expiry | accepted | §7 |
| SF3 | Leak matrix misses POST re-renders | accepted | §6 matrix, §5.6 budget |
| (orch.) | Full leak matrix would slow the normal `pytest -q` by up to 15 min | changed | §6 matrix "Run switch": full run only with `PARITY=1`, 2-key smoke slice always |

## Change log
| Version | Date | By | Change |
|---|---|---|---|
| v1.5 | 2026-12-28 | G-pre | §13 results. capabilities.md: 9 references corrected. WP4 also owns `tests/e2e/ops_seed.py`. §6 test-list paths made exact. No pytest-cov `--cov-context`. New rule: wrappers check inside the function (allauth resume). Unit and e2e baselines in `gates.md`. Before the freeze, 63 e2e failures were fixed: 2 CSS fixes (report modal tools 44 px, activity-log links 44 px below 1024 px), 6 e2e test files brought up to date, and the e2e customer and order seeded. §11 mypy command fixed; §13 e2e preconditions; §14 pre-build checklist. No design change. |
| v1.4 | 2026-12-28 | owner direction | Added §1a, the non-regression contract (R1-R11): G-pre plan check against the code, a full gate after every package (suite, harness, e2e, manual smoke), frozen known failures, a stop rule with one commit per package, gate log `gates.md`, `main` stays deployable, a two-step rehearsed deploy, and a post-migrate deploy check. Added AC17 (parity invariant). No design change; the §6 order line now names the gates. |
