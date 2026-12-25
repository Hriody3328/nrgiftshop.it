# Plan 023: Tax Free record on counter sales (no VAT change)
Status: built 2026-12-24 (office PC), NOT yet reviewed (reviewer + security-auditor + adversarial architect pass and ui-verifier still to run, see Build notes) · was: final (owner approved the approach and the Q1-Q2 defaults 2026-12-24) · Created: 2026-12-24
Requirement: owner 2026-12-24. Non-EU tourists in Firenze may ask for Tax Free. The system records only that a tax-free form was made, through which operator, its number and its state. There is **no VAT or tax change**, and **no passport data** in our system.

## Background (to confirm with the shop's commercialista; not legal advice)
- In Italy a non-EU resident can get the VAT back on goods taken out of the EU, above a minimum per store per day (at present just over €70, per our knowledge).
- The tax-free invoice is electronic and goes to the customs' **OTELLO** system.
- Most shops use a tax-free operator (Global Blue, Planet, …). The operator's app or terminal scans the passport, files the form in OTELLO and refunds the traveller after the customs stamp.
- The shop sells at the normal VAT-inclusive price. The VAT side is settled between the operator and the commercialista.

## Goal and acceptance criteria
- AC1: on a counter sale (`channel=store`, Delivered), staff or the owner can add **one** Tax Free record:
  - the operator: a choice list kept in Settings, plus "Other";
  - the form or reference number: 4–40 letters, digits or dashes, unique per operator;
  - an optional short note.
- AC2: state **Issued**, then **Validated** (the customs stamp is confirmed by the operator), or **Cancelled** (the form was voided).
  - Validated and Cancelled are final. A wrong final state is corrected by the owner only, with a reason.
  - Every change is in the order timeline (OrderEvent, form number only, no personal data) and in the ActivityLog.
- AC3: a record is refused when the sale's net total is below `ShopSettings.tax_free_min`.
  - The default is 70.01, editable by the owner on the Payments settings page, so a change in the law needs no code.
  - It is also refused on online orders: the goods must be taken out by the traveller.
- AC4: **no change** to prices, totals, VAT flags, cost, profit, the ledger or stock. The record is information only. Tests assert that the order's money columns and payments stay the same.
- AC5: **no passport or identity data** is stored. The form has no such fields, and the help text says the operator's app holds them (GDPR minimisation).
- AC6: Orders & sales (plan-022), Counter tab:
  - a "Tax free" filter;
  - a "TF" badge on the row with its state;
  - the order detail shows the record with actions for the next state.
- AC7: an owner-only CSV per month for the commercialista: date, order number, total, operator, form number, state, validated date. A download, `hx-boost="false"`. _(Superseded by plan-025: Excel/PDF, no CSV.)_
- AC8: mobile first: 360 / 390 / 768 / 1280, taps ≥ 44 px, 16 px inputs, CSP self-only, D0011 (the add and state forms change the page in place).

## Approach (and rejected alternative)
- New model `orders.TaxFreeRecord(order OneToOne PROTECT, operator, form_number, state, note, created_by, created_at, validated_at, cancelled_at)`:
  - CHECK on the state values;
  - UNIQUE (operator, form_number);
  - an append-only trigger except state changes along the allowed graph.
- Service `apps/orders/services/tax_free.py`:
  - `add_tax_free(order, *, actor, operator, form_number, note)`;
  - `set_tax_free_state(order, *, actor, to_state, reason="", expected_state)`.
  - Both lock the order first, then `fresh_actor`, then check store + Delivered + net total ≥ minimum, then the stale state check, then write, `add_event` and `log`.
- Operators: `ShopSettings.tax_free_operators` (a short list of names) and `tax_free_min`, edited on the Payments page through `update_payments`.
- *Rejected:* marking the sale VAT-free in our data (sgravio). It would change money columns that are frozen by design, and the VAT treatment is the commercialista's work, not this system's.
- *Rejected:* storing passport data to fill the operator's form. It is not needed (the operator's app does it), and it would add GDPR risk.

