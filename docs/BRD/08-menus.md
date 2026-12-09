# 08 — Menus and navigation

_Status: draft v0.1 · 2026-12-09 · links: [01 storefront](01-storefront.md) · [04 portal](04-portal.md) · [07 accounts](07-customer-accounts.md)_

Labels are shown as **IT / EN**.

## 1. Website — top bar
A thin line above the header with text editable in the portal. Today it reads: "Spedizione gratuita sopra i 60 € · Confezione regalo sempre inclusa". It shows the free-shipping threshold from the settings.

## 2. Website — header (desktop)
| Left | Centre (main menu) | Right |
|---|---|---|
| Logo + "NR Gift Shop / Firenze" → Home | **Home** · **Negozio / Shop** ▾ · **Offerte / Offers** · **Chi siamo / About** · **Contatti / Contact** | Search · **IT \| EN** · ♥ Preferiti · 👤 Account · 🛍 Cart (count) |

- **Negozio ▾** opens a small dropdown with the categories (same list and order as the shop page) + "Tutti i prodotti / All products".
- **Offerte** is shown **only while at least one offer is active**, with a small red dot. It opens the shop with the offer filter on (`/shop/?offer=all`). It is a link into the shop, not a separate page.
- The demo's "Box Regalo" menu item is removed, because Box Regalo is a category inside Negozio.
- 👤 Account:
  - Logged out → "Continua con Google / Continue with Google"
  - Logged in → dropdown: **I miei ordini / My orders** · **Profilo / Profile** · **Indirizzi / Addresses** · **Preferiti / Wishlist** · **Le mie recensioni / My reviews** · **Impostazioni / Settings** · **Esci / Log out**. A ✔ badge shows next to the name when Verified.

## 3. Website — mobile menu (☰)
1. Search box
2. Home · Negozio (tap to expand the categories) · Offerte (if active) · Chi siamo · Contatti
3. Preferiti
4. Account block: login button, or the account links from §2
5. Language IT | EN
6. Phone and WhatsApp buttons

The header icons stay visible on mobile: ☰ · logo · ♥ · 👤 · 🛍.

## 4. Website — footer
| Column | Links |
|---|---|
| Negozio / Shop | Categories (one link each) · Offerte (if active) · Novità · I più amati |
| Occasioni / Occasions | Compleanno · Anniversario · Laurea · Matrimonio · Natale · Festa della Mamma · Grazie |
| Aiuto / Help | **Traccia ordine / Track order** · Spedizioni · Resi e rimborsi · FAQ · Regali aziendali · Contatti |
| Info | Chi siamo · Privacy · Cookie · Termini di vendita · Language IT \| EN |
| Contact strip | Address, phone, hours, P.IVA, social icons, payment logos (PayPal, cards) |

The demo's "Integrazione PayPal" link is removed. It was for developers only.

## 5. Customer account area (left menu on desktop, tabs on mobile)
I miei ordini · Profilo · Indirizzi · Preferiti · Le mie recensioni · Impostazioni · Esci

## 6. Portal — staff back office
### Mobile: bottom bar
`🏠 Home` · `📦 Orders` · `➕` · `📊 Stock` · `☰ More`

- **➕ quick add:** New purchase · Record payment · New offer · New coupon · New product · Counter sale (if enabled)
- **☰ More:** everything in the desktop sidebar below

### Desktop: left sidebar (grouped)
| Group | Items | Who |
|---|---|---|
| — | **Home (today)** | all |
| Sales | **Orders** (badge: new count) · **Today's deliveries** · **Returns** · Customers · **Reviews** (badge: new / low rating) · Counter sale | all (refunds: owner; hiding reviews: owner, or staff if allowed) |
| Catalogue | **Products** · Categories · Home & banners · **Pages** (policies, FAQ, about) | owner (staff: products without prices) |
| Marketing | **Offers** · **Coupons** | owner |
| Stock | **Stock** · **Purchases** · Suppliers · Adjustments · Damaged stock | all (adjustments, write-off: owner) |
| Reports | Sales · Dues · Cash collection · Stock · Purchases · Profit 🔒 · Rate change 🔒 | see [05](05-reports.md) |
| Settings 🔒 | Payments (options, deposit, auto-confirm) · Shipping (fees, Sendcloud) · Shop info · Users · **Telegram alerts** · **AI chat bot** · Activity log | owner |

Top bar in the portal: search (order no., customer, product) · language · user menu (profile, change password, log out) · "View site" link.
