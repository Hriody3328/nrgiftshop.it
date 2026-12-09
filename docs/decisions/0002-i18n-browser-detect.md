# 0002 — Languages: IT/EN, browser detection, language URL prefixes

_Status: **accepted** · 2026-12-09_

## Context
Customers are Italian and international (tourists in Florence, gifts sent from abroad). The site must switch to the visitor's language by itself, and both languages must be indexable.

## Decision
- Languages: `it` (default) and `en`.
- Django `LocaleMiddleware` + `i18n_patterns` → `/it/...`, `/en/...`. A visit to `/` redirects using `Accept-Language`. A manual switch sets the language cookie, which wins from then on.
- Interface strings: gettext `.po` files.
- Content (product, category, offer, banner texts): translated fields per language in the DB, with fallback to Italian. Implementation (e.g. django-modeltranslation vs explicit `_it`/`_en` fields) is chosen in the catalogue plan, after checking current library docs.
- Emails are sent in the language the order was placed in (stored on the order).

## Consequences
- Each translatable field needs two inputs in the portal. The portal shows IT and EN side by side, and EN may be left empty.
- `hreflang` tags and a sitemap for both languages.
