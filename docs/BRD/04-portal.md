# 04 — Staff portal

_Status: draft v0.1 · links: [overview](00-overview.md)_

## 1. Principles
1. **Phone first.** Built for one-hand use at 360 px. Desktop gets a wider layout of the same screens.
2. **Fewest taps.** The common job is 1–2 taps from the dashboard. Defaults are filled in (today, cash, last supplier).
3. **Same brand.** Uses the storefront's colours and fonts, in a plain, calm layout.
4. **No dangerous mistakes.** Money is never deleted, only reversed. Status changes can be undone by the owner.
5. Portal language: IT / EN, chosen per user.

## 2. Navigation (bottom bar on mobile)
`Home` · `Orders` · `Stock` · `+` (quick add) · `Reports`

The **+** button opens: New purchase · Counter sale · Record payment · New product · New offer.

## 3. Screens
| Screen | Content | Main actions |
|---|---|---|
| **Home (today)** | Cards: new orders to confirm, to ship today, **cash to collect today**, low stock, today's sales (owner: + profit) | Tap a card → filtered list |
| **Orders list** | Tabs: New · Confirmed · Shipped · All. Each row shows the number, customer, total, a **payment badge** (Paid / Due € X) and the time. | Swipe or tap: Confirm, Ship, Deliver |
| **Order detail** | Items (with variant), gift note, wrap, address (tap to open the map), phone (tap to call / WhatsApp), payments ledger, timeline | Confirm · Ship · **Collect & deliver** · Record payment · Cancel / refund (owner) · Print packing slip · **Create Sendcloud label** (or type the tracking number by hand) · PDF receipt |
| **Stock** | Search, filter (low, sold out, category). Each row: available / reserved / on hand (owner: value at cost) | Tap → product stock card: lots, movements, rate analysis |
| **Purchase entry** | See [03 §2](03-inventory-purchasing.md) | Save |
| **Products** | List and edit: IT/EN texts, images (upload from the phone camera), active. **Options and variants** (up to 2 options; per variant: SKU, price, weight, image, reorder level, active) | Duplicate product · Add variant |
| **Offers** | Active, scheduled, ended | New offer: pick products/categories, % or €, dates, priority, upload the home strip banner + shop banner (desktop and mobile), live preview |
| **Site content** | Hero, promo banners, shipping fees, free-shipping threshold, payment options on/off, deposit settings (%, minimum, small-order rule) | — |
| **Reports** | See [05-reports.md](05-reports.md) | Date-range picker, Excel / PDF export (owner 2026-12-25, no CSV) |
| **Customers** | List with level badge (Guest / Registered / Verified), orders, total spent, open balance | Open orders · Mark / remove Verified (owner, with reason) |
| **Returns** | Requested · Approved · To check · Closed | Approve / reject · Receive: **back to stock (default)** or **damaged** · Refund. See [09](09-returns.md) |
| **Pages** | Privacy, Cookie, Terms, Returns, Shipping, FAQ, About… | Edit IT/EN · Preview · Publish · History. See [10](10-content-pages.md) |
| **Coupons** | Code, type, value, dates, uses / limit, discount given | New · Pause · Duplicate · End now · Send a sorry coupon from an order. See [12](12-coupons.md) |
| **Reviews** | Tabs: New · Low rating · Hidden · All | Hide (with reason) · Unhide · Reply. See [11](11-reviews.md) |
| **Users** | Owner adds staff. Role: Owner / Staff. Each user can link their **Telegram** to get alerts | — |
| **Today's deliveries** | Florence express / COD orders for own staff, in route order, with map and phone | Collect & deliver · Show QR |
| **AI chat bot** | On / off, welcome text IT/EN, monthly spend cap, house answers, chats (30 days, filter "could not answer") | See [13](13-ai-chat.md) |

## 4. Permissions
| Action | Owner | Staff |
|---|---|---|
| Orders: confirm, ship, deliver, record payment | ✔ | ✔ |
| Cancel order with **no money paid** (D2) | ✔ | ✔ |
| Cancel order with money paid, refund, reverse payment | ✔ | — |
| See own purchase entry rates for 24 h (D3) | ✔ | ✔ |
| Purchases, stock in | ✔ | ✔ |
| Stock adjustments | ✔ | — |
| See cost, profit, margins, stock value | ✔ | — |
| Products, offers, prices, site content | ✔ | products and stock only (no prices) |
| Reports | all | sales and orders, no money totals by cost |
| Users and settings | ✔ | — |

## 5. Every change is logged
The log records who did what and when, on orders, payments, stock and prices. The owner can see it on each order and product.

## 6. Edit what you see: two views + live preview
Staff must see **how an entry will look on the website while they type it**.

### 6.1 Two views for every list
| View | For | Looks like |
|---|---|---|
| **Table** | Fast checking and bulk work: sort, filter, select many → change price / activate / add to an offer / export Excel (owner 2026-12-25) | Data table: image, name, category, price, offer price, stock, status |
| **Site view** | Seeing the catalogue as customers do | The same product cards and grid as the shop page, with a small ✎ edit button on each card |

The toggle `Table | Site view` is remembered per user. On mobile the table turns into compact rows.

### 6.2 Edit form + live preview (side by side on desktop, a "Preview" tab on mobile)
| What is edited | Preview shows |
|---|---|
| **Product** | The shop **product card** and the **product page** exactly as on the site: price, offer badge, old price, stock state, gallery, texts. IT/EN switch. |
| **Pricing** | The card with the new price. If an offer is active: old price struck through, offer price and % badge. |
| **Home hero & promo banners** | The banner in the site layout. Upload the image, then set **headline, sub-text, button text, button link**, text position (left / centre / right), text colour (light / dark), and the image focus point (what stays visible when cropped). **Desktop / Mobile** preview switch. |
| **Offer banners** | The thin home strip and the shop offer banner, with the real offer title, % and end date |
| **Category** | The category circle from the home page and the shop chip |
| **Content pages** ([10](10-content-pages.md)) | The page in the site layout |

- The preview uses the **same template parts as the live site**, so it can never look different from the real page.
- Image upload checks size and ratio and warns when text would be hard to read, e.g. a light headline on a light image.
- **Save draft · Preview · Publish.** Banners and pages can be scheduled to go live at a date and time.
