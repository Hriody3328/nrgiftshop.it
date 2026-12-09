# NR Gift Shop v4 — Firenze (clean, shop with sidebar filters)

Same as v3, plus: product grids show 5–6 per row, and the shop page has its filters in a left sidebar
(multi-select categories, occasions and recipients with live counts, price ranges plus min/max, offers / new / favourites,
removable active-filter tags). On tablet and mobile the sidebar opens from a "Filtri" button.
The v3 folder is kept unchanged for comparison.

A clean, white e-commerce layout built around the shop logo (`assets/img/logo.jpg`, bordeaux + gold).
The UI is in Italian and prices are in EUR. Static HTML/CSS/JS with no build step.

## Pages
- `index.html`: hero, category circles, Novità (6 per row, with tabs), 2 promo banners, I più amati (6 per row), occasions, shop intro, services
- `negozio.html`:
  - category chips with counts
  - occasion, recipient, price and sort filters
  - 5/6 per-row toggle, saved in `nr4-cols`
  - URL parameters `?cat= ?occ= ?per= ?price= ?sort= ?q= ?preferiti=1`
- `box-regalo.html`: the v3 shop layout (category chips and dropdown filters along the top, 5/6 per row). The "Box Regalo" menu item opens it with `?cat=Box Regalo`.
- `prodotto.html?id=N`: gallery with thumbnails, gift note, gift wrap, related products (6 per row)
- `chi-siamo.html`: the shop's story with the large logo, values, makers
- `contatti.html`: contact info, opening hours, a form with GDPR consent, FAQ

## Where the logo appears
- header: 52px, next to the "NR Gift Shop / Firenze" wordmark
- mobile menu
- favicon
- footer: 96px
- About page: large

## Shared files
- `assets/css/style.css`: tokens are in `:root`. `--red` (#861016) and `--gold` (#b8913a) come from the logo.
- `assets/js/data.js`: 52 demo products, categories, occasions, shipping and payment options, and `CAT_IMG`.
- `assets/js/app.js`: header and live search, cart drawer, 3-step checkout, wishlist, cookie bar.
  - The checkout validates Italian mobile numbers and 5-digit CAP postcodes.
  - Checkout field ids start with `co…` so they don't clash with ids used on the pages.

The CSS and JS links end in `?v=N` so browsers load fresh copies. Raise N each time you edit those files.

The address, phone, P.IVA and maker names are placeholders, and the photos are Unsplash demo images. Orders are stored only in localStorage.

## PayPal (mockup + integration plan)
- In checkout, choosing **PayPal** replaces "Conferma ordine" with a PayPal button and a "Paga in 3 rate" button.
  - Pressing either one validates the form first, then opens a **simulated** PayPal sandbox window.
  - The approve and cancel paths both work.
  - A dark "Dietro le quinte" panel logs every call in order:
    1. `createOrder`
    2. `POST /api/paypal/orders/`
    3. `/v2/checkout/orders`
    4. approve
    5. capture
    6. webhook
  - The confirmation shows the PayPal order id and the transaction id.
  - The simulation lives in `paypalFlow()` in `assets/js/app.js`. It makes no network calls and asks for no data.
- `paypal.html`: the real integration plan for the Django backend:
  - the flow and what the shop owner must provide
  - PayPal and own endpoints, env vars, webhook events
  - DRF code sketch, sandbox testing, go-live checklist
  - It is linked from the footer and from the checkout.
