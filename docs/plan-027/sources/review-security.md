# plan-027 v1.0: security review (security-auditor, 2026-12-28)

Verdict: core design holds; no Critical / High. Fix 1-3 before Phase 2, 4 before Phase 1 (WP1).
Verified by the main session in code: labels.py:196-199 (coupon code in object labels), accounts/services.py:471-501
(set_active reactivation sends a new-password link), views_actions.py:51-71 (expected_paid rule depends on the view).

1. **Medium — Activity log leaks protected data to `activity.view`.** `apps/portal/activity/labels.py:196-199` builds labels
   from `c.code` for personal coupons too; the log also shows Team rows (staff emails, role changes, reset requests),
   settings rows (`shop/services/_common.py:144`, old/new values), order activity. Today owner-only. Coupon search by
   `code__icontains` (`marketing/selectors.py:67,113`, plan §10.3) lets a role find a personal code letter by letter.
   Change: mask codes in `object_refs` via `code_for_viewer(personal=…, owner=can_view_personal)`; show log rows by area
   only to holders of that area's key (Team → `users.manage`, Settings → matching `settings.*`, stock money →
   `costs.view` or `suppliers.see_money`); search by code on personal coupons only with `coupons.view_personal`.
2. **Medium — leak test covers only cost, GET, minimal roles.** AC15/§8. Change: for every data key (`costs.view`,
   `coupons.view_personal`, `suppliers.see_money`, `customers.see_totals`, `returns.refund`, `activity.view`, `payments.*`)
   a role with all keys except that one and its dependents; run over GET, POST (empty, valid, invalid → 422 re-render),
   HX, exports, PDF input and the notify outbox context; assert no sentinel.
3. **Medium — delegated user management can undo the owner's decisions / leave accounts behind.** `set_active`
   reactivation emails a new-password link (`services.py:471-501`); `add_staff` creates an account at any email
   (`services.py:349-388`); a staff user with no role lands in full Staff via the trigger. Change: reactivation owner-only;
   `add_staff` requires an explicit `staff_role_id` with the cover rule on the stored role; alert the owners on every
   user/role change by a non-owner (like `notify/shop_alerts.py:63`); "added by" in the Users list; when a delegate is
   deactivated, list the users/roles they created or changed; rule 6 also stops non-owners changing their own email.
4. **Low (WP1) — two trigger behaviours fail open.** §3.2 "Staff with NULL role: assign Staff" + trusting any arriving
   `staff_role_id`. Change: default only on INSERT or when the kind becomes staff; any other UPDATE with NULL role → RAISE;
   missing role row → RAISE; accept a `staff_role_id` change only when the role services set `SET LOCAL nr.role_assign='on'`
   (or an architecture test banning `User.save()` without `update_fields`). Stale full `user.save()` could restore a wider role.
5. **Low — paid-cancel password step depends on the view.** `views_actions.py:51-71` (`expected_paid` 0 on `/act/` only for
   owner). Under the plan the view reads the request-start user, the service a fresh copy. Change: the service refuses a
   paid cancel / refuse unless called from the confirm page behind reauth (e.g. `confirmed=True`); `acting_role(SYSTEM)`
   returns "system" before any key check.
6. **Low — dependencies / unknown keys not enforced at check time.** `has_cap` = `key in caps`; `can_see_purchase_costs`
   treats `purchases.manage_all` as cost; a later data migration may append a key without its deps. Change: `has_cap`
   also requires the key's transitive dependencies (precomputed); system check + test that every stored role is closed
   and holds only registry keys; never reuse a retired key; validate keys when the decorator is applied; lint `|can:"…"`
   literals in templates against the registry.
7. **Low — no runtime refusal for an undeclared portal view** (AC7 is only a test; CI is red). Change: `process_view`
   403 for a resolved `portal:` view without `required_caps`; `require_cap_for` resolvers refuse (404) unknown slug /
   section / `to=`.
8. **Low — AC9 and AC10 contradict.** Services that do not re-read the actor (catalogue, §10.8) keep request-start keys;
   queued Telegram messages are still sent after a key is removed (`notify/services.py:228,253`). Change: money and
   user services re-read the actor; reword the AC.
9. **Low — audit gaps.** Log initial keys on create, name/description before/after on change, final keys on delete,
   role id/name on `staff_created`, Activity row (system actor) for data migrations that change Staff, refused
   escalation attempts (`NotAllowedError`).
