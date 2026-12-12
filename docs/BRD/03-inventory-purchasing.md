# 03 — Stock, purchases and profit

_Status: draft v0.1 · links: [overview](00-overview.md) · [decision 0003](../decisions/0003-inventory-costing-fifo.md)_

## 1. What the owner wants to know
- What did we buy, **when, from whom, how many, at what rate**?
- How much stock is left, and what is it worth at cost?
- When the purchase rate changes, **how does profit change**, using the old rate vs the new rate?

## 2. Purchases (stock in)
Entering a purchase must take seconds on a phone:
1. **+ Purchase** → choose the supplier (optional) → date (default today)
2. Add lines: search the product → **pick the variant** (skipped when there is only one) → qty → **unit rate** → next line
3. Save. Each line becomes a **lot** in stock.

Each lot keeps: **variant** (SKU), supplier, date, qty bought, qty left, unit cost, and an optional note or invoice number. Lots are never overwritten, so the full rate history is kept.

Other stock movements, each with a reason and the user who made it:
- **Adjustment** (count correction, damaged, gift / sample): owner only, with a note
- **Return to supplier**
- **Customer return**: back into stock at its original cost (default), or into **Damaged stock**. See [09-returns.md](09-returns.md).
- **Damaged stock** is counted separately. It is never sold, and its cost shows as a loss when written off.
- **Offer qty** is not a movement. It is a limit on how much of the normal stock sells at the offer price ([01 §5](01-storefront.md)).

**IVA in the rate (Q23):** owner setting "purchase rates include IVA: yes / no", to be confirmed by the accountant. Default **yes** until set (cost includes IVA, so profit is never shown too high). Each lot stores which mode it was entered in.

## 3. Costing: FIFO lots
- Stock, lots and FIFO are kept **per variant** ([D0007](../decisions/0007-product-variants.md)).
- A sale uses stock from the **oldest lot first**.
- If one sale spans two lots (e.g. 3 pcs at the old € 10 + 2 pcs at the new € 12), the order line stores both parts, so its cost is exact: € 54.
- Cost and profit are fixed when the order is **Delivered** (or at a counter sale).
- Why FIFO and not average cost: see [decision 0003](../decisions/0003-inventory-costing-fifo.md).

## 4. Profit
For each order line: `profit = selling price after offer and coupon share − FIFO cost`.
For each order: the line profit minus the discounts, plus shipping charged minus shipping cost (optional), minus PayPal fees (taken from the capture).

## 5. Rate change analysis (old vs new rate)
When a new lot comes in at a different rate, the variant's **stock card** shows the table below ([plan-004](../plan-004/plan.md)). The product page in the portal links to the stock card of each variant ("Stock and rates"). Rates are compared only between lots of the same IVA mode:

| | Old lot | New lot |
|---|---|---|
| Unit cost | € 10.00 | € 12.00 (+20 %) |
| Selling price | € 25.00 | € 25.00 |
| Profit per unit | € 15.00 | € 13.00 |
| Margin | 60 % | 52 % |
| Qty left in lot | 3 | 20 |

It also shows:
- **Suggested price** to keep the old margin (here € 30.00). One tap updates the selling price (owner only).
- **Sold-profit split**: in a period, profit earned from old-rate stock vs new-rate stock.
- The "Purchase rate history" report shows the trend across all lots. See [05-reports.md](05-reports.md).

## 6. Alerts
- **Low stock:** available ≤ reorder level (set **per variant**, default 3). Shown on the portal dashboard, and sent to **all active portal users (owner and staff)** as **one Telegram digest each morning**.
- **Rate jump:** a new lot ≥ 10 % above the previous one is flagged on the dashboard (owner).
