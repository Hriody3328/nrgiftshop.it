# 0001 — Stack: Django, server-rendered templates and HTMX

_Status: **accepted** · 2026-12-09_

## Context
- The approved design is plain HTML, CSS and JS (`web-demo-templates/`) with no build step.
- SEO matters for a shop in two languages.
- The portal must be fast on phones, and the work is mostly lists, forms and status buttons.
- One small team maintains it. The PayPal plan is already written for Django and DRF.

## Decision
- **Backend:** Django **6.1**, upgraded to **6.2 LTS** (April 2027) before go-live; PostgreSQL; Python 3.13. (Owner decision P1 in [plan-001](../plan-001/plan.md), 2026-12-09. Django 6 brings template partials for HTMX and built-in CSP.)
- **Storefront:** Django templates that reuse the demo CSS as-is. The vanilla JS parts (cart drawer, filters, gallery) are kept and fed by the server.
- **Portal:** Django templates + **HTMX** for in-place updates (confirm, collect, add a line) without a SPA. Small UI state is handled by a little vanilla JS or Alpine.js.
- **API:** a small DRF (or Ninja) API only where JS needs JSON: PayPal create and capture, cart, live search.
- **i18n:** Django's built-in i18n. See 0002.
- **Not Next.js for now.** It would mean two apps, two deploys and a rewrite of the demo. We can revisit this if a mobile app or a heavy SPA is ever needed. The API layer keeps that door open.

## Consequences
- One codebase, one deploy, good SEO for free.
- The demo HTML becomes Django templates almost line by line.
- Less "app-like" than an SPA. HTMX covers the portal's needs.
