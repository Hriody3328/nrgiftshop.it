# NR Gift Shop — Overview

_Status: draft v0.1 · 2026-12-09 · owner: project lead_

## 1. What we are building
A dynamic gift-shop website for **NR Gift Shop, Firenze**, plus a **staff portal** to run the shop day to day.

- **Website (storefront):** looks exactly like the approved demo in `web-demo-templates/`. All content (products, categories, offers, prices, stock) comes from the database instead of `data.js`.
- **Portal:** a mobile-first back office where staff handle orders, payments, stock, purchases and reports with as few taps as possible.

## 2. Goals
1. Customers can browse, buy and pay online (PayPal) in **Italian or English**. The site picks the language from the browser automatically.
2. Every order ends **fully paid** at delivery, whatever way the customer started paying.
3. The owner always knows **stock, purchase cost and real profit**, even when purchase rates change over time.
4. Daily work in the portal takes seconds on a phone, not minutes on a desktop.

## 3. Users and roles
| Role | Where | What they do |
|---|---|---|
| Customer (guest) | Website | Browse, use offers, order and pay in full with PayPal, track the order by link |
| Customer (logged in, Google) | Website | Profile, addresses, settings, order history, wishlist. Registered (profile complete) → can use deposit + COD. **Verified** (after the first order is delivered and paid) → can also pay later. → [07](07-customer-accounts.md) |
| Owner | Portal | Everything, including costs, profit and reports, settings, users |
| Staff | Portal | Orders, payments, deliveries, stock in, purchases. **Cannot see** cost and profit |
| Super-admin | Django admin | Technical setup only (not for daily work) |

## 4. Scope
### In scope (v1)
- Storefront pages from the demo: home (+ offer strip banner), shop with filters (+ offers filter and offer banner inside the shop), product, about, contact, legal pages. The separate Box Regalo page is dropped, and Box Regalo becomes a normal shop category.
- IT / EN with automatic browser detection + manual switch → [01-storefront.md](01-storefront.md)
- Cart, checkout, PayPal, deposit + COD, pay later, order tracking → [02-orders-payments.md](02-orders-payments.md)
- Purchases, stock lots, cost and profit → [03-inventory-purchasing.md](03-inventory-purchasing.md)
- Staff portal → [04-portal.md](04-portal.md)
- Reports → [05-reports.md](05-reports.md)
- Customer accounts: Google login, profile, addresses, settings / set password, Verified status, order history → [07-customer-accounts.md](07-customer-accounts.md)
- Menus → [08-menus.md](08-menus.md) · Returns (back to stock / damaged) → [09-returns.md](09-returns.md) · Owner-edited policy pages → [10-content-pages.md](10-content-pages.md)
- Coupon codes (% / € / free shipping, limits, personal coupons) → [12-coupons.md](12-coupons.md)
- Product ratings and comments, with hide / reply moderation → [11-reviews.md](11-reviews.md)
- Portal editing with a live preview in the site design → [04 §6](04-portal.md)
- Non-functional: mobile, speed, security, GDPR → [06-non-functional.md](06-non-functional.md)
- Website AI chat bot (read-only help, product search, own order status) → [13-ai-chat.md](13-ai-chat.md)

### Out of scope (v1, can come later)
- SMS / OTP phone verification, login with Apple or Facebook, loyalty points
- Satispay and card payment outside PayPal (PayPal already takes cards)
- Electronic invoicing to SDI (fattura elettronica), accounting export
- Multiple warehouses, multi-vendor marketplace, native mobile app
- WhatsApp / SMS notifications to customers (customers get email in v1; staff get Telegram, see Q31)
- Instagram bot (staff alerts go to Telegram instead)

