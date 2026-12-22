# Use supplier credit to settle due purchases (owner decision)

**What:** plan-021's owner note says "the owner can settle the due with Pay supplier using the credit". plan-020 as built cannot do that: `pay_supplier` places only the money of the new payment it records; credit already held (overpay, overpaid conversion, and soon purchase returns) is used only by `place_credit` when the next NEW purchase of that supplier is saved.

**Effect today:** a supplier can show "Due €40" and "Credit €10" at the same time until the next purchase arrives (by design in plan-020/021: "return credit waits for the next purchase").

**Proposal:** a small `apply_credit(supplier_id, *, actor, allocations)` service (owner only): Supplier lock -> the ticked purchases (id asc) -> place existing credit oldest header first, capped at the net credit (after refunds) and at each purchase's due; allocations copy the header's date / type / reference like `place_credit`. Portal: a "Use credit €x" button on Pay supplier (or the supplier page) that ticks the oldest due purchases.

**Why it matters:** the supplier page and the ledger would match what the owner expects; old credit does not sit unused when the supplier has no new purchase for a while.

**Effort:** about 2-3 hours with tests (service + one portal action + e2e), after plan-021.
