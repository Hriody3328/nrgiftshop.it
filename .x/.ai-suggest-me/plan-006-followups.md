# plan-006 follow-ups (not asked for)

Found while building and testing plan-006 (2026-12-16). Nothing here blocks the build.

## Security (residual, from the round-2 audit)
- **Webhook verify cap can be filled.** The global 60/min PayPal verify cap is shared by everyone. About 200 IPv4 addresses (or many IPv6 /64s) at 3 failed verifies per 10 min each fill it, and real PayPal webhooks then get 500 until the flood stops. PayPal retries for 3 days. Captures are covered by reconcile and refunds/reversals by the daily sweep, but dispute flags are delayed.
  - Fix A: verify signatures locally. Compute CRC32 of the raw body, then check RSA over `transmission_id|time|webhook_id|crc`. Accept the cert URL only on `https://api(.sandbox)?.paypal.com/` and cache the cert. A forged event then costs nothing, and the cap can go.
  - Fix B (minimum): group the per-IP breaker by IPv6 /48 (today /64, `apps/audit/context.py`).
- **`PaymentAttempt.session_hash` is stored but never checked.** There is no money impact: a capture only completes what the payer approved, on the attempt's own order. Decide whether to enforce it or drop the column.

## Code
- `apps/portal/payments/selectors.py`: rename `paypal_net`. Expose a public `balances(orders)` in `apps.orders.selectors` instead of importing the private `_SIGNED`.
- `integrations/paypal/fake.py` `capture_json`: `fee` / `net` default to 0.60 / 9.40 whatever the amount. So the portal shows "Netto €9.40" for a €55.90 seed payment. Default `net = amount - fee` so seeded screens look real.

## Lighthouse (all pre-existing, not plan-006)
- Footer `details.fg > summary > h5` breaks `heading-order` on every storefront page.
- Tracking page status chip `.co-chip.st-confirmed` fails `color-contrast` (plan-005).

## Tooling
- `npx @playwright/mcp install-browser` removed this project's Playwright build (chromium 1255). The reason: `.venv`'s Playwright was not registered in `ms-playwright/.links`, so the installer's clean-up treated the build as unused. It was restored with `.venv/Scripts/python -m playwright install chromium`, which also registers it. If the Playwright MCP is needed, install its browser in a way that does not run that clean-up.
