# 06 — Non-functional requirements

_Status: draft v0.1 · links: [overview](00-overview.md)_

| Area | Requirement |
|---|---|
| Mobile | **Mobile first everywhere** (storefront, checkout, account, portal, emails). Checked at 360 / 390 / 768 / 1280 px, tap targets ≥ 44 px, no horizontal scroll, inputs ≥ 16 px. Full rules and definition of done: [D0009](../decisions/0009-mobile-first.md). |
| Code quality | SOLID principles applied the Django way (views thin, services own rules, adapters for outside services, one-way app dependencies): [D0008](../decisions/0008-solid-coding-principles.md). |
| Speed | Storefront pages load in < 2.5 s (LCP) on 4G. Images are resized and served as WebP/AVIF with lazy loading. |
| SEO | Server-rendered HTML, `/it/` + `/en/` URLs with `hreflang`, sitemap, product structured data, meta per language. |
| Security | HTTPS only. PayPal secret on the server only. Prices checked on the server. CSRF on all forms. Portal login with strong passwords, rate-limited, and optional 2FA for the owner. |
| Money integrity | All money in integer cents or `Decimal`, never float. Payment ledger is append-only. Order totals and stock changes are written atomically. PayPal capture and webhook are safe to repeat. |
| Privacy (GDPR) | Technical cookies only, so no cookie banner ([D0014](../decisions/0014-own-visitor-analytics.md), 2026-12-27; replaces "cookie consent as in the demo"); privacy and cookie policy IT/EN (drafts in [plan-026/privacy-texts.md](../plan-026/privacy-texts.md)); consent on the contact form; Level 2 viewing history only with the customer's opt-in; customer data export and delete on request; LIA for statistics and the security log ([plan-026/lia.md](../plan-026/lia.md)). |
| Accessibility | WCAG 2.1 AA basics: contrast, labels, keyboard use, alt texts. |
| Hosting | EU VPS with Docker (Q19): app, PostgreSQL, media, analytics. Domain **nrgiftshop.it** (Q28). |
| Email | Gmail / Google Workspace SMTP (Q20). Watch the daily send limit; the backend is swappable by settings (e.g. Brevo). SPF / DKIM / DMARC on the domain. |
| Staff alerts | Telegram bot (Q31). Bot token only in `.env`. Only linked portal users get messages. Messages carry the order number, total and a portal link, **no customer address or phone**. |
| Analytics | Own server-side visitor statistics in Django ([plan-026](../plan-026/plan.md), [D0014](../decisions/0014-own-visitor-analytics.md); supersedes Umami / Plausible, Q32): pseudonymous daily counts, no cookie, no raw IP; owner-only Visitors page; 90 days raw, then daily totals. |
| AI chat bot | Read-only tools, server-side API key, rate limit + monthly spend cap, chats deleted after 30 days, provider named in the privacy policy ([13](13-ai-chat.md)). |
| Backups | Daily DB backup, kept 30 days. Uploaded images backed up. **Encrypted and stored off the VPS on the owner's Google Drive.** Restore tested once before go-live. |
| Monitoring | Error tracking (**Sentry EU**, no personal data), an outside uptime check (**UptimeRobot**), and a **Telegram** alert to the owner (email fallback) if a PayPal webhook fails or `shop_tick` stops. |
| Browsers | Last 2 versions of Chrome, Safari (iOS), Firefox, Edge. |
