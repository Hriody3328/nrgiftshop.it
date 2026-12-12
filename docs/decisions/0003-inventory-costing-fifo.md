# 0003 — Stock costing: FIFO purchase lots

_Status: **accepted** · 2026-12-09_

## Context
The owner wants profit to reflect the real purchase rate. When the rate changes, they want to compare profit at the old rate with profit at the new rate.

Options:
1. **Last purchase price:** simple, but profit is wrong while old stock is still being sold.
2. **Weighted average cost:** simple and stable, but it blends old and new rates, so "old vs new" cannot be shown.
3. **FIFO lots:** each purchase is a lot. Sales consume the oldest lot first and keep a link to the lots used.

## Decision
FIFO lots (option 3).
- `StockLot(product, supplier, purchased_at, qty_in, qty_left, unit_cost)`.
- On delivery, the order line's qty is taken from lots oldest-first. An `OrderLineLot(line, lot, qty, unit_cost)` row records each part.
- Reservations reduce *available* only. Lots are consumed at delivery.
- Customer returns go back to the lot they came from.

## Consequences
- Exact cost per sale, and the old vs new rate analysis comes straight from the data.
- Slightly more logic. It lives in one service function, wrapped in a transaction with row locks, and is well tested.
- Adjustments (damage, count fix) also consume or create lots, so stock value stays right.

## Update 2026-12-12
Lots are **per variant**: `StockLot(variant, ...)`, with `received_on` (the purchase date) instead of `purchased_at`; FIFO order is `(received_on, id)`. See [plan-004](../plan-004/plan.md) and [data-model §4](../architecture/data-model.md). The decision itself (FIFO lots) is unchanged.
