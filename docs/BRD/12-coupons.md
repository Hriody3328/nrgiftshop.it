# 12 — Coupon codes

_Status: draft v0.1 · 2026-12-09 · links: [01 offers & cart](01-storefront.md) · [02 payments](02-orders-payments.md) · [09 returns](09-returns.md)_

Offers ([01 §5](01-storefront.md)) lower prices for everyone automatically. **Coupons** only work for people who have the code. They are used for Instagram posts, flyers, newsletters, a sorry to an unhappy customer, birthdays, or corporate clients.

## 1. What a coupon has (portal form)
### Basics
| Field | Example | Notes |
|---|---|---|
| **Code** | `NATALE10` | Unique, not case-sensitive. A "Generate" button makes a random one. |
| Internal name | "Instagram Christmas campaign" | Only the staff see it |
| Customer text (IT/EN) | "10 % di sconto sul tuo ordine" | Shown in the cart when the code is applied |
| Status | Active / Paused | Expired is shown automatically after the end date |

### Discount
| Field | Options |
|---|---|
| **Type** | **% off** · **€ off** · **Free shipping** |
| Value | e.g. 10 % or € 5 |
| Max discount (for %) | e.g. "10 %, max € 20" |

### Validity
| Field | Example |
|---|---|
| **Start / end date + time** | 01/12 00:00 → 24/12 23:59 (Europe/Rome) |
| **Minimum order** | € 40 (subtotal after offer prices) |

### What it applies to
| Field | Default |
|---|---|
| Whole cart / only some categories / only some products (a product includes all its variants) | Whole cart |
| Excluded products or categories | none |
| **Also on items already on offer?** | **No.** Offer items are skipped, so a product never gets both. |

### Who can use it and how often
| Field | Default |
|---|---|
| **Total uses** (all customers together) | unlimited, or e.g. the first 100 |
| **Uses per customer** (by account, or by email for guests) | 1 |
| **Personal coupon**: only for chosen customers | off. Used for sorry, birthday or corporate coupons. |

## 2. Rules at checkout
1. **One coupon per order.**
2. The customer enters it in the cart or the checkout ("Hai un codice sconto? / Have a discount code?"), or opens a link such as `…/shop/?coupon=NATALE10`, which applies it automatically. Useful in Instagram and emails.
3. The server checks every rule again when the order is placed. The discount is never trusted from the browser.
4. Clear messages: "Codice scaduto / Code expired", "Ordine minimo € 40 — ti mancano € 8", "Non valido sui prodotti in offerta", "Già utilizzato".
5. Order of calculation: **offer prices → coupon → shipping** (free-shipping threshold uses the total after the coupon) **→ deposit** (option B is taken on the final total).
6. The cart shows the coupon as its own line: "NATALE10 −€ 6,00". "Risparmi / You save" includes both the offer and coupon savings.

## 3. What the order stores
- Coupon code, discount amount, and the discount **split across the order lines** (pro rata). Profit per product is then correct ([03](03-inventory-purchasing.md)).
- A use is **reserved** when the order is placed and **released** if the order is cancelled, expires, is rejected or the delivery is refused, so an order that never sold does not use up the customer's single use. A **return does not** give the use back (D4).

## 4. Returns
On a return, the refund is the **price actually paid** for that item after its share of the coupon ([09](09-returns.md)). If the return drops the order below the coupon's minimum, the shop does not take the discount back (simple rule, owner can change it).

## 5. Automatic coupons (should-have)
| Trigger | Coupon | Default |
|---|---|---|
| Customer birthday (if the date of birth is set) | Personal, e.g. 10 %, valid 30 days | off |
| First review written | Personal "thank you" coupon for the next order | off |
| Owner "Send a sorry coupon" button on an order or return | Personal, one use, the value the owner chooses | — |
| Newsletter sign-up | Personal welcome coupon, one use | off |

## 6. Bulk codes (phase 2)
Generate e.g. 200 unique one-use codes (`NR-7KQ2X…`) for a flyer or a partner company, then export them to Excel (owner 2026-12-25).

## 7. Portal and reports
- **Portal → Marketing → Coupons:** list with code, type, value, dates, **uses / limit**, discount given, status. Actions: New · Pause · Duplicate · End now. The form shows a live preview of the cart line the customer will see ([04 §6](04-portal.md)).
- Only the owner creates or edits coupons. Staff can see them and send a sorry coupon only if the owner allows it.
- **R20 Coupon performance:** per coupon: orders, revenue, discount given, 🔒 margin after the discount, new customers gained.
