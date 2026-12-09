# 01 — Storefront (public website)

_Status: draft v0.1 · links: [overview](00-overview.md)_

## 1. Design
- **Pixel match to `web-demo-templates/`.** Same layout, colours (`--red #861016`, `--gold #b8913a`), fonts (Playfair Display + Inter), spacing and components. The demo CSS is reused as-is wherever possible.
- What changes: data comes from the server, text is translatable, and the demo-only parts (localStorage orders, simulated PayPal) are replaced by real ones.
- Mobile first. Every page must work at 360 px width.

## 2. Language (IT / EN)
| Rule | Detail |
|---|---|
| Auto-detect | First visit: read the browser language (`Accept-Language`). Italian → IT, anything else → EN. |
| Manual switch | IT / EN switch in the header and the mobile menu. The choice is remembered (cookie) and wins over the browser. |
| URLs | `/it/...` and `/en/...` so Google indexes both languages. `/` redirects to the detected language. |
| What is translated | All interface text, emails, legal pages, and content: product name, description, contents list, category, occasion, recipient, offer title, banners. |
| Fallback | If an English text is missing, show the Italian one. Never show an empty field. |
| Prices | EUR in both languages, formatted per language (`€ 49,00` in IT and `€49.00` in EN). |

## 3. Pages
| Page | From demo | Dynamic parts |
|---|---|---|
| Home | `index.html` | Hero and promo banners (editable in the portal), categories with counts, Novità tabs, I più amati, occasions, **+ thin offer strip banner** when an offer is active (see §5) |
| Shop | `negozio.html` | Sidebar filters with live counts, sort, 5/6 per row, URL filters, search, **+ offers inside the shop** (see §5) |
| Product | `prodotto.html` | **Ratings & reviews** ([11](11-reviews.md)), gallery, **option pickers (variants, e.g. size / colour): price, stock and image follow the chosen variant**, price / offer price, **stock state** (available, only N left, sold out), gift note (200 chars), gift wrap, related products |
| About, Contact | `chi-siamo.html`, `contatti.html` | Contact form saved to the DB and emailed to the shop |
| Order tracking (new) | — | Opened from the link in the email (works for guests): status, payments, balance due, "pay balance with PayPal" button |
| Account (new) | — | Login with Google, profile, addresses, settings, order history, wishlist. See [07](07-customer-accounts.md). |
| Legal & info pages (new) | — | Privacy, cookies, terms, returns, shipping, FAQ (IT + EN). **The owner writes and publishes them in the portal** ([10](10-content-pages.md)). |

## 4. Catalogue rules
- A product has: names and texts in IT and EN, category, occasions, recipients, tags (new, bestseller), up to 6 images, active on/off.
- **Variants** ([D0007](../decisions/0007-product-variants.md)): up to 2 options (e.g. size, colour). Each variant has its own SKU, selling price, optional "was" price, weight, stock and optional image. A product without options has one hidden default variant. Cards show **"da / from € X"** when variant prices differ.
- Sold out is per variant: a sold-out variant is greyed out in the picker; the product is "Esaurito" only when all variants are.
- **Sold-out products** stay visible with "Esaurito / Sold out" and cannot be added to the cart.
- "Novità" = marked new, or added in the last 30 days. "I più amati" = sales in the last 90 days, with manual pins.

> **No separate Box Regalo page.** The demo's `box-regalo.html` layout is dropped. **Categories stay exactly as on the demo shop page** (`negozio.html`): the same list, chips and sidebar with counts. Box Regalo is one of them (`/shop/?cat=box-regalo`). The owner can add, rename or reorder categories in the portal.

