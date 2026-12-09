# 0007 — Product variants: stock, price and lots live on the variant (SKU)

_Status: **accepted** · 2026-12-09 · BRD: [00 §6.1 Q24–Q25](../BRD/00-overview.md)_

## Context
The owner wants one product in several kinds, e.g. a bouquet in Small / Large, or a bag in red / black, each with its own price and stock.

## Decision
- `Product` keeps the shared data: names and texts (IT/EN), category, occasion, recipient, images, reviews.
- `ProductOption` (max **2** per product, e.g. "Size", "Colour") and `OptionValue` (IT/EN labels).
- `Variant(product, sku, values, price, weight_g, image?, low_stock_threshold, active)`. A product without options has **one default variant**, so every product sells through a variant.
- **Everything about money and stock points at the variant:** cart lines, order lines, `ProductStock` lock row, `StockReservation`, purchase lines, FIFO lots, `OrderLineLot`, returns, damaged stock, offer lines, coupon scope (product or category, applied per variant line).
- Offer: choosing a product adds all its active variants with the same discount. A variant can be left out. Offer qty is **per variant** and ≤ that variant's stock.
- Reviews stay on the product (not the variant).
- The storefront card shows "from € X" when variant prices differ. The product page shows option pickers and the price and stock of the chosen variant.

## Consequences
- plan-002 adds the option / variant models and the portal editor.
- plan-004 lots and stock are per variant.
- **plan-005 needs a small revision (v2.1):** `product` → `variant` in cart, order lines, `ProductStock` and reservations. The rules (O1–O17) do not change.
- plan-006 is not affected (it works on order totals).
- plan-010 / 011 / 012 are written with variants from the start.
