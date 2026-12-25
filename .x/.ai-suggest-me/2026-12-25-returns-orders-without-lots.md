# Returns on orders without stock lots

**What.** Receiving a return on an order whose lines have no `OrderLineLot` rows fails in
`take_back` with ShortStockError, which `returns_receive._to_stock` turns into StaleOrder
("This changed meanwhile: open it again."). The message is wrong for this case: reopening never
helps.

**Where it happens.** The dev DB's older demo orders (seeded before the FIFO lots, every delivered
order except NR-2026-000039). The VPS got a copy of the dev data, so the same orders exist there.
Real orders placed through checkout or the counter always have lot rows.

**Options.**
1. Leave it: only legacy demo data is affected.
2. Give a clear refusal: check for lot rows before `take_back` and raise TransitionRefused
   ("This order has no stock record: receive is not possible."). Small (1 service + 1 test).
3. Show it earlier: hide Receive on the detail page for such an order.

**Effort.** Option 2: about 30 minutes with the test. Touches stock: needs the usual review.
