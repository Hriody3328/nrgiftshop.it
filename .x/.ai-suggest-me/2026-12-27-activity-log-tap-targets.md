# Activity log links are too small for the mobile layout test (found 2026-12-27, office PC)

`tests/e2e/test_mobile_layout.py::test_portal_ops_layout_owner[768]` and `[1280]` fail on HEAD e40840f
(found while fixing the login page; not caused by it, the login change only touches `.auth`):
/portal/activity-log/ row links (actor e-mail, order numbers, product "P8 Rosa ...") are 20 px tall at
768 px and 18 px at 1280 px. Likely from the list-pattern redesign (4de335b). Fix idea: give the row
links (`templates/portal/activity/`) a 44 px tap area (min-height / padding, or a card-wide link) below
the desktop compact breakpoint, and check what the test expects at 1280. Waits for the owner.
