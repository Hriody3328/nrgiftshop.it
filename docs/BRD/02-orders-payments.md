# 02 — Orders and payments

_Updated 2026-12-16 (plan-006 build): §4 formula with reinstatement; §7 owner alerts._
_Status: draft v0.1 · links: [overview](00-overview.md) · [decision 0004](../decisions/0004-payments-ledger.md) · PayPal technical plan: `web-demo-templates/paypal.html`_

## 1. Payment options at checkout
The customer picks one. The owner can switch each option on or off in the portal. Who sees which option depends on the account level ([07 §2](07-customer-accounts.md)): Guest → A · Registered → A, B · **Verified** (≥1 order delivered and paid) → A, B, C.

| Option | What the customer does | Result |
|---|---|---|
| **A. Pay in full (PayPal)** | Pays the whole total with PayPal (account, card, or "Paga in 3 rate") | Order **auto-confirmed**. Balance 0. |
| **B. Deposit + cash on delivery** | Pays a deposit with PayPal (set by the owner, see §1.1). Pays the rest at delivery. | Order is **not** auto-confirmed. After the verified deposit it is *Partly paid* and **waits for staff confirmation**. Balance = rest. |
| **C. Order now, pay later** | Places the order without paying | Order **waits for staff confirmation** (call or WhatsApp check). Balance = full total. |

### 1.1 Deposit settings (owner, in the portal)
| Setting | Starting value | Rule |
|---|---|---|
| Deposit % | 30 % | 0–100 % |
| Minimum deposit | € 10 | The deposit is never less than this |
| Deposit = full total when total ≤ | € 0 (off) | Optional: small orders pay in full |
| Category override (phase 2) | — | e.g. Fiori / Pasticceria 100 %, because they are perishable |

- Formula: `deposit = min(total, max(total × %, minimum))`, rounded to the cent.
- The checkout shows it plainly: "Paghi ora € 18,00 · alla consegna € 42,00".
- The deposit amount is **saved on the order** when it is placed. Changing the setting later does not change existing orders.
- Changes are owner-only and appear in the activity log.

Staff can always record more payments later, so any mix works: e.g. pay later → customer pays half by bank transfer → rest in cash at delivery.

## 2. The one hard rule
> **An order can only be marked _Delivered_ when its balance due is € 0.**

The "Deliver" action in the portal shows the balance. If something is due, the button says **"Collect € X and deliver"**. One tap records the payment (cash by default, or card terminal / bank transfer) and closes the order. **PayPal at the door:** the portal shows a QR code for the customer's own "Pay balance" page. The customer pays on their phone, and Deliver turns on only after PayPal's verified capture. Staff can never type in a PayPal payment.

## 3. Order statuses
```
           ┌──────────── cancel ─────────────┐
New ──► Confirmed ──► Ready / Shipped ──► Delivered
 │          │                                   (balance must be 0)
 └─ expired (unpaid PayPal checkout after 30 min)
```
| Status | Meaning | Who moves it |
|---|---|---|
| New | Placed, waiting for confirmation (option C; or option B, which stays New even after the deposit until staff confirm it) | System |
| Confirmed | Shop accepted the order. Stock stays reserved. | System (A only: verified full PayPal payment) or staff |
| Ready / Shipped | Packed and handed to the courier or rider, or ready for pickup | Staff |
| Delivered | Customer has it. Balance is 0. Stock is consumed and profit is booked. | Staff |
| Rejected | Staff declined an unconfirmed pay-later (C) order. Everything is released. | Staff |
| Cancelling | Cancel started while money is being refunded. Shipping and delivery are blocked. | Staff / owner |
| Cancelled | Reserved stock is released. A refund is recorded if anything was paid. | Staff / owner |
| Expired | Unpaid A/B order after 30 min, or a C order not confirmed within 48 h. Everything is released. | System |
| Delivery refused | Customer did not accept or pay. Stock goes back, deposit handled by owner (keep or refund), and the customer loses Verified. | Staff |
| Partially returned / Returned | After delivery, through a return ([09](09-returns.md)) | Staff |

**Payment status** is shown next to it and calculated, never typed in: `Unpaid` · `Partly paid` · `Paid` · `Refunded`.

## 4. Payments are a ledger
- An order has **many payments**. Each one stores: amount, method (PayPal, cash, card terminal, bank transfer), date, who recorded it, and the PayPal capture id if any.
- `balance due = (order total − credits) − (payments + reinstatements − refunds − reversals)`. A reinstatement is money PayPal gives back to us after a lost dispute. A refund for a return or cancellation always comes with a credit of the same amount, so it never re-opens a balance ([D0004](../decisions/0004-payments-ledger.md)).
- Payments are **never edited or deleted**. A mistake is fixed with a reversal entry (owner only). This keeps the money trail honest.

## 5. PayPal
- **No payment bypass:** an order can only become paid or confirmed from a PayPal capture that our server has verified with PayPal (exact amount, EUR, our merchant account, that order). Full rules: [plan-006](../plan-006/plan.md) and [decision 0006](../decisions/0006-paypal-verification-gate.md).
- Follows the plan in `web-demo-templates/paypal.html`: server-side order create and capture, webhook as a safety net, prices from the DB only, secret key only on the server.
- Used for: the full payment (A), the deposit (B), and **"Pay balance"** from the order tracking page or the customer's order history, for any open balance.
- Refunds (full or partial) start from the portal by the owner and go through the PayPal API.
- Sandbox first. Live keys come from the owner's PayPal Business account.

## 6. Stock and orders
- Placing an order **reserves** stock. Customers see available = on hand − reserved.
- Cancel or expiry **releases** the reservation.
- Delivered **consumes** stock from the purchase lots (FIFO) and fixes the cost and profit of that order. See [03](03-inventory-purchasing.md).

## 7. Notifications
Customer: **email** in the customer's language (IT/EN). Shop: **Telegram bot** to owner / staff (Q31), with email as fallback if Telegram fails.

| Event | Customer (email) | Shop (Telegram) |
|---|---|---|
| Order placed | ✔ with tracking link | ✔ new-order alert |
| Confirmed | ✔ | — |
| Payment received | ✔ with **PDF receipt** (non-fiscal, Q30) | — |
| Shipped / ready | ✔ with courier tracking link (Sendcloud) or pickup PIN | — |
| Delivered | ✔ thank you | — |
| Cancelled / refunded | ✔ | ✔ |
| Needs review (late / odd PayPal money), reversal or dispute, refund failed, webhook failure | — | ✔ owner (Telegram; email if Telegram fails) |
| Low stock (daily digest) | ✔ | ✔ |

## 8. Counter sale (if Q5 = yes)
A quick in-store sale from the portal: pick products, enter the payment, done. It goes straight to Delivered and Paid, uses the same stock and appears in reports as channel "Store".

> Exact transitions, guards and who may do what: [plan-005 transition table](../plan-005/plan.md).
