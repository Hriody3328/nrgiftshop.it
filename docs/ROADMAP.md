# Roadmap

_v1.1 · 2026-12-09 · BRD v0.1 approved + interview round 2 (Q17–Q33, [BRD/00-overview.md §6.1](BRD/00-overview.md)) · decisions 0001–0009 accepted (0008 SOLID, 0009 mobile first)_

Before any plan: [architecture/](architecture/) holds the table structure, data flow and process flows that all plans share.

Each plan becomes `docs/plan-<id>/plan.md` via `/plan-new <id> <title>` and is built with `/orchestrate plan-<id>`. Plans are ordered so that each one only needs the ones before it. A milestone ends with something the owner can open and try.

## Milestones at a glance
| Milestone | Plans | The owner can try… |
|---|---|---|
| **M1 Foundation** | 001 – 003 | The real website in IT/EN with products from the database, looking like the demo |
| **M2 Stock** | 004 | Entering purchases on a phone and seeing stock and lot costs |
| **M3 Selling** | 005 – 008 | Full shop: order, pay (PayPal sandbox / deposit / pay later), Google login, portal order flow up to Collect & deliver |
| **M4 Marketing** | 009 – 011 | Editing banners and pages with a live preview, running offers and coupons |
| **M5 After-sales** | 012 – 013 | Returns (stock or damaged) and product reviews |
| **M6 Launch** | 014, 016, 015 | Reports, the website AI chat bot, then go-live with real data and PayPal live |

## Plans
### M1 — Foundation
| Plan | Scope | BRD | Done when |
|---|---|---|---|
| **plan-001 Project setup** | git, Django + PostgreSQL, settings per env (.env), **custom User model** + roles (owner / staff / customer), Docker (EU VPS target), Gmail SMTP mail backend (swappable), **Telegram bot notifier** (staff alerts, email fallback), IT/EN with `/it/` `/en/` + browser detect, base layout from the demo CSS, portal shell (login, bottom bar / sidebar, empty pages), activity log, ruff + pytest + CI | 00, 06, 08 · D0001, D0002, D0005 | Site and portal start, language auto-switches, staff can log in, checks green |
| **plan-002 Catalogue** | Category, Occasion, Recipient, Product (IT/EN fields, images, tags, active), **options + variants (SKU, price, weight, image; D0007)**, seed from `data.js` (52 products, one default variant each), portal Products & Categories with **Table / Site view** | 01 §4, 04 §6.1 | All demo products are in the DB and editable in the portal |
| **plan-003 Storefront** ([plan](plan-003/plan.md) ✔ **built and pushed (3b5cefa)**) | Home, Shop (sidebar filters, counts, sort, 5/6 per row, URL filters, search), Product page, About, Contact (saved + emailed), header / mobile menu / footer, language switch, wishlist (local) | 01, 08 | Every demo page works with DB data in IT and EN, on mobile and desktop |

### M2 — Stock
| Plan | Scope | BRD | Done when |
|---|---|---|---|
| **plan-004 Stock & purchases** ([plan](plan-004/plan.md) ✔ **built**: Build A eee2bdd, Build B 0eb0bb7) | Suppliers, **purchase entry** (phone-first), FIFO lots **per variant**, IVA-in-cost setting (Q23), stock movements, adjustments, **damaged stock**, on hand / reserved / available, low-stock (Telegram daily digest) and rate-jump alerts, rate-change view per product | 03 · D0003 | Owner enters purchases at different rates and sees lots, stock value and old vs new margin |
| **plan-018 Purchase payments** ([plan](plan-018/plan.md) ✔ **built** 2026-12-20, not committed yet; reviewer + security-auditor, 1 fix round) | Purchase number `ACQ-YYYY-NNNNNN` (old purchases numbered), bill total (needed when rates exclude IVA), payment on entry (full / part / later, nothing preselected), later payments in instalments with type / date / reference, payment void, due / paid / overpaid with row colours and a Due card; amounts follow the cost rule (S2/D3) | 03 (owner 2026-12-20) | A purchase shows its number; a part payment leaves a coloured due that later payments clear |

