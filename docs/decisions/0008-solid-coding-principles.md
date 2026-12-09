# 0008 — Coding principles: SOLID, applied the Django way

_Status: **accepted** · 2026-12-09 · required by the project lead for all code_

## Context
The shop handles money, stock and personal data, and it will grow plan by plan (16 plans). Code must stay easy to change without breaking the money rules. The project lead requires SOLID principles in all code.

## Decision
SOLID is applied with Django idioms, not with Java-style class hierarchies. Each rule has a concrete meaning here:

| Principle | What it means in this project | Example |
|---|---|---|
| **S — Single responsibility** | One module, one reason to change. **Views** only read input and render. **Forms / serializers** only validate. **Services** hold business rules and transactions. **Models** hold data and DB constraints. **Selectors** (read-only queries) are separate from services (writes). Templates have no business logic. | `orders/services.py` places orders; `orders/selectors.py` lists them; `orders/views/checkout.py` only calls them. |
| **O — Open / closed** | New behaviour is added by **plugging in**, not by editing working code. | Pricing **providers** (base → offer → coupon → shipping → deposit) added to `quote()` without changing it; the **hook registry** (`on_payment_recorded`, `on_delivered`); the **transition table as data**; `shop_tick` task registry. |
| **L — Liskov substitution** | Any implementation of an interface can replace another without callers noticing: same inputs, same result types, same errors. | Every pricing provider follows the same `quote / reserve / release / consume` contract; a fake PayPal client in tests behaves exactly like the real one; any mail or AI provider adapter can replace another. |
| **I — Interface segregation** | Small, focused interfaces. A caller depends only on what it uses. | Staff code imports order **selectors** without cost fields; owner-only cost lives in `OrderLineCost`; the AI bot gets three read-only tools, not the order service; the stock contract exposes only `reserve / release / consume_fifo`. |
| **D — Dependency inversion** | Business code depends on **abstractions**, not on outside services. Concrete clients are chosen in settings. | `integrations/paypal`, `sendcloud`, `telegram`, `ai`, `mail` each expose a small `Protocol`; services receive the client, tests pass a fake. No service imports `requests` or an SDK directly. |

**Supporting rules**
- Dependencies point one way: `accounts / audit / notify` ← `catalogue` ← `stock` ← `orders` ← `payments`; lower layers notify upper ones only through hooks. No import cycles (checked in CI).
- No "god" modules: a service file over ~400 lines or a function over ~50 lines is split.
- Type hints on all service and integration functions; `Protocol` for every adapter.
- Prefer functions and small classes over deep inheritance. Django's own base classes (Model, Form, View) are fine.
- DRY with care: shared rules live once (one pricing engine, one balance formula, one gate), but similar-looking UI code is not forced into one abstraction.
- Every rule above is checked in review (`reviewer` agent) and, where possible, by tools: `ruff`, `import-linter` contracts for layer and app direction, `mypy` (or pyright) on `services` and `integrations`. Exact tools are confirmed in plan-001.

## Consequences
- A little more structure (services, selectors, adapters) than a quick Django app, in exchange for safe changes and easy testing.
- Each plan's "Work packages" names the service, selector and adapter files it owns.
- A pull request that puts business logic in a view, template, admin or model `save()` is sent back.
