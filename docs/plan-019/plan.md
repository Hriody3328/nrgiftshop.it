# Plan 019 — Confirm a purchase (lock it against edits)
Status: built (not committed) · Created: 2026-12-21 · Requirement: owner 2026-12-21 ("a purchase can be confirmed; after that it can be voided but never edited")

## Goal and acceptance criteria
- A purchase gets a **Confirm** action. A confirmed purchase can no longer be edited (header, lines, bill total) by anyone, the owner included.
- Stock still enters on save (no draft state). Confirm only locks.
- Who may confirm: the owner (any purchase), or the staff author while their 24 h edit window is open (the same rule as edit).
- After confirm only the **owner** may void it. Staff may still void their own unconfirmed purchase inside the window.
- Payments are not touched: recording and voiding payments keeps its plan-018 rule (owner, or the author inside the window), confirmed or not.
- A purchase whose rates exclude IVA cannot be confirmed without a bill total (the bill total is set only through Edit, and payments need it).
- Existing purchases stay unconfirmed (owner 2026-12-21).
- Confirm is final: there is no unconfirm.
- The confirm is logged (`stock.purchase_confirmed`) and shows in the purchase history and the activity log.

## Approach
- `Purchase.confirmed_at` + `confirmed_by` (nullable, a pair constraint). Migration `stock/0007`.
- Service `confirm_purchase(purchase_id, *, actor, loaded_at)` in `apps/stock/services/purchases.py`: Purchase row lock → fresh actor (person only) → `check_may_change` (window, not voided) → not already confirmed → stale check → bill total present when rates exclude IVA → write + log.
- `update_purchase` raises `LockedError("This purchase is confirmed and can no longer be edited.")` after the row lock.
- `void_purchase` raises `PermissionDeniedError` for a non-owner on a confirmed purchase.
- `check_may_change` itself is **not** changed: payments call it and must keep working after confirm.
- Rejected: a Draft state where stock enters only on confirm (owner chose stock on save; a draft would split stock, payments and reports).

## Work packages
1. Model + migration: `apps/stock/models.py`, `apps/stock/migrations/0007_purchase_confirm.py`.
2. Service: `apps/stock/services/purchases.py` (confirm, void rule), `apps/stock/services/purchase_edit.py` (edit lock).
3. Selectors: `apps/stock/selectors/purchases.py` (`confirmed_at`, `confirmed_by_name` in the header).
4. Portal: `apps/portal/stock/views_purchases.py` (detail flags, edit gate, void gate, new `purchase_confirm` view), `forms.py` (`ConfirmForm`), `urls.py`, `texts.py` + `apps/portal/activity/labels.py` (history line, label).
5. Templates: `purchases/detail.html` (Confirmed pill, Confirm button, notes), new `purchases/confirm.html`.
6. Tests: `apps/stock/tests/test_purchase_confirm.py`, `apps/portal/tests/test_purchase_confirm_pages.py`.

## UI (phone first)
- Detail header: "Confirmed" pill. Unconfirmed + may edit: **Edit** and **Confirm** buttons side by side (both ≥ 44 px).
- Confirm page (like the void page): "Confirm purchase ACQ-…?", what it means ("it can no longer be edited; only the owner can void it"), buttons Confirm / Cancel. One column at 360 px.
- Detail of a confirmed purchase: a note "Confirmed by X on d/m/Y. It can no longer be edited."

## Risks
- Payments must keep working after confirm (they share `check_may_change`): covered by a test.
- Stale confirm (the purchase was edited after the page loaded): `loaded_at` check → 409.
- Double confirm (two tabs): the second gets LockedError → 409 with a message.

## Verification
- `uv run --with pytest-xdist pytest apps/stock apps/portal -n 6 -q -p no:randomly`
- ruff, ruff format --check, mypy, lint-imports, makemigrations --check.
- Browser: detail → Confirm → detail shows Confirmed, no Edit; edit URL redirects; staff void denied; payment still works. 360 / 1280 px.
- Adversarial review (CLAUDE.md §6: touches stock and payments) by an independent agent.
