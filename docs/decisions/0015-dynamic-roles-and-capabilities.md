# 0015 — Dynamic roles: capabilities in code, roles in the database

_Status: **Accepted (owner 2026-12-28)** · plan: [plan-027](../plan-027/plan.md) v1.4 · updated 2026-12-28 (§1a non-regression contract; reviews 1-3; adversarial: build-ready, security: buildable)_

## Context
The portal knows two fixed roles, owner and staff, tested by name in services, views, templates and the menu. The owner wants to see what each role contains, change what staff may do, make new roles and assign them, without breaking what is built.

## Decision
- A **capability** is defined in code (`apps/accounts/capabilities.py`). The UI cannot invent one, because only code can check it.
- `User.role` stays the **account kind** (owner / staff / customer). Configurable roles are `StaffRole` rows; each staff user has exactly one.
- The **owner** has every capability, always, by kind. **Staff** is a system role seeded with today's powers; it can be edited.
- The role's keys are copied to the user row by database triggers, so a check costs no query and revocation applies on the next request. The triggers fail closed: they never move a staff user to another role unless a role service asks.
- A check needs the key **and its dependencies**. An undeclared portal view is refused at runtime.
- Views and entry-point services both check the capability.
- Nobody grants what they do not hold. Adding or reactivating portal users and changing emails stay with the owner; owners are told about changes made by others. Role changes need a fresh password and are logged.
- Money and safety invariants (D0006, ledger, own-order ban, stock and refund guards, last owner, admin = owner) are not capabilities.
- A parity test freezes today's behaviour before the conversion; its completeness is measured by coverage, template flags and a mutation sweep.
- **No conversion without the harness, no step without a full gate** (owner, 2026-12-28; plan-027 §1a). Today's roles and privileges must not change until the owner changes a role.

## Consequences
- A new portal route must declare its capability; a new capability needs a registry entry and, if staff should have it, a data migration.
- `role == "owner"` in business code is allowed only for account-kind rules.
- One derived column on `User`, kept by triggers; application code never writes it.
- Django `Group` / `Permission` are not used.
