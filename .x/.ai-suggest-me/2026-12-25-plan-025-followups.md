# plan-025 follow-ups (not done in the fix round)

1. **Report presenters read `Order.objects` directly** (`apps/portal/orders/reports.py` `slip_data`,
   `receipt_data`). D0008 puts reads in selectors. The code moved here from the old slip/receipt
   views, so it is not new. Fix: a `report_order(number)` selector in `apps/orders/selectors.py`
   (the order row + `staff_order_view`), used by both presenters. Effort: ~30 min + tests.

2. **One user can keep the PDF engine busy** (security audit L1, third part). The lock is one PDF at a
   time across the workers; a user who presses PDF again and again makes others wait (up to 4 s, then
   a "busy" page). Staff-only portal, so accepted for now. If it ever matters: a per-user rate bucket
   on the PDF endpoints (the `RateBucket` model in `apps/core/models.py`). Effort: ~1 h.

3. **Card CSS is written twice** in `static/portal/css/report-doc.css` (`.r-doc:not(.r-wide)` at
   639 px and `.r-wide` at 899 px). Plain CSS cannot share the rules across two breakpoints; a comment
   now says to keep them in step. A container query (`@container`) with one breakpoint per wrapper
   class would still need two blocks. Leave as is unless the cards change often.
