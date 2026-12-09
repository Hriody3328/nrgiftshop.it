# 09 — Returns and refunds

_Status: draft v0.1 · 2026-12-09 · links: [02 orders & payments](02-orders-payments.md) · [03 stock](03-inventory-purchasing.md) · [10 content pages](10-content-pages.md)_

## 1. Return policy settings (owner, in the portal)
| Setting | Starting value |
|---|---|
| Return window | 30 days after delivery (the demo says "Reso in 30 giorni") |
| Non-returnable categories | Fiori, Pasticceria, Gastronomia (perishable), and personalised items |
| Who pays return shipping | Customer, unless the item was damaged or wrong |
| Refund method | Same method as the payment (PayPal → PayPal refund, cash → cash) |

The written policy text the customer reads is a content page the owner edits ([10](10-content-pages.md)). These settings are the rules the system enforces.

## 2. How a return starts
- **Customer:** My orders → order → **Request return** (only for delivered orders inside the window, and only for returnable items). They pick items, qty and a reason (changed mind, damaged, wrong item, other) and can add a photo.
- **Staff:** Portal → order → **New return**, e.g. a customer who came into the shop.

## 3. Return flow
```
Requested ──► Approved ──► Received & checked ──► Refunded ──► Closed
     └─► Rejected (with reason, customer is emailed)
```

## 4. Receiving: stock or damaged?
When the item arrives, staff choose per item. **Back to stock is pre-selected.**

| Choice | Stock effect | Money / profit effect |
|---|---|---|
| **Back to stock** (default) | Qty goes back to available stock, into the **same FIFO lot** at the same cost | The sale and its cost are reversed. Profit for that item = 0. |
| **Damaged** | Goes to **Damaged stock**, not for sale. It shows as a separate count. | Sale reversed. The item's cost shows as **"at risk"** and is booked as a **loss only at write-off** (D5) |
| Damaged → back to supplier (optional) | Leaves damaged stock | Supplier credit noted on the supplier |

Later, damaged items can be **written off** for good, or **repaired → back to stock**. Owner only, with a note.

## 5. Refund
- Amount = item price paid (after the offer and its share of any coupon, [12 §4](12-coupons.md)) × qty. Shipping is refunded only if the whole order is returned for a shop fault. The owner can adjust it with a reason.
- Recorded in the order's **payment ledger** as a refund row **plus an order credit of the same amount**, so the order stays at balance 0 and no "Pay balance" button appears ([decision 0004](../decisions/0004-payments-ledger.md)). PayPal refunds go through the PayPal API.
- Order status after a return: **Partially returned** or **Returned**.
- A normal return does **not** remove the Verified status.

## 6. Reports affected
- Sales and profit reports show **net** figures (sales − returns).
- Returns, back-to-stock and damaged stock are recorded **per variant** (D0007).
- New: **R17 Returns & damage report**: returns by product and reason, return rate, damaged qty and loss at cost, write-offs.
