# Footer a11y + a stale offer e2e (noticed 2026-12-27, plan-009 slice B UI check)

**What**
1. Storefront footer column titles are `<summary><h5>` (since before plan-009). Lighthouse flags `heading-order` (h5 after h1/h2). Use a styled `<h2 class="fg-t">` or plain text in `<summary>`.
2. Footer column links are 28 px high on desktop and 36 px on phones (accordion open). D0009 wants taps >= 44 px on phones: give `.fg a` `min-height: 44px; display: flex; align-items: center` under 768 px.
3. `tests/e2e/test_offer_portal_ui.py::test_list_and_detail_without_reload` fails: the ended seed offer `zz-autumn` is not in the first list view (probably the list redesign `4de335b` shows active/scheduled first, or pagination). Update the test to open the "Ended" card or reseed.

**Why:** a11y score (98, not 100), tap targets on phones, a red e2e test hides real failures.

**Effort:** 1-2 h together (template + CSS + test).