## 5. Key business rules (summary)
1. **Prices are always calculated on the server.** The browser never decides the total.
2. **An order cannot be marked Delivered while it has a balance due.** The delivery screen collects the balance in one tap.
3. Only a verified PayPal payment for the **full amount** auto-confirms an order. Anything else (deposit, pay later, partial) is **never** auto-confirmed: staff confirm it by hand. (Decided 2026-12-12.)
4. Stock is **reserved** when an order is placed and **consumed** at delivery. Cost of goods comes from the purchase lots (FIFO) → [decision 0003](../decisions/0003-inventory-costing-fifo.md).
5. Staff never see purchase cost or profit. The owner does.

## 6. Questions and answers
_All defaults approved by the project lead on 2026-12-09. Only Q8 is still open._

| # | Question | Answer |
|---|---|---|
| Q1 | Deposit for "deposit + COD": a percentage or a fixed amount? Minimum? | **Answered:** the owner sets it in the portal (percentage + minimum €). Starts at 30 %, min € 10. See [02 §1.1](02-orders-payments.md) |
| Q2 | Auto-confirm the order when the deposit is paid, or always confirm by hand? | **Superseded 2026-12-12:** no auto-confirm on a deposit. Only a full verified PayPal payment auto-confirms; deposit orders wait for staff. The owner setting is removed |
| Q3 | Can "pay later" orders be placed by anyone, or only up to some amount? | **Approved:** Up to € 150, then the deposit is required |
| Q4 | Delivery area: all of Italy, or Florence only for COD? | **Approved:** COD only in the Florence area (by CAP) |
| Q5 | Does the shop also sell in-store and want those sales in the same stock and reports? | **Approved:** Yes, a quick "counter sale" in the portal |
| Q6 | Who translates product texts into English? | **Approved:** Owner enters both. If EN is empty, show IT |
| Q7 | Are suppliers tracked by name? | **Approved:** Yes, a simple supplier list |
| Q8 | Real company data (P.IVA, address, PayPal Business account, Google OAuth client) | **Open.** Placeholders and sandbox/test keys until go-live |
| Q9 | Keep guest checkout (PayPal full payment only), or require login for every order? | **Approved:** Keep guest checkout for option A only |
| Q10 | Verify the mobile number with an SMS code before Verified? (costs per SMS) | **Approved:** No in v1, phase 2 option |
| Q11 | Can a Registered customer (no delivered order yet) use deposit + COD? | **Approved:** yes (the deposit protects the shop). Pay later needs Verified. |
| Q12 | Who can write reviews? | **Approved:** only customers who bought and received the product. Owner setting can open it to all logged-in users. |
| Q14 | PayPal at delivery: QR to the customer's own pay page, or cash / card / bank only? | **Approved:** QR (customer pays on their phone, verified by PayPal) |
| Q15 | Refused delivery: keep or refund the deposit? | **Approved:** keep by default, owner can choose per order |
| Q16 | How long can a pay-later (C) order wait for confirmation? | **Approved:** 48 hours, then it expires |
| Q13 | Coupon "customer type" restriction (first order / verified only)? | **Dropped.** Coupons have limits by uses, per customer and personal coupons only. |

