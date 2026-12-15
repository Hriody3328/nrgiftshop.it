# plan-005 manual check (Build B, storefront side)

Use a phone or devtools at 360 px (also 390 / 768 / 1280). Dev server with `STOREFRONT_CART_ENABLED` and the checkout dev preview on. Tick each line.

- [ ] Stock cap in the drawer: "+" stops at the free stock and shows "Disponibili solo N".
- [ ] Guest: `/it/cassa/` shows only option A enabled; B and C are greyed with the reason "Accedi ...".
- [ ] Registered account: A and B are available (with Pickup, or Express to a cash-on-delivery CAP); C is greyed ("si apre dopo il primo ordine completato").
- [ ] Verified account: A, B and C are available with Pickup; C is greyed above the pay-later limit.
- [ ] Standard delivery: B and C are greyed with the reason "solo per Ritiro o Express".
- [ ] Express with a CAP outside the Express / cash-on-delivery lists: B and C greyed ("non disponibile per il tuo CAP"); typing the CAP re-prices without a page reload.
- [ ] Pickup hides the address block; going back to Standard shows it again.
- [ ] Express shows the cut-off time; after the cut-off the summary says the order ships the next working day.
- [ ] No horizontal scroll, taps >= 44 px, fields 16 px, sticky "Conferma ordine" (52 px) stays visible.
- [ ] Double-tap "Conferma ordine": one order only; the button is disabled while sending.
- [ ] Devtools: edit the hidden `quote_fingerprint` or add a `price` / `total` field and submit: no effect on the price (409 "Prezzi o disponibilita modificati" or the server price wins).
- [ ] Place an A order: the done page says "Pagamento non ancora disponibile" with the reservation expiry and a contact link. There is NO pay button anywhere.
- [ ] Place a C order (verified account, Pickup): "Ordine ricevuto" with a link to the order page.
- [ ] Tracking link from the email in a private window: opens the order and the address bar shows the URL WITHOUT `?t=`.
- [ ] Pickup order: the PIN card shows on the order page while the order is New / Confirmed / Ready.
- [ ] Order page shows "Pagato € X · Da pagare € Y"; no cost or profit is visible anywhere.
- [ ] Resend: `/it/ordine/nuovo-link/` with the right email shows the generic banner and the old link / old browser tab now gives 404; with a wrong email the same banner shows and the old link still works.
- [ ] Orders coming soon: with `ORDERS_CHECKOUT_OPEN` off (and no dev preview) `/it/cassa/` shows "Ordini in arrivo".
- [ ] Lighthouse mobile on `/it/cassa/` and `/it/ordine/<n>/`: Performance >= 85, Accessibility >= 90.
