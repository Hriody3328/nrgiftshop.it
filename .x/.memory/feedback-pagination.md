# Pagination rule (user, 2026-12-10, updated same day)
- Desktop / tablet (>= 768 px): classic numbered pager (prev / 1 2 3 … / next) + rows-per-page menu.
- Phones (< 768 px, with JS): scroll loading — the next page's rows are appended when the end comes into view
  (templates/portal/products/_more.html, #p-more, hx-trigger "intersect once", hx-select-oob). Numbered pager hidden.
- Dropdowns with long option lists also scroll-load (combo.js).

**Update 2026-12-10 (user):** phone scroll is a *window*: past 100 products in the list, pages far above
the screen are taken out; scrolling back up loads them again (and pages far below are taken out).
Built in static/portal/catalogue.js ("phone scroll window"), data-* on #p-more (_more.html, data-keep=100).
