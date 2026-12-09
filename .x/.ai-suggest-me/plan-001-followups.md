# plan-001 follow-ups (not asked for)
- Lighthouse on pull requests too (Q4 says PR + nightly; only nightly now).
- Login LCP measured 2.6 s on dev runserver (D0009 target < 2.5 s on 4G); re-measure behind Caddy with compression.
- Email templates use `{% if LANGUAGE_CODE == "it" %}` branches; convert to `{% translate %}` once gettext is available.
- `/healthz` runs on every uptime ping; fine now, consider caching 30 s if traffic grows.