## 5. Offers (inside the shop, not a separate page)
**Where offers appear**
| Place | Behaviour |
|---|---|
| Shop sidebar / chips | An **"Offerte / Offers"** filter appears at the top of the filters only while at least one offer is active. Clicking it shows only the items on offer. With more than one active offer, each one is listed by name and can be picked. URL: `/shop/?offer=<slug>`. |
| Shop, offer view | When the offer filter is on, a **banner** for that offer shows above the product grid: image, title, % off and the end date. |
| Home page | When an offer is active, a **thin full-width strip banner** shows (one line: title + % off + "Scopri / Shop now" → the shop's offer view). It is hidden when no offer is running. With several offers it shows the one with the highest priority, or rotates them. |
| Product card / page | "-20 %" badge, old price struck through, new price. |

**Offer rules**
- An offer (e.g. "Winter Offer") has: title (IT/EN), **start date + time** and **end date + time**, two banners (home strip and shop banner, each with a mobile version), a priority, and a list of **offer lines**.
- **Each offer line = one product + its own discount + its own offer quantity:**

  | Product | Normal price | Discount | Offer price | Offer qty | Sold | Left |
  |---|---|---|---|---|---|---|
  | Candela Ambra e Fico | € 32 | −25 % | € 24 | 20 | 7 | 13 |
  | Box Natale Fiorentino | € 89 | −€ 15 | € 74 | 10 | 10 | 0 → normal price |
  | Sciarpa in cashmere | € 120 | fixed € 95 | € 95 | 5 | 1 | 4 |

  The discount can be **%**, **€ off**, or a **fixed offer price**.
- **Variants (Q25):** adding a product adds **all its active variants with the same discount**. The owner can untick a variant. **Offer qty is set per variant** and checked against that variant's stock. "Sold / Left" are tracked per variant.
- **Offer qty can never be more than the available stock** (of that variant) when the line is saved. The portal shows the stock next to the field and refuses a higher number.
- The customer can buy at most **min(offer qty left, available stock)** at the offer price. The cart and checkout check this again on the server, with stock reservation, so two customers can never buy the same last unit.
- **When a line's offer qty is sold out**, that product goes back to its normal price for the rest of the offer (default). Owner option: "Hide the product when the offer qty is sold out".
- A product can be in **only one active offer at a time**. The portal blocks overlapping offers for the same product and dates.
- The offer price shows everywhere: cards, product page, cart, checkout. The server re-checks it when the order is placed.
- Coupon codes are a separate feature that works together with offers → [12-coupons.md](12-coupons.md).
- When the offer ends, prices return automatically with no staff action.
- Optional limit per offer: **max qty per order** (e.g. 2). The cart caps the quantity and shows a short message.

### 5.1 One shop, one catalogue
There is **no separate "offer store"**. Every product lives once in the catalogue with one stock. An offer is a **price rule with an offer quantity**, placed on chosen products for a period. The offer qty is a slice of the normal stock, not extra stock. That means:
- The same product is "normal" today and "on offer" tomorrow. It is the same product and the same stock. Nothing is copied.
- Stock, purchases and FIFO cost do not change because of an offer. Only the selling price does.
- Reports can show the same product sold at the normal price and at the offer price.

### 5.2 Managing offers (portal → Offers)
1. **New offer** → title IT/EN
2. **When:** start date + time → end date + time (Europe/Rome time)
3. **Products:** search and add products one by one. Shortcut: "Add a whole category", which fills in a line per product, then each line can be edited. For each line set: **discount** (%, € off or fixed price) and **offer qty**. The stock is shown next to it. Optional: max qty per order.
4. **Banners:** home strip + shop banner (desktop and mobile), edited with a live preview ([04 §6](04-portal.md))
5. Priority
6. Save → status is shown automatically: _Scheduled_ (before start) · _Active_ · _Ended_. Actions: **End now**, **Duplicate** (e.g. reuse for next Christmas).

On the product edit screen, staff see "On offer: Natale −20 % until 24/12".

### 5.3 Buying offer and normal products together
One cart, one checkout, one order, one payment.

| Step | Rule |
|---|---|
| Cart line | One line per **variant**. Each line gets its own price: the offer price if the variant is in an active offer, otherwise the normal price. The line shows the struck-through old price and the badge. |
| Qty above the offer qty left | The cart splits it into two lines, e.g. 2 × € 24 (offer) + 1 × € 32 (normal), and shows a short note. The total qty is still capped at the available stock. |
| Cart summary | Subtotal, **"Risparmi / You save € X"**, shipping, total |
| Free shipping | Calculated on the subtotal **after** offer discounts |
| Deposit (option B) | Taken on the whole order total, the same for offer and normal items |
| Offer ends while the item is in the cart | Before payment the server re-prices the cart and shows "L'offerta è terminata, prezzo aggiornato" so the customer sees the new total. The PayPal amount is always calculated by the server. |
| Order line saved | normal price, price paid, offer id. The price is frozen on the order, so later price or offer changes never touch past orders. |
| Coupon | One per order. By default it skips items already on offer. Order of calculation: offer → coupon → shipping → deposit. See [12](12-coupons.md). |

## 6. Cart and checkout (customer side)
- Cart drawer like the demo. Cart lives in the session (server), not only localStorage.
- **Nobody can order more than the available stock.** The "+" button stops at the stock, and the server checks again when the order is placed.
- Checkout fields as in the demo: name, email, Italian mobile, address, CAP, city, shipping method, gift note, gift wrap.
- Payment choice → see [02-orders-payments.md](02-orders-payments.md).
- Free shipping threshold (€ 60 today) and shipping fees are editable in the portal.
- **Shipping methods:** Standard (Italy, courier via Sendcloud) **flat fee € 5.90** · Express same day (Florence, own staff) € 9.90 · Pickup in store € 0. Weight never changes the price the customer pays (Q26).
- **Payment methods:** PayPal (cards included) and, for options B / C, cash or card at delivery. **No COD fee.** The demo's Satispay and "Contrassegno +€3" rows are removed (Q22).
- Website AI chat bot window on every storefront page ([13](13-ai-chat.md)).
