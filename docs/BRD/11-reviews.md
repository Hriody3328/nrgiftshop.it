# 11 — Product ratings and reviews

_Status: draft v0.1 · 2026-12-09 · links: [07 accounts](07-customer-accounts.md) · [04 portal](04-portal.md)_

## 1. Who can review
| Rule | Default | Owner setting |
|---|---|---|
| Must be logged in | Yes | — |
| Must have **bought and received** the product (an order with it is Delivered) | Yes, shown as the badge **"Acquisto verificato / Verified purchase"** | Can allow any logged-in customer. Those reviews get no badge. |
| Reviews per customer per product | 1. The customer can edit or delete their own review later. | — |
| Returned items | The review stays, and is marked "returned" for the owner only | — |

## 2. What the customer writes
- **Stars 1–5** (required)
- **Comment** (optional, 10–1000 characters), in any language
- Optional title. Photos come in phase 2.
- Where: the product page ("Scrivi una recensione"), My orders → delivered order → "Rate these products", and a **review request email** sent N days after delivery (default 5, owner setting).

## 3. Where reviews show
| Place | Shows |
|---|---|
| Product card (shop, home) | ★ average + count, e.g. ★ 4,8 (23). Hidden when there are no reviews yet. |
| Product page | Average, count, a 5→1 star bar chart, the list of reviews (newest first, can sort by highest / lowest / with comment), verified badge, the shop's reply |
| Home hero ("4,9/5 · 2.300 recensioni" in the demo) | Calculated from real published reviews, not typed in |
| Search engines | Product rating structured data, from published reviews only |

The average and count use **published reviews only**. Hidden reviews never count.

## 4. Moderation (portal → Reviews)
- **Publishing:** reviews go live immediately (default). Owner setting: "Approve before publishing".
- **Hide:** the owner (or staff, if the owner allows it) can **hide** a review. A reason is required: offensive or abusive language, spam or advertising, personal data (phone, address), not about the product, fake or suspicious. The review disappears from the site and the average.
- **Unhide** at any time. Every hide and unhide is in the activity log with who, when and why.
- The shop **never edits** a customer's text. It can only hide it, or reply under it.
- **Shop reply:** one public reply per review, IT/EN, e.g. to answer a complaint.
- The customer sees their hidden review in their account marked "Non pubblicata", with the reason, and can edit it to fix the problem.
- Optional: a small notice to the owner for every new review of 1–2 stars, so they can reply quickly.

Portal screen: tabs **New · Low rating (1–2★) · Hidden · All**. Each row shows stars, product, customer, comment, verified badge and date. Actions: Hide · Unhide · Reply · Open order.

> ⚠ **Compliance note for the owner (EU/Italy consumer rules on reviews):** the site must say how reviews are checked (e.g. "only customers who bought the product can review it"). Negative reviews must **not** be hidden just because they are negative. Hide only for the reasons above. Please confirm the exact wording with the shop's consultant. A short "How reviews work" text is added to the FAQ / Terms page ([10](10-content-pages.md)).

## 5. Reports
- **R19 Ratings by product**: average, count, share of 1–2★, latest low reviews. Helps spot product or supplier problems.
- Hidden reviews per reason (owner).