### 6.1 Interview decisions (2026-12-09, round 2)
| # | Question | Answer |
|---|---|---|
| Q17 | First git commit | **After all plans are written** (one commit then) |
| Q18 | Remote repo | **New private GitHub repo.** The owner creates it and gives the URL. Push only when asked |
| Q19 | Hosting | **EU VPS + Docker** (e.g. Hetzner / DigitalOcean Frankfurt), PostgreSQL and backups on the same setup |
| Q20 | Email sending | **Gmail / Google Workspace SMTP.** Mind the daily send limit. The mail backend stays swappable (e.g. Brevo) by settings only |
| Q21 | Shipping outside Florence | **Sendcloud API** for labels and tracking (BRT, GLS, Poste…). Manual tracking number entry is the fallback when the API is down |
| Q22 | Payment methods | **PayPal (cards included) + COD only. No COD fee.** Satispay is phase 2. The demo's Satispay / "+€3" rows are removed |
| Q23 | VAT regime | **Unknown, the accountant will confirm.** Owner setting "purchase rates include IVA: yes / no". Until set: **yes** (cost includes IVA, profit shown lower = safe side) |
| Q24 | Product variants | **Yes.** Up to **2 options** (e.g. size + colour). Each variant has its own SKU, price, stock, lots and optional image. A product without options has one default variant. See [D0007](../decisions/0007-product-variants.md) |
| Q25 | Offers and variants | Picking a product adds **all its variants with the same discount**. The owner can leave a variant out. **Offer qty is per variant** and ≤ that variant's stock |
| Q26 | Shipping fee to the customer | **Flat fee** (€ 5.90 standard, free from € 60, owner-editable). Weight is used only for the Sendcloud label |
| Q27 | Florence express and COD delivery | **Own staff**, no separate rider role. They use "Today's deliveries", Collect & deliver and the QR |
| Q28 | Domain | **nrgiftshop.it** (owned) |
| Q29 | Demo data | **Import the 52 demo products + categories** as seed data. The owner replaces or deletes them before go-live |
| Q30 | Customer receipt | **Non-fiscal PDF order receipt** (items, prices incl. IVA, payments) by email and in My orders. Fiscal invoice / SDI stays phase 2 |
| Q31 | Staff alerts | **Telegram bot** for staff and owner: new order, low stock (per-variant threshold, default 3, daily digest), PayPal / webhook problems, needs-review orders. Email stays as fallback |
| Q32 | Visitor analytics | ~~Cookie-free, self-hosted (Umami or Plausible on the VPS)~~ **Superseded 2026-12-27 by [D0014](../decisions/0014-own-visitor-analytics.md) / [plan-026](../plan-026/plan.md):** own server-side system in Django; Level 1 pseudonymous statistics for everyone (legitimate interest, no cookie); Level 2 a logged-in customer's product history only with that customer's opt-in; raw IP only in a 14-day security log; no cookie banner (technical cookies only) |
| Q33 | Website AI chat bot | **Yes, at launch.** Answers questions (FAQ, shipping, returns), finds products, and shows order status of the **logged-in customer's own orders only**. **Read-only:** it can never change orders, payments, prices or stock. AI provider API comes from the owner. See [13-ai-chat.md](13-ai-chat.md) |

### 6.2 Architecture review decisions (2026-12-09)
| # | Question | Answer |
|---|---|---|
| D1 | Can B / C use Standard courier shipping? | **No.** B and C only with **Express (own staff) or Pickup**. Standard courier shows option A only. |
| D2 | Who may cancel an order? | **Staff** may cancel orders with **no money paid** (e.g. on the customer's request). Orders with money paid: **owner only** (a refund is needed). |
| D3 | Can staff see the purchase rate after saving? | **Only their own entries, for 24 hours** (to fix typos). After that, cost and profit are owner-only. |
| D4 | Are coupon use and offer qty given back? | **Yes on Delivery refused** (nothing was sold). **No on a return** (prevents re-using a one-time coupon). |
| D5 | When is the damaged-stock loss booked? | **At write-off.** Until then the report shows it as "at risk". Repaired → back to stock, no loss. |
| D6 | Counter sale: offers, coupons, customer? | **Active offers apply automatically.** Coupon and customer (search by phone / email) are **optional**. A linked customer can become Verified. |
| D7 | Owner switches a New A/B order to C: do the Verified and € 150 rules apply? | **The owner may override them with a written reason** (logged). Owner only. The Express / Pickup rule (D1) still applies. |
| D8 | Owner 2FA mandatory? | **Optional** (as in 06). Recommended to turn on, since the owner alone can refund and reverse. |

## 7. Glossary
- **Due / balance:** order total minus all payments received.
- **Lot:** one purchase of one product at one rate (e.g. 10 pcs at € 12.50 on 3 Dec).
- **COGS:** cost of goods sold, taken from lots.
- **COD:** cash on delivery (contrassegno).
- **Offer:** a time-limited discount on products or categories.
