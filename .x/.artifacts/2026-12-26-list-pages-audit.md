# Portal list pages vs the stock list (audit 2026-12-26, read only)

Owner asked: do all list pages follow the stock list pattern, with the same fonts and font sizes?
Method: dev DB, owner session, Playwright at 1280 and 390 px, computed styles of each part, plus
screenshots (`.x/.tmp/listaudit/`). No horizontal scroll and no console errors on any page.

## Baseline: /portal/stock/
- Title Playfair Display 18px / 600 (22px on phones), red count pill Inter 12px / 600.
- State cards with icon + count (82 px high at 1280, 95 px on phones, 3 per row on phones).
- Search toolbar (input 40 px, 14px text; 48 px / 16px on phones) + combo filter.
- Table: header 11.5px / 600 uppercase, rows with the name 14px / 700 (16px on phones), meta 13px.
- Small pills 10px / 600 (17 px high), numbered pager with rows per page.
- Fonts everywhere: Inter for text, Playfair Display for titles, monospace for codes.

## Pages on the pattern (with small differences)
| Page | Differences from stock |
|---|---|
| Purchases | status pills 13px bold (26 px high); cards 100 px high (extra "Due €" line) |
| Orders & sales | status pills 13px bold; extra segment (All / Online / Counter) + Filters button (intended) |
| Suppliers | pills 12.5px bold; name 15px; cards 100 px high; sub text 12.5px |
| Customers | level pills 12px, money pills 12.5px bold; name 15px; "Verified (profile incomplete)" pill wraps to 2 lines |
| Returns | pills 12px; number 15px Inter, not monospace like the other document numbers (NR- in Orders is monospace) |
| Coupons | code 14px monospace; pills 10px (same as stock) |
| Offers | title 15px; pills 10px (same as stock) |
| Purchase returns | no state cards; the third filter ("All returns") is a native select, not the combo |

Row first-line sizes in use: 13.5 / 14 / 14.5 (mono) / 15px. Pill sizes in use: 10 / 10.5 / 12 / 12.5 / 13px.

## Pages off the pattern
| Page | What differs |
|---|---|
| Products | own layout: no cards, filters in a framed bar, search 34 px / 13px, title 20px, count pill 11px, HTML table, name 13.5px / 600, SKU monospace chip 10.5px, pills 10.5px |
| Categories | count is plain grey text (no pill), tab chips instead of cards, "+ New" round small button (30 px), no search, 2-column card grid |
| Damaged stock | one value box instead of cards, no search, no table header, no product image |
| Adjustments | no cards, no search; empty-state "+ New adjustment" round small button (dev DB has no rows, so the rows were not compared) |
| Today's deliveries | header sits higher, count plain text, no search, card grid (a task page) |
| Needs review | plain table: header in normal case grey, money left-aligned, count plain text, "Open money panel" wraps, pager text only |
| Activity log | no count, "Filters" button instead of search, every entry a separate card, underlined links |
| Users | count plain text, settings tabs as chips, "+ New staff" round button, cards instead of rows |
| Tax Free | a report viewer (plan-025), not a list: left out |

## Step 1 done (2026-12-26, CSS only, not committed)
- One pill size on every list = the stock list's (global `.p-pill`: 10px / 600 on a desktop, 11.5px on
  phones): list overrides removed in `stock.css` (`.s-pdue`, `.s-supdue` / `.s-supcred`,
  `.s-supnameline .p-pill`), `css/orders.css` (`.s-ptype`), `css/returns.css` (`.r-c-status`),
  `customers.css` (`.c-level`). Purchases / Orders pills keep 19 px height (`.s-pf-v` wrap padding).
- Row first line = the stock list's: names Inter 14px desktop / 16px phones (suppliers, customers,
  offers); document numbers monospace 14px (purchases, orders, purchase returns, returns RES- and NR-).
- Checked at 360 / 390 / 768 / 1280: no sideways scroll, no console errors; cut text at 360 px is the
  same as before; at 768 px a guest customer whose name is a long email now ends with "…" (16px name,
  as the stock list).
- Not changed: Products (own layout, step 3), card heights, Purchase returns cards / select (step 2).

## Step 2 done (2026-12-26, not committed)
Needs review, Purchase returns, Damaged stock and Adjustments now use the stock list pattern
(`s-listpage`, count pill, `.s-table` with a header row, `stock/_pager.html`).
- **Purchase returns:** cards with counts (owner value card "Credit this month · n returns", All,
  This month, Live, Voided) replace the native "voided" select; `?show=` filter, old `?voided=0/1`
  links still work. Selectors `return_show_counts`, `month_credit_with_cost`.
- **Damaged stock:** value card "At risk · n units" (owner only, no money for staff), cards All /
  From stock / Customer return, live search (name or SKU), header row, product image, Write off /
  Repair at the right of the row from 768 px. Selector `damaged_counts`, `?source=`.
- **Adjustments:** cards All / Added / Removed / This month, live search, header row, product image.
  Selector `adjustment_counts`, `?show=`.
- **Needs review:** template + CSS only (its view is shared with the PayPal work): header row,
  order number monospace 14px, reason pill, Total / Paid / Balance right-aligned, balance red when
  something is owed (`.pm-owed`; `.pm-due` is the collect page's class), pager.
- Checks: ruff OK; unit tests 280 passed (+ 2 new: card counts and filters for Adjustments and
  Damaged) and `test_payments_portal` 57 passed after the last change. Browser at 360 / 390 / 768 /
  1280 (owner, and staff on Damaged): no sideways scroll, no console errors, phone taps ≥ 44 px, no
  cut text; card click and live search swap the list without a reload (`window.__spa`). Adjustment
  rows were seen from a test-DB render (the dev DB has no adjustments).
- Left for step 3 (needs the owner's word): Categories, Users, Activity log, Deliveries, Products.

## Step 3 done (2026-12-26, not committed)
- **Products** (implementer agent, checked here): status cards All / Online / Offline / Needs a price / Demo
  with counts (`product_status_counts`, the list's own filters), refreshed by the live search; status select
  removed; stock list type (title, count pill, 40 px search, header row, name 14/16px, SKU plain); desktop
  filter row without its frame, white fields. Table / site view, sorting, bulk select and export unchanged.
- **Users**: cards All / Owners / Staff / Inactive (`team_counts`), live search (name, email, username), the
  suppliers-style rows (initials avatar), header row; fixed 50 rows a page (no rows-per-page menu: every form
  on the users pages posts to /portal/users/, A14). Settings tabs kept.
- **Categories**: the three kinds are the cards with counts (`term_counts`), heading = the kind shown, header
  row (name | products | status | order), picture, English name under the name, status pills, arrows at the
  row's end. No search (short list, its order is the shop's).
- **Activity log**: one filter row (order number on Enter, person and area send at once), table when | who |
  what | item, cards on phones, "Older" pager kept. No count and no cards: the audit selector never counts.
- **Today's deliveries**: cards All / To take out / Out for delivery / To collect (the route and the bulk
  "Out for delivery" follow the stops shown); action cards kept; address in the row-name type, order number
  monospace on its own line.
- Checks: ruff OK, `manage.py check` OK, no migrations; 819 tests passed (users, team, settings, activity,
  deliveries, taxonomy, products, offers, home, spa shell, catalogue, and the step 2 files). Browser 360 / 390 /
  768 / 1280 (owner; staff on Products): no sideways scroll, no console errors; card taps, live search (cards
  update), category arrows and activity filters work without a reload. E2E suites not run.
