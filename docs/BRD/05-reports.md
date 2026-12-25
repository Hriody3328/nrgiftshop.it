# 05 — Reports

_Status: draft v0.1 · links: [overview](00-overview.md) · [03 stock & profit](03-inventory-purchasing.md)_

Every report has: date range (Today · 7 days · This month · Custom), filters where useful, a phone-friendly view (summary cards first, then the table), and Excel / PDF export (owner 2026-12-25, no CSV). 🔒 = owner only.

## MVP reports (v1)
| # | Report | Answers | Main figures |
|---|---|---|---|
| R1 | **Daily dashboard** | How is today going? | Orders, sales €, cash to collect, 🔒 gross profit |
| R2 | **Sales summary** | How much did we sell? | Orders, revenue, avg order value, discounts given. By day, category, channel (online / store), payment option (A/B/C) |
| R3 | **Dues / receivables** | Who still owes us money? | Open orders with balance, by age (0–2 d, 3–7 d, 8+ d), total due |
| R4 | **Cash collection** | What did each person collect? | Payments by method and by staff member, per day. Use it to close the cash drawer. |
| R5 | 🔒 **Profit by product / variant / category** | What actually makes money? | Qty sold, revenue, FIFO cost, gross profit, margin % |
| R6 | 🔒 **Rate change impact** | What did the new purchase rate do to profit? | Per product: old vs new lot cost, margin at each, profit earned from each lot, suggested price |
| R7 | **Stock status** | What do we have? | Per variant: on hand, reserved, available, low stock, sold out. 🔒 value at cost |
| R8 | **Purchase register** | What did we buy, when, at what rate? | Purchases by date, supplier and product, qty, rate, total. Rates and totals follow D3: owner sees all; staff see only their own purchases for 24 h after creation (rule locked in the plan-014 hand-off; use `purchases.totals_with_cost` only for rows the viewer may see). |

## Phase 2 reports
| # | Report | Purpose |
|---|---|---|
| R9 | 🔒 Purchase rate history | Rate trend per product and supplier over time (chart) |
| R10 | Slow-moving / dead stock | Items not sold in 60 / 90 days, 🔒 money tied up |
| R11 | Stock movement ledger | Every in and out per product, with who and why. For audits. |
| R12 | Offer performance | Sales and 🔒 margin during each offer vs before it |
| R13 | 🔒 PayPal reconciliation | PayPal captures vs orders, PayPal fees, refunds. Finds mismatches. |
| R14 | Orders pipeline & delays | Orders stuck in New or Confirmed too long, cancellation rate and reasons |
| R15 | Customers | Top customers, repeat orders, by city / CAP |
| R16 | Occasions & seasonality | Sales by occasion (Natale, Festa della Mamma…) to plan stock |
| R17 | Returns & damage | Returns by product and reason, return rate, damaged qty, 🔒 loss at cost, write-offs |
| R18 | Offer stock | Per offer line: offer qty, sold, left, 🔒 margin at the offer price |
| R19 | Ratings by product | Average, count, share of 1–2★, latest low reviews |
| R20 | Coupon performance | Per coupon: orders, revenue, discount given, 🔒 margin after discount, new customers |

## Suggested priority
R1 → R3 → R4 → R2 → R7 → R5 → R6 → R8. Dues and cash come first because they protect money every day. Profit reports come once enough deliveries have FIFO costs.
