# Two addresses: the shop and the staff portal

One project, one database, one deploy, but two sites that do not know each other ([plan-028](../plan-028/plan.md), [D0016](../decisions/0016-portal-and-storefront-hosts.md)).

| | Shop | Portal |
|---|---|---|
| Production | `https://nrgiftshop.it` | `https://portal.nrgiftshop.it` |
| Development | `http://localhost:8000` | `http://portal.localhost:8000` |
| Setting | `SITE_URL` | `PORTAL_URL` |
| Who can log in | customers | owner and staff |
| The other site's pages | 404 | 404 |
| Log out goes to | the shop's home page | the staff login |

The only address the portal hands out for the shop is the customer's pay link (QR code), because the customer pays there.

## Development
- `python manage.py runserver`, then open the two addresses above. Chrome, Edge and Firefox resolve `portal.localhost` without any setup.
- To open the portal from a phone on the LAN, put an empty `PORTAL_URL=` line in `.env` (both sites on one address again) and add the PC's address to `ALLOWED_HOSTS`.

## Going live
1. **DNS:** `A` records for `nrgiftshop.it`, `www` and `portal`, all to `173.249.14.4`. Every other subdomain must work over HTTPS too (HSTS covers them all).
2. **Edge:** copy `deploy/edge/sites/nrgift-domain.caddy.example` over `/srv/edge/sites/nrgift.caddy`, then reload the edge Caddy. Wait until both names have a certificate.
3. **`.env`** (keep a copy of the old file):
   ```
   SITE_URL=https://nrgiftshop.it
   PORTAL_URL=https://portal.nrgiftshop.it
   ALLOWED_HOSTS=nrgiftshop.it,portal.nrgiftshop.it
   ```
   Remove `CSRF_TRUSTED_ORIGINS`. `www` is not in `ALLOWED_HOSTS`: the edge redirects it.
4. `$C up -d` (a `restart` does not read `.env` again). The app refuses to start when the two addresses do not fit together, and the message says why.
5. **Outside services use the shop address only:** the PayPal webhook `https://nrgiftshop.it/payments/paypal/webhook/`, the Sendcloud webhook `https://nrgiftshop.it/fulfilment/sendcloud/webhook/`, the Google redirect `https://nrgiftshop.it/accounts/google/login/callback/`. Then run `paypal_check`.

Everybody logs in again once. Links in old mails that carry the bare IP stop working.

## Check after the switch
- `https://portal.nrgiftshop.it` opens the staff login; log in with 2FA; log out returns to the staff login.
- `https://nrgiftshop.it/portal/` and `https://portal.nrgiftshop.it/it/` both say "Page not found".
- An owner email with the right password is refused on the shop's login.
- A customer is logged in on the shop while the portal is open in the same browser.
- The QR code of an unpaid order opens `https://nrgiftshop.it/...`.

## Back to one address
Set `PORTAL_URL=` (empty), keep both names in `ALLOWED_HOSTS`, `$C up -d`. No data changes.
