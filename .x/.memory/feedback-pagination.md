# Pagination rule (user, 2026-12-10, updated same day)
- Desktop / tablet (>= 768 px): classic numbered pager (prev / 1 2 3 … / next) + rows-per-page menu.
- Phones (< 768 px, with JS): scroll loading — the next page's rows are appended when the end comes into view
  (templates/portal/products/_more.html, #p-more, hx-trigger "intersect once", hx-select-oob). Numbered pager hidden.
- Dropdowns with long option lists also scroll-load (combo.js).
