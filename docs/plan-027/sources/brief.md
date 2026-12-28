# plan-027 brief: Dynamic roles and capabilities (owner request 2026-12-28)

## Owner's words (romanized Bangla, translated)
- "Can you build role definition and a way to assign users to those roles? I want to use the two roles owner and staff
  dynamically, so that one can see what each role contains."
- "Before this work there must be a big plan: since everything becomes dynamic and a lot of work is already done, make
  100% sure no issue comes to that work."
- "Don't ask me anything now. Scouts list every place, the architect writes the plan, then complete the adversarial
  review. I approve all your default plans; go that way. Make sure the existing work gets no problem."

## Approved defaults (binding; the owner approved them without questions)
1. **Capabilities live in code** (a registry: key, area, label, help text, sensitivity). The UI cannot invent a capability,
   because only code can check it. Roles live in the DB and hold a set of capability keys.
2. **Owner** = system role, locked: always every capability (also future ones), cannot be edited or deleted.
   At least one active owner always (the existing rule stays).
3. **Staff** = system role seeded with **exactly** today's staff powers. It can be edited. New roles can be created.
4. **One role per portal user** (default). Customers stay storefront users and are not portal roles.
5. **No escalation:** nobody can grant a capability they do not hold; managing users and roles is a capability that
   only the owner holds by default; role and capability changes need reauth and are written to the Activity log.
6. **Money invariants stay outside roles** and can never be switched off by a role: no order confirmed and no PayPal money
   recorded without a verified PayPal capture (D0006); the stock / ledger / refund safety rules in services stay.
7. **Phases, each with its own review, the next starts only when the previous is green:**
   - **Phase 0 – parity harness, no behaviour change:** a test that records today's answer for every portal URL × role
     (anonymous, customer, staff, owner; GET and POST), the service owner checks, and what staff cannot see (cost,
     profit, margin, prices where hidden, stock value). Its expected table is frozen before Phase 1.
   - **Phase 1 – engine + conversion, no visible change:** registry, Role / assignment models, seeded Owner + Staff,
     every check converted to capabilities; the Phase 0 harness must pass unchanged; query budgets must not grow.
   - **Phase 2 – UI:** Roles page (each role's capabilities grouped by area), create / edit roles, choose a role on the
     user page; mobile first.
8. Project rules: D0008 SOLID (thin views; services own rules; selectors for reads), D0009 mobile first, D0011 portal
   hx-boost (no inline script / style, page JS in the base, `htmx:load`), D0012 portal English only, D0006 money gate.
   Orders / payments / refunds / stock / delivery touch → independent adversarial review (CLAUDE.md §6).
9. Coordination: another PC (office) changes portal templates and CSS; the build must say how to avoid conflicts.

## Inputs
- Mechanical inventory: `docs/plan-027/inventory.md` (692 production lines in 174 files, 482 test lines in 125 files),
  raw `.x/.tmp/plan027/inventory.tsv`, partitions `part-S1..S4.tsv`, `part-tests.tsv`.
- Scout notes: `.x/.tmp/plan027/scout-S1.md` (accounts, core, shell, team, settings, storefront, notify),
  `scout-S2.md` (orders, payments, sales, returns, reports), `scout-S3.md` (catalogue, stock, purchases, suppliers),
  `scout-S4.md` (marketing, content + the test suite, URL enumeration, query budgets).
- Rules: `docs/BRD/04-portal.md` §4, `docs/BRD/08-menus.md`, `docs/decisions/0006`, `0008`, `0009`, `0011`, `0012`;
  `CLAUDE.md`; `.importlinter` (layer contracts; `accounts` is a low layer).
