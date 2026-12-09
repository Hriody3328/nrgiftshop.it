# 06 — Non-functional requirements

_Status: draft v0.1 · links: [overview](00-overview.md)_

| Area | Requirement |
|---|---|
| Mobile | Storefront and portal fully usable at 360 px. Tap targets ≥ 44 px. No horizontal scroll. |
| Speed | Storefront pages load in < 2.5 s (LCP) on 4G. Images are resized and served as WebP/AVIF with lazy loading. |
| SEO | Server-rendered HTML, `/it/` + `/en/` URLs with `hreflang`, sitemap, product structured data, meta per language. |
| Security | HTTPS only. PayPal secret on the server only. Prices checked on the server. CSRF on all forms. Portal login with strong passwords, rate-limited, and optional 2FA for the owner. |
| Money integrity | All money in integer cents or `Decimal`, never float. Payment ledger is append-only. Order totals and stock changes are written atomically. PayPal capture and webhook are safe to repeat. |
| Privacy (GDPR) | Cookie consent (as in the demo), privacy policy IT/EN, consent on the contact form, customer data export and delete on request. |
| Accessibility | WCAG 2.1 AA basics: contrast, labels, keyboard use, alt texts. |
| Hosting | EU VPS with Docker (Q19): app, PostgreSQL, media, analytics. Domain **nrgiftshop.it** (Q28). |
| Email | Gmail / Google Workspace SMTP (Q20). Watch the daily send limit; the backend is swappable by settings (e.g. Brevo). SPF / DKIM / DMARC on the domain. |
| Staff alerts | Telegram bot (Q31). Bot token only in `.env`. Only linked portal users get messages. Messages carry the order number, total and a portal link, **no customer address or phone**. |
| Analytics | Cookie-free self-hosted analytics (Umami or Plausible, Q32). No consent banner entry needed for it. |
| AI chat bot | Read-only tools, server-side API key, rate limit + monthly spend cap, chats deleted after 30 days, provider named in the privacy policy ([13](13-ai-chat.md)). |
| Backups | Daily DB backup, kept 30 days. Uploaded images backed up. Restore tested once before go-live. |
| Monitoring | Error tracking, and a **Telegram** alert to the owner (email fallback) if a PayPal webhook fails or `shop_tick` stops. |
| Browsers | Last 2 versions of Chrome, Safari (iOS), Firefox, Edge. |
