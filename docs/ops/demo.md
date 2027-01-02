# The test site: demo.nrgiftshop.it

A second copy of the whole application on the same server, for trying orders and every money movement without touching the real shop (owner, 2027-01-02).

| | Real shop | Test site |
|---|---|---|
| Shop | `https://nrgiftshop.it` | `https://demo.nrgiftshop.it` |
| Portal | `https://portal.nrgiftshop.it` | `https://demo-portal.nrgiftshop.it` |
| Folder | `/srv/apps/nrgift` | `/srv/apps/nrgift-demo` |
| Compose project | `nr-gift-shop` (`compose.edge.yml`) | `nr-gift-shop-demo` (`compose.demo.yml`) |
| Settings | `config.settings.prod` | `config.settings.demo` |
| Database, media | own | own (`nrgift_demo`) |
| PayPal | live keys only | sandbox keys only |
| Checkout | behind the go-live gate | open |

Every page (shop and portal) of the test site shows a yellow DEMO notice and is hidden from search engines.

## What keeps them apart
- `demo.py` refuses to start with live PayPal keys, Sendcloud keys, another database name, or an address that does not start with `demo.` / `demo-`. `prod.py` refuses sandbox PayPal keys.
- Never start the demo with `compose.edge.yml`: it would answer under the real shop's name on the edge network.
- The seed is one copy of the real shop, made on the first `setup` and kept in `/srv/backups/nrgift-demo-seed/`. A reset goes back to it. Do not make a new seed once real customers have ordered: their data must not reach the test site.

## Commands
```
ssh deploy@173.249.14.4 /srv/apps/nrgift-demo/deploy/demo.sh update   # latest main
ssh deploy@173.249.14.4 /srv/apps/nrgift-demo/deploy/demo.sh reset    # all test data back to the start
.venv/Scripts/python deploy/push_env.py --demo                        # owner's PC: PayPal sandbox and Google keys
```
`update.sh` of the real shop does not touch the test site: update both. There is no backup of the test data.

## Outside services
- **PayPal sandbox:** the webhook of the sandbox app points to `https://demo.nrgiftshop.it/payments/paypal/webhook/`. Payments made on a developer's PC with the same sandbox app also send their events there; the demo does not know those orders and may raise a "money for an unknown order" alert. Ignore it.
- **Order numbers** start above 1,000,000 and jump at each reset, because PayPal refuses an invoice number it has seen before.
- **Google sign-in:** add `https://demo.nrgiftshop.it/accounts/google/login/callback/` to the client's redirect addresses, or use the test customer `cliente@demo.nrgiftshop.it` (password in `.env.customer` on the server; `demo.sh` makes the account again after a reset).
- **Mail:** never sent. Each mail is written to the log instead: `docker logs nr-gift-shop-demo-web-1` or `...-tick-1`.
- **Telegram, Sendcloud:** off; `demo.py` refuses their keys.
- **Staff logins** are the ones of the real portal on the day of the seed, without the second factor. Private files (labels, return photos) are not copied.