### M3 — Selling
| Plan | Scope | BRD | Done when |
|---|---|---|---|
| **plan-005 Cart, checkout & orders** ([plan](plan-005/plan.md) ✔ **built**: Build A d8c2357, Build B 24ecf91 (checkout closed until plan-006 + plan-008)) | Server cart, flat shipping fee, no COD fee, non-fiscal PDF receipt, server pricing, stock check + **reservation**, checkout, order statuses (incl. Delivery refused), **payment ledger**, `deliver()` with the balance = 0 rule, FIFO consume on delivery, deposit / auto-confirm / pay-later / COD-area settings, emails IT/EN, order tracking page | 02, 01 §6 · D0004 | An order goes New → Delivered with mixed payments, and is blocked while a balance is due |
| **plan-006 PayPal** ([plan](plan-006/plan.md) ✔ **built** 2026-12-16 (v2.3; reviewer + security-auditor x2, 2 fix rounds; committed a823d25). Runbook [ops/paypal.md](ops/paypal.md); sandbox manual run pending keys) | Security-first: single verification gate, full payment, deposit, pay balance, capture + webhook + reconcile (idempotent), refunds, reversals, sandbox | 02 §5, `paypal.html` | Sandbox: full payment, deposit + cash and balance payment all work end to end |
| **plan-024 PayPal QR at the counter** ([plan](plan-024/plan.md) ✔ **built** 2026-12-26, committed 2026-12-27; sandbox phone test pending) | A fourth way to pay in the counter sale: the items are held, the customer scans a QR and pays on their phone, the sale completes only after a verified capture; cancel, new QR, switch to cash / card / bank | owner 2026-12-26 · D0006 | On a real phone in sandbox: one paid sale, one cancel, one expiry, one refund |
| **plan-007 Customer accounts** ([plan](plan-007/plan.md) ✔ **built** 2026-12-16 (committed 2c299b9); Google login to be tested by the owner with real keys (M1–M5, [manual-test](plan-007/manual-test.md)); runbook [ops/google-oauth.md](ops/google-oauth.md)) | Google login, profile + addresses (+ request-cancellation button), settings (set / change password, language, log out everywhere, GDPR export / delete), levels Guest / Registered / Verified, payment-option gating, order history, wishlist sync, guest-order linking | 07 · D0005 | A new customer logs in with Google, completes the profile, orders, gets Verified on delivery |
| **plan-008 Portal operations** ([plan](plan-008/plan.md) v1.1 approved 2026-12-17; **Build A built** 2026-12-17: Home, orders list + detail, owner actions, deliveries, counter sale, record payment, money-panel guards, manual tracking (`fulfilment` app); **Build B built** 2026-12-18 (part 1: customers + Verified tools, activity log; part 2: Sendcloud labels, webhook, "Carrier delivered" filter, runbook [docs/ops/sendcloud.md](ops/sendcloud.md)); the live Sendcloud test waits for the owner's keys (manual check M2); owner manual checks [.x/.test/plan-008-manual.md](../.x/.test/plan-008-manual.md)) | Home (today) dashboard, orders list + detail, Confirm → Ship → **Collect & deliver**, record payment, cancel / refund (owner), customers list with level, cancellation-request approval, **counter sale** (exact amount, non-PayPal, via plan-005 rules), **Sendcloud labels + tracking (manual tracking fallback)**, today's deliveries for own staff, Telegram alerts (new order, needs review), permissions owner vs staff | 04, 02 §8 | Staff run a full day on a phone, and the owner sees what staff cannot |

### M4 — Marketing
| Plan | Scope | BRD | Done when |
|---|---|---|---|
| **plan-009 Content & live preview** ([plan](plan-009/plan.md); **slice A Home & banners built** 2026-12-26 and committed; **slice B Pages built** 2026-12-27 ([pages plan](plan-009/pages.md): owner-edited system + custom pages, toolbar editor, versions with publish dates, Terms / Privacy codes stored on orders, contact messages and Google sign-up): `content.Banner` (hero + 2 promos, draft / publish, start + optional end, fallback to the built-in default), portal Home & banners with a live iframe preview (Desktop / Mobile, IT / EN, unsaved image), storefront hero / promo partials) | Content pages (privacy, cookie, terms, returns, shipping, FAQ, about…) with IT/EN, versions, publish dates, consent version on orders. Home hero / promo **banner editor** with text over the image, desktop / mobile preview from the real templates. | 10, 04 §6 | Owner writes a policy and edits a banner, and sees exactly how it will look before publishing |
| **plan-010 Offers** ([plan](plan-010/plan.md) ✔ **built** 2026-12-23, not committed yet: `marketing` offer models + services, portal Offers, shop offer view + banner, home strip + menu dot, cart / checkout split lines, frozen order prices; e2e green at 360 / 390 / 1280 px) | Offer with date-time range, **offer lines (product → all variants, same discount, offer qty per variant ≤ stock)**, offer filter + banner in the shop, home strip, menu "Offerte", cart split lines, frozen prices on orders, R18 | 01 §5 | Winter offer runs on its own, stops at its qty and end time, mixed cart prices are right |
| **plan-011 Coupons** ([plan](plan-011/plan.md) ✔ **built** 2026-12-18: `marketing` app, cart / checkout / `?coupon=` link, portal Coupons, sorry coupon, counter code; reviewer + security-auditor, 1 fix round) | Coupon rules (type, cap, dates, minimum, scope, skip offer items, total / per-customer uses, personal), apply in cart / link, use reservation, pro-rata split, sorry coupon, R20 | 12 | Every rule is enforced on the server, and profit per line includes the coupon |

### M5 — After-sales
| Plan | Scope | BRD | Done when |
|---|---|---|---|
| **plan-012 Returns** | Return requests (customer / staff), approve / reject, receive **back to stock (default) / damaged**, write-off and repair, refund through the ledger + PayPal, net figures, R17. A return on a counter sale with a live Tax Free record (plan-023) never changes the record; a ledger row raises the R1-2 review, a status change without one must call the review itself | 09 | A return puts stock back or into damaged stock, and refunds and profit are correct |
| **plan-013 Reviews** | Verified-purchase reviews, stars on cards and product page, review email, My reviews, moderation (hide with reason / unhide / reply), R19, "how reviews work" text | 11 | Customer reviews a delivered product, owner hides and replies, averages count published reviews only |

### M6 — Launch
| Plan | Scope | BRD | Done when |
|---|---|---|---|
| **plan-014 Reports** | R1–R8 (dashboard, sales, dues, cash collection, profit, rate change, stock, purchases), date ranges, PDF + Excel through the plan-025 report viewer (no CSV), owner-only figures | 05 | The owner can answer "what did we sell, who owes us, what did we earn" from the phone |
| **plan-025 Report viewer** ([plan](plan-025/plan.md) ✔ **built** 2026-12-25) | Packing slip, receipt, supplier ledger and Tax Free month in a framed viewer with PDF (WeasyPrint) and Excel downloads and Print; products export as Excel; no CSV · [D0013](decisions/0013-report-viewer-pdf-excel.md) | 04, 05 (owner 2026-12-25) | Every report shows on the phone and downloads as PDF and Excel |
| **plan-017 Portal settings forms** ([plan](plan-017/plan.md)) | `shop` app (ShopSettings singleton, ShippingMethod, CapZone) and owner-only portal screens: Shop info, Shipping, Payments (+ History pages, one log row per save, stale-edit 409, re-auth on money saves); Users screen in Build B | 04 §3–4, 02 §1–1.1 · D0006, D0008, D0009 | **Status: Build A built (shop info, shipping, payments) / Build B planned (users, identity).** Owner edits shop data and money rules on a phone, and every change is logged |
| **plan-026 Visitor analytics** ([plan](plan-026/plan.md) final v1.2 2026-12-27, not built) | Own server-side statistics (pages, products, cart and orders funnel, sources, devices, countries) on an owner-only Visitors page; a logged-in customer's product history only with opt-in; 14-day security log with the raw IP; no cookie banner (technical cookies only) · [D0014](decisions/0014-own-visitor-analytics.md), [LIA](plan-026/lia.md), [texts](plan-026/privacy-texts.md) | 00 Q32 (superseded), 06 | The owner sees what visitors look at and buy, and the adviser has signed off the texts and the LIA |
| **plan-016 AI chat bot** | Storefront chat (IT/EN): FAQ answers from published pages, product search, **own-order status for logged-in customers only**, read-only tools, provider adapter (API from owner), rate limit + spend cap, 30-day chat log, portal on/off + house answers | 13 | The bot answers, finds products and shows a customer's own order, and cannot change anything |
| **plan-027 Dynamic roles** ([plan](plan-027/plan.md) v1.3 2026-12-28, reviewed, not built) | Capabilities defined in code (68 keys, [catalogue](plan-027/capabilities.md)), roles in the database: the owner sees what each role holds, edits the Staff role, creates roles and assigns one to each portal user; a parity harness freezes today's behaviour before any change; fresh password and Activity log rows for role changes · [D0015](decisions/0015-dynamic-roles-and-capabilities.md) | 04 §4, 08 (owner 2026-12-28) | Staff keep exactly today's powers after the switch, and a new role sees only what its keys allow |
| **plan-015 Go-live** | Real company data (Q8), domain **nrgiftshop.it**, PayPal live + webhook, Sendcloud live, Telegram bot, visitor analytics from plan-026 (no Umami / Plausible, D0014) + adviser sign-off of the privacy texts and LIA, Google OAuth live, SEO (sitemap, hreflang, structured data), image pipeline, backups + restore test, monitoring, security review, owner and staff training | 06 | Site is live, a real order is paid and delivered, and backups are verified |

## Later (backlog)
Phase-2 reports (R9–R16) · bulk coupon codes · occasion reminders · saved gift recipients · review photos · SMS OTP · courier COD outside Florence · Satispay · customer WhatsApp / SMS · Brevo instead of Gmail SMTP · loyalty points · Apple / Facebook login · e-invoicing (SDI)

## Working rules
- One plan at a time: `/plan-new` → review the plan → `/orchestrate` → `/checkpoint`.
- A plan is done only when its checks pass and its "Done when" is shown working.
- New ideas found during work go to `.x/.ai-suggest-me/`, not into the current plan.
