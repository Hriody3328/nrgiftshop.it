# plan-027: behaviour found while planning, kept as is (parity)

**What:** plan-027 §10 lists ten things today's code does that the owner may want to change later, e.g. staff may void a
payment the owner recorded on their own fresh purchase (D3 window), return approve / reject / close and the Tax Free
correction ask no password, staff see "To collect" on Home but not on Customers, a stale paid-cancel confirm is
replayed after the password and refused (`_guards` reads `resolver_match`).
**Why:** plan-027 must not change behaviour in Phase 1, so these stay; each is a small separate change after it.
**Effort:** each 0.5-2 h plus tests; decide one by one with the owner. Source: docs/plan-027/plan.md §10.