## Work packages
- **WP1 data:** `apps/orders/models.py` (TaxFreeRecord), `apps/shop/models.py` (`tax_free_min`, `tax_free_operators`), migrations + trigger.
- **WP2 service + tests:** `apps/orders/services/tax_free.py`, `apps/shop/services/settings.py` (PaymentsInput), tests `apps/orders/tests/test_tax_free.py`.
- **WP3 portal:**
  - `apps/portal/orders/views_tax_free.py` (add / state), the CSV view (owner);
  - the `tf` filter in plan-022's `ListQuery` and `annotate_list_extras`;
  - templates: the detail card, the row badge, the settings fields;
  - tests in `apps/portal/tests/`, plus e2e for the add flow.

## Data / migrations
- `orders 00xx_tax_free`.
- `shop 00xx_tax_free_settings`: `tax_free_min` Decimal default 70.01, CHECK ≥ 0; `tax_free_operators` JSON list default `["Global Blue", "Planet"]`.

## Risks
- **Wrong minimum after a law change:** the owner edits it in Settings.
- **A record on a sale that is later refunded (plan-012 Returns):** that plan must cancel the record. Note added for plan-012.
- **Privacy:** the record holds no personal data. Export and erase need no change.

## Verification
- Unit: `uv run --with pytest-xdist pytest apps -n 6 -p no:randomly`.
- `ruff`, `mypy`, `lint-imports`, `makemigrations --check`.
- e2e serial: counter sale, then add Tax Free, then Validate, then the filter, then the CSV.
- ui-verifier at 360 / 390 / 768 / 1280.
- **Independent adversarial review (architect)** before final: it touches orders (CLAUDE.md §6).

## Review 1 (independent adversarial review, architect agent, 2026-12-24)
The review found 0 blockers, 5 major and 7 minor findings. Finding 1 was re-checked by the orchestrator: `reverse_staff_payment` is allowed in any status (`ledger.py:296`), and `Balance.amount_due = total - credits` (`selectors.py:137-143`). Every fix below is part of the plan and overrides the sections above where they differ.

**R1-1 (major).** Eligibility is defined under the order lock:
- `b = balance(locked)`, and the record needs `b.amount_due >= tax_free_min` AND `b.balance <= 0` (fully paid).
- "Net total" means total − Σ credits. It is not plan-022's signed-payments sum.

**R1-2 (major).** A reversal plus a credit can already undo a Tax Free sale today, not only after plan-012.
- An `on_ledger_changed` handler (`apps/orders/apps.py`) watches store orders that have a non-cancelled record.
- When such an order no longer meets R1-1, it writes an OrderEvent `tax_free_review` and calls `alert_owners` (dedupe key per event).
- It never changes the record's state by itself.

**R1-3 (major).** The record is an FK, not OneToOne, with a partial UNIQUE `(order_id) WHERE state <> 'cancelled'`. A voided form can then be re-issued with a new record. The badge and the filter use `Exists` on non-cancelled rows.

**R1-4 (major).** Who enforces what:
- **Trigger:** freezes `order_id`, `operator`, `operator_other`, `form_number`, `created_by` and `created_at`, and refuses DELETE.
- **CHECKs:** state in the set; `validated_at` is set exactly when the state is validated, and the same for `cancelled_at`.
- **Service:** the transitions, and the owner-only correction of a final state. The correction needs a reason, `fresh_actor(owner_only=True)` after the lock, and `expected_state` as the stale check.
- **Audit:** the append-only OrderEvent and the ActivityLog.

**R1-5 (major, privacy).**
- **No free-text note.** Instead an optional short choice: "re-issued" / "customs refused" / "other".
- OrderEvent and ActivityLog hold only `{record_id, state}`, never the form number. A form number is pseudonymous: the operator can tie it to a passport.
- When the order is a privacy subject (plan-022 AC10), `export()` includes the record.
- A typed-email counter sale (no linked account) does not put the record into the privacy export: an unverified email must not unlock a pseudonymous ID. After an erasure the form number is kept as a fiscal record (retention period to be confirmed by the commercialista).

**R1-6 (minor).**
- `operator_other CharField(40)` is required when the operator is "Other".
- UNIQUE index on `(lower(operator), lower(operator_other), upper(form_number))`.
- The number is trimmed and upper-cased, and must match `^[A-Za-z0-9][A-Za-z0-9-]{3,39}$`.
- An `IntegrityError` inside a savepoint becomes a field error, never a 500.

