# Plan 027: gate log

Rule R8 of [plan.md](plan.md) §1a: a gate without an entry here did not happen. Every entry gives the commit, each command with its real result, the known failures and the manual checks.

## G-pre: plan checked against the code (2026-12-28, office PC)

- **Baseline commit:** `b0eb691` (plan v1.4). The work that followed is below. Results are in plan §13.
- **Plan checks:**
  - three read-only scouts covered 106 capability references, the `User.save()` callers, the service callers, the query budgets and the test references;
  - the main session checked routes (195), allauth 65.23.1, the `time-machine` and coverage APIs (context7), and re-ran the inventory (same 692 / 482 lines);
  - wrong claims fixed: 9 references in capabilities.md, the mypy command (§11), WP4 now owns `tests/e2e/ops_seed.py`, the §6 test paths, and the allauth resume rule (§13).

### Whole-project checks at `b0eb691`
| Command | Result |
|---|---|
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 1142 files already formatted |
| `uv run mypy` (curated list) | Success: no issues in 237 source files |
| `uv run lint-imports` | 7 kept, 0 broken |
| `manage.py check` | 1 issue (1 silenced) — as always |
| `manage.py makemigrations --check --dry-run` | No changes detected |

### Unit suite at `b0eb691`
`uv run --with pytest-xdist pytest apps tests --ignore=tests/e2e -n 6 -p no:randomly -q`

**8905 passed, 1 skipped, 2 failed** in 6:02. These are the two known failures, frozen by R4:
- `apps/accounts/tests/test_accounts.py::test_env_example_lists_every_settings_key`;
- `apps/content/tests/test_page_html.py::test_hostile_input_is_fast[lt]` (timing under `-n 6`).

### e2e at `b0eb691`, first run
How it ran:
- the e2e server `127.0.0.1:8010` (`e2e_settings`, `--noreload`), DB `nrgift_e2e_run`;
- every file on its own, `-m mobile -p no:randomly`.

The result was 29 files, **63 failures**. None of them came from a product bug that plan-027 touches.

| File | Failures | Cause | Fix |
|---|---|---|---|
| test_account_ui | 47, then 5 | The e2e DB had no demo customer, and then no customer order. | Seeded the customer (`create_demo_customer`) and one order (`.x/.tmp/plan027/seed_customer_order.py`). Now 51 / 51. |
| test_reports_ui | 2 | The 2026-12-27 design pass made the modal tools 36 px from 768 px with a mouse; the modal keeps 44 px. | `static/portal/css/reports.css`: the compact rule is removed. |
| test_supplier_pay_ui, test_supplier_refund_ui | 2 + 4 | Since the design pass, Ledger opens the report modal; the tests waited for a page change. | Tests now open and close the modal, and assert that the page stays. |
| test_portal_shell | 2 | `4de335b` moved the product status filter to the count cards. | Tests use the dropdowns that exist (`cat`, `tag`, `sort`). |
| test_stock_ui | 1 | `4de335b` turned `.s-summary` into the "At risk" tile `.s-stat.is-value`. | Selector updated. The staff "no money" checks now also refuse `.s-stat.is-value`. |
| test_users_ui | 2 | The users list is paged (101 portal users in the e2e DB), so the new user was not on page 1. | The test searches the list (`?q=`). |
| test_orders_ui | 1 | Race: the qty was typed before htmx had settled the new ticket, so the change was lost. Reproduced with a script. | The test waits for the settled ticket. |
| test_mobile_layout | 2 | A real bug: activity-log item links were 20 px tall at 768 px. The 44 px rule was dropped below 1024 px. | `static/portal/activity.css`: 44 px up to 1024 px, then 24 px with a mouse. |

Each fixed file was re-run green at once. No assertion about who is allowed or refused was weakened.

### e2e full re-run after the fixes (2026-12-28, 12:55-13:50)
The same set-up, every file on its own. Before the account file, the seed `.x/.tmp/plan027/seed_customer_order.py` gives the customer a newest order with no cancel request. The script is rerun-safe and must run before every e2e run: the cancel test uses up that order.

**All 636 e2e tests are green.** Each file was green in the run, except for three tests that passed on a re-run, so these are the flaky ones known at G0:
- `test_account_ui.py::test_order_page_receipt_and_cancel_form` (4 widths): the earlier run had sent the cancel request on the customer's only order. After the seed: green.
- `test_account_ui.py::test_account_page[...]`: one page load (`goto ... networkidle`) went over 30 s, at `account-settings-768` and then at `account-confirm-1280`. Green on re-run (8 / 8).
- `test_purchase_returns_ui.py::test_return_two_pieces_uses_credit_on_the_next_purchase_then_void[390]`: the toast close button was measured at 43x43 during its `scale(.98)` entry animation; the button itself is 44 px (`portal.css:2063`). Green on re-run (4 / 4).

Totals: account 51, banner 7, cart 5, catalogue forms 8, catalogue layout 21, checkout 7, counter PayPal 19, coupon portal 3, coupon storefront 11, customers activity 4, legal 1, mobile layout 64, offer portal 5, offer storefront 12, orders 7, page html 2, pages 7, PayPal 50, portal shell 26, purchase returns 33, reports 12, returns 4, settings 21, SPA nav 12, stock 121, storefront 20, supplier pay 43, supplier refund 37, users 23.

**G-pre verdict: passed.** The static checks are clean, the unit suite shows only the 2 frozen failures, and e2e is 636 / 636 with the three flaky tests above. This is the baseline for G0.