10. **Info.** The 300 s reauth window (`base.py:163`) is shared: consider a fresh password for role/assignment POSTs.
    Reserve "Owner" / "Admin" (any case) as role names. Money: one non-owner with `orders.switch_pay_later` +
    `customers.verify` + `orders.process` can turn a PayPal order into a confirmed order with no money: warn on the
    money-keys confirm page or make those keys owner-grant-only. D0006 stays in services (`transitions.py:143-159`,
    `gate.py:733`).

## Re-check of v1.1 (security-auditor, 2026-12-28) — verdict: buildable; fix N1 in WP1, N2-N4 before Phase 2
- S1 resolved with gaps: the area filter (§7.5) must run in SQL before paging (else empty pages and `next_before_id`
  exposes hidden row ids); the "people" filter shows staff emails to `activity.view` (`activity/views.py:97-100`): names
  only unless `users.manage`; the order-page activity block must use the same area filter.
- S2, S3, S4, S5, S6, S8 resolved. S7 resolved + only the guard wrappers set a private marker, the middleware checks the
  marker (not just `required_caps`). S9 resolved + a test that `escalation_refused` written "outside the transaction" still
  lands when a caller wraps the service in `atomic()`. S10 partly (see N2, N4).
- **N1 Low-Medium — `nr.role_assign` is not a security boundary.** Any SQL session can `set_config` a dotted setting;
  `SET LOCAL` outside a transaction does nothing (save silently ignored while the log records a change); prod
  `CONN_MAX_AGE=60` (`config/settings/prod.py:99`) keeps a plain `SET`. Change: flag = target user id(s) via
  `set_config('nr.role_assign', '<id>', true)`, trigger accepts only when `NEW.id` matches; service asserts
  `connection.in_atomic_block`, resets in `finally`, checks `staff_role_id` after save; flag off + different value → RAISE;
  architecture test: only `role_services` and `accounts.services` contain the flag string.
- **N2 Low — fresh password proves "typed after the form opened", not "for this POST".** The session's records include
  the login record; a password typed for a refund in another tab passes (allauth `internal/flows/reauthentication.py`,
  `login.py:24-36`). Change: first POST stores a nonce + time in the session and always raises `ReauthenticationRequired`;
  the resumed request accepts only a password/MFA record newer than that time, then consumes the nonce; salt the signed
  issue time with the session key and url name.
- **N3 Low — delegate settings changes not alerted.** `notify/shop_alerts.py:60` returns unless section is "payments".
  Change: rule 11 covers every settings change by a non-owner and every role edit that adds a money key.
- **N4 Info — money-combination warning only shown to the editor.** Change: include it in the owner alert; also warn on
  `payments.adjust` + `orders.fulfil` and `customers.verify` + `orders.process`.

## Confirmation re-check of v1.2 (2026-12-28) — Security verdict: buildable (no Critical/High)
SN1 resolved (§3.2) · SN2 partly (§7; F1, F2) · SN3 resolved (§7.4 rule 11) · SN4 resolved (§7, rule 12, capabilities.md) ·
S1 gaps resolved (§7.5) · S7 resolved (§4) · S9 resolved (§7.3; F4 hardening).
- F1 Low — on resume allauth calls the view directly (`allauth/account/internal/flows/reauthentication.py:95-99`);
  `deserialize_request` resets only GET/POST/META/path/method (`allauth/core/internal/httpkit.py:40-49`), so
  `request.resolver_match` is the reauth view's. A nonce keyed by `url_name` never matches → endless prompt (fails closed).
  Fix: key the nonce on `request.path_info` + the view's dotted name captured in the decorator; the order confirm page
  passes `confirmed=True` explicitly, not derived from `resolver_match` as `_guards` does today
  (`apps/portal/orders/views_actions.py:58-59`). (Orchestrator verified both allauth lines and `_guards`.)
- F2 Low — a pending nonce has no expiry; any later reauth in the session satisfies it. Fix: lifetime ≤ 5 min, dropped
  on a new GET of the form, one pending nonce per path.
- F3 Low — v1.2 leak matrix (POSTs only on the key's routes) misses e.g. a 422 re-render showing cost on return-refund or
  `purchase_line` for the "all keys but costs.view" role; AC15 promises error re-renders. Fix: for the 11 data keys run
  invalid + valid POSTs on every route the matrix role can reach.
- F4 Low — `user.escalation_refused` opens a new connection per refusal. Fix: close it in `finally`; at most one row per
  actor/action/target per minute (rest counted in the logger).
