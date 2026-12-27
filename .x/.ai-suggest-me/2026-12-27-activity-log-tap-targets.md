# Activity log links are too small for the mobile layout test (found 2026-12-27, office PC)

`tests/e2e/test_mobile_layout.py::test_portal_ops_layout_owner[768]` and `[1280]` fail on HEAD e40840f
(found while fixing the login page; not caused by it, the login change only touches `.auth`):
/portal/activity-log/ row links (actor e-mail, order numbers, product "P8 Rosa ...") are 20 px tall at
768 px and 18 px at 1280 px. Likely from the list-pattern redesign (4de335b). Fix idea: give the row
links (`templates/portal/activity/`) a 44 px tap area (min-height / padding, or a card-wide link) below
the desktop compact breakpoint, and check what the test expects at 1280. Waits for the owner.

## Also found 2026-12-27 (office PC), not caused by the purchase view change
- `tests/e2e/test_stock_ui.py::test_e7_damaged_mark_write_off_and_repair` fails at line ~1172:
  `page.locator(".s-summary").count() == 1` on /portal/damaged/ (the damaged list redesign in the list
  pattern, 4de335b, likely dropped `.s-summary`). Test or page needs updating.
- Purchase payment box on phones: the "Total" amount wraps ("€2,080.0" / "0") because `.s-paysum` uses
  `repeat(auto-fit, minmax(104px, 1fr))` and the cards stay narrow. Pre-existing.