**R1-7 (minor).** Adding a record while a non-cancelled one exists is refused: a 303 back to the card with a message (not a 409; every refusal answers this way). A replay of the same operator and number on the same order returns the existing record.

**R1-8 (minor).**
- `PaymentsInput` gets defaults for the new fields.
- `_clean_payments` checks the operator list: at most 10 names, 1–40 characters each, unique case-insensitively, "Other" reserved.
- DB CHECKs: `jsonb_typeof(tax_free_operators)='array'` and `tax_free_min >= 0`. A JSON list is fine: a short list of names with no relations.
- Labels in `apps/portal/shopsettings/history.py` and `apps/portal/activity/labels.py`.
- **Build after plan-022:** plan-022 WP2/WP3/WP6 come first, then this plan's WP2/WP3.

**R1-9 (minor).** The CSV export:
- Its query is a selector: `apps/orders/portal_selectors.py::tax_free_month(year, month)`.
- It uses `apps.core.csv_export.writer` (formula injection guard), `@require_role(Role.OWNER)`, `@require_GET` and `protect(response, form=False)`.
- The download link gets `hx-boost="false"`.
- It adds a column for the current amount after credits.

**R1-10 (minor, owner question Q1).** Should there be a time limit for adding a record after the sale? Default: **7 days for staff; after that, owner only with a reason.**

**R1-11 (minor).**
- "Validated" means the operator confirmed it, not that we saw the customs stamp.
- The AC4 test also asserts that no `Payment`, `OrderCredit` or `VariantStock` row changes, and that the Order money columns stay the same.

**R1-12 (minor).** The `tf` filter goes into plan-022's `ListQuery` / `annotate_list_extras`, so plan-022 WP6 comes first.

Verified fine:
- The import direction: orders reads shop selectors.
- The lock order: order, then actor, then the record.
- A counter sale is Delivered with exactly one payment.
- `add_event` / `log` take field names only.
- Store orders send no customer mail.
- No VAT, money or stock column is touched.

Open questions: **Q1** time limit (default above). **Q2** the note becomes a short choice list rather than free text (default: the choice list).


## Build notes (2026-12-24, office PC)
- Built WP1 data (orders 0010_tax_free, shop 0007_tax_free), WP2 service `apps/orders/services/tax_free.py` + review handler, WP3 portal (card `_tax_free.html`, `views_tax_free.py`, `forms_tax_free.py`, list filter `tf` + TF badge, owner-only monthly CSV), privacy export, settings fields, it .po entries.
- Deviations: staff correction of a final state is a 403 (not 409); Tax Free form errors show as messages after a 303 back to `#taxfree`; the privacy export lists records only in the full-export branch (typed-email-only store orders keep the minimal export).
- Checks run: unit full suite 7281 passed, 1 skipped, 1 failed (known env.example test), ruff/format clean, mypy 201 files clean, lint-imports 5 kept, makemigrations --check clean; e2e `test_orders_ui` 6/6 (incl. the new Tax Free test), `test_settings_ui` 21/21, `test_spa_nav` 11/11.
- Still to do: reviewer + security-auditor on the diff, independent adversarial (architect) review of the built code (touches orders), ui-verifier 360/390/768/1280 on the order detail Tax Free card, settings Payments page and the TF list filter; fix round.

## Review fixes (2026-12-25)
- Nobody acts on their own order; a replay of the same operator and number is answered before eligibility and the 7-day rule.
- An "Other" name that is a listed operator counts as that operator; names with control or format characters are refused (sale form and Settings).
- A sale with nothing left due never qualifies, even with a minimum of 0.
- A cancelled record's number can be used again (partial UNIQUE, migration `orders 0011`). Reopening a cancelled record is refused when the sale no longer qualifies or its number is on another sale.
- The trigger also refuses an update without a state change.
- A correction back to Validated restores the earlier validation time.
- The review event carries the cause (`why`) and is raised once per cause; the card shows a warning on a live record.
- A second submit of a state form is a quiet no-op; the reason select is always on the add form; add-form errors name the field.
- Timeline shows the new state and the reason in words; CSV has a "Recorded on" column and ignores impossible months.
- Payments alert labels the two Tax Free settings; card and list row layout fixes (long numbers).

## Open owner question
- Is the legal minimum per sale, or per store per day? The code checks it per sale.
