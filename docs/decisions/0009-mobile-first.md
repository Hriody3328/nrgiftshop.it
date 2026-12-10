# 0009 — Mobile first everywhere, with a checked definition of done

_Status: **accepted** · 2026-12-09 · BRD: [01](../BRD/01-storefront.md) · [04 §1](../BRD/04-portal.md) · [06](../BRD/06-non-functional.md)_

## Context
Most customers will shop from a phone, and staff run the shop from a phone. The BRD already says "usable at 360 px", but not how this is checked, nor what it means for tables, emails, PDFs, the chat window and the portal.

## Decision
**Design order:** every screen is built for the phone first (360 px), then widened for tablet and desktop. Never the other way round.

**Rules for every page (storefront, portal, account, checkout)**
| Area | Rule |
|---|---|
| Widths checked | **360, 390, 768, 1280 px** (small Android, iPhone, tablet, desktop) |
| Layout | No horizontal scroll. Text ≥ 16 px for body and inputs (avoids iOS zoom). Safe-area insets on notched phones. |
| Touch | Tap targets ≥ 44 × 44 px with space between them. Main actions within thumb reach (bottom bar / sticky action button in the portal). |
| Forms | Right keyboard per field (`tel`, `email`, `numeric`), autocomplete attributes, one column on phone, errors next to the field. |
| Tables (portal) | Turn into compact cards / rows on phone; never a sideways-scrolling table as the only view. |
| Images | Responsive `srcset`, WebP / AVIF, lazy loading. Banners have a separate mobile image and focus point. |
| Speed | LCP < 2.5 s on a 4G phone. Minimal JS: HTMX + small vanilla scripts. |
| Overlays | Cart drawer, filters, chat window and modals are full-screen sheets on phone and close with one tap / back gesture. |
| Emails | Single-column, ≤ 600 px, readable on phone mail apps, tappable buttons. |
| PDFs (receipt, packing slip) | A4 for print, but the same data is also shown as a phone-readable page. |
| Portal extras | One-hand use, bottom bar, swipe / tap actions, camera upload for product and receipt photos, works on a slow connection (clear loading states, no double submit). |
| Accessibility | WCAG 2.1 AA basics on phone too: contrast, labels, focus, screen reader names. |

**Definition of done for any UI work**
1. The `ui-verifier` agent (Playwright) opens every changed page at **360, 390, 768 and 1280 px**, checks no horizontal scroll, tap-target size and console errors, and saves screenshots to `.x/.tmp/`.
2. A Lighthouse mobile run on key pages (home, shop, product, checkout, portal home) shows Performance ≥ 85 and Accessibility ≥ 90.
3. If a page fails, the plan step is **not** done.

## Consequences
- Each plan's "UI" section lists its pages and the phone layout of each.
- plan-001 sets up the base layout, the breakpoints and the Playwright / Lighthouse checks so later plans only reuse them.


## Amendment 2026-12-10: compact portal on desktop with a mouse
The owner asked for smaller type and tighter controls in the staff portal. Rule: from 1024 px **and** a mouse
(`hover: hover` and `pointer: fine`) the portal may use compact controls (inputs and buttons 26-34 px, text 11-13 px,
icon buttons >= 20 px). Phones, tablets and touch laptops/iPads keep the original rules: body and inputs >= 16 px,
tap targets >= 44 px. The storefront is not affected. `tests/e2e/test_mobile_layout.py` applies the compact limits
only to portal pages at >= 1024 px.

2026-12-10 (later): the owner asked for denser screens (more rows per screen, less scrolling). Mouse desktop limits are now: tap >= 20 px, text >= 10 px. The sidebar link height follows the window height (`clamp(20px, 2.2vh, 28px)`).
