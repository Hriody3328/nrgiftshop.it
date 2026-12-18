# plan-008 manual checks (portal operations, Build A)

Plan: [plan-008](../../docs/plan-008/plan.md). Use a phone or devtools at 360 px. Write the order number and the outcome under each "result:" line.

## M1 Staff phone day (dev server)

Setup: dev server running, `.env` with a Telegram bot linked to one owner and one staff user, checkout dev preview on. Log in as **staff** on the phone. Make test orders from the shop: one Express C, one Standard A (paid with the PayPal sandbox or via a Confirmed test order), one Pickup, one B with deposit.

Steps, each action once:
1. Home: cards show counts; each card opens its filtered list.
2. Orders list: tabs, filters, search by number / name / phone while typing.
3. Confirm a New C order. Reject another New C order with a reason.
4. Ship the Standard order: first try without a tracking number (refused), then with carrier and tracking number. Replace the tracking number once (Shipped only).
5. Ship the Express order ("Out for delivery"). Mark the Pickup order Ready.
6. Today's deliveries: card shows address, map, call, WhatsApp; Collect & deliver with cash; Show QR; Refused with a reason on another order; bulk "Out for delivery".
7. Record payment (+ sheet) on a Confirmed order: amount at most the balance. Tap twice quickly: only one payment is recorded.
8. Deliver an order with balance 0; Deliver a Pickup order with the PIN.
9. Request cancellation as a customer on a New order, then **Approve** it. Repeat on another order and **Decline** it (customer mail is neutral, no staff reason).
10. Cancel an order with nothing paid as staff. Try to cancel a paid order as staff (not offered).
11. Counter sale: add items, complete with cash, open the receipt. Open a packing slip (no prices, gift notes in a box).
12. Staff never see cost, profit, PayPal ids or the money panel link.

Expected: every action works without horizontal scroll, buttons are at least 44 px, no console errors. **Telegram alerts** (new order, deposit arrived, cancel requested) arrive and the link in each opens the right order in the portal (after login).

result:

## M2 Sendcloud test account (Build B part 2, after the keys)

Built and tested with a fake client only. Do this once the owner has a Sendcloud account with a test or low-cost carrier contract. Keys go in `.env` yourself (Claude never reads or prints it). Runbook: `docs/ops/sendcloud.md`.

1. Put the four keys in `.env`: `SENDCLOUD_PUBLIC_KEY`, `SENDCLOUD_SECRET_KEY`, `SENDCLOUD_SHIPPING_OPTION_CODE` (for example `brt:standard`), `SENDCLOUD_SENDER_ADDRESS_ID` (a number). `SENDCLOUD_WEBHOOK_SECRET` only if the panel has a Webhook Signature Key. Restart the server.
2. `manage.py check`: no `fulfilment.E001`, `E002`, `W001`. Try once with one key removed: `E001` appears (put it back).
3. Portal, shop settings: set the **Standard** shipping method's carrier to **Sendcloud**.
4. Create a test Standard order and Confirm it. On the order, **Create label** (leave the weight, then try once with a typed weight). Expect: `label_created`, carrier and tracking number shown. Note any refusal reason shown (code and field).
5. **Print**: the PDF opens and shows the right address. Open `/portal/orders/<number>/label.pdf` while logged out: no PDF.
6. **Void** with a reason: the label is cancelled (check in the Sendcloud panel), the order is still Confirmed. **Create** again.
7. **Ship** with the label (no tracking typed): the order is Shipped, the shipment is `in_transit`, the customer mail shows carrier and number.
8. Webhook: register `https://<domain>/fulfilment/sendcloud/webhook/` (event Parcel status changed, "Webhook feedback required"). Use Sendcloud's **Test API Webhook**: the panel shows 200, and the admin has a new **Sendcloud webhook event** row. If you use the bare IP `https://173.249.14.4`, note whether Sendcloud accepts it (unverified). Repeat with a wrong signature key once: 401 in the panel, no event row.
9. Status ids: run `GET https://panel.sendcloud.sc/api/v2/parcels/statuses` with the keys on your own machine. Write the list (id and message) here, mark which ids are in transit, problem, cancelled or delivered, and give it to the developer to update `apps/fulfilment/carrier_status.py` (add an id only when confirmed). Confirmed so far: 3, 4, 5, 6 in transit; 11 delivered; 1000 ready; 1002 failed; 2000 cancelled.
   - Status id list:
10. Carrier delivered: when a test parcel shows delivered (or an id 11 event arrives), the order is still **Shipped**; it shows in the orders list filter **Carrier delivered**; tap **Deliver** there. The order becomes Delivered only after that tap.
11. A problem status (id mapped to problem): one alert to owner and staff, with a link to the order.
12. Cancel a Confirmed order that has a label: within an hour the label is cancelled at Sendcloud (tick `fulfilment_void_orphans`).
13. With no keys (remove them, restart): the label button is hidden, manual tracking works, the webhook URL answers 404.

Expected: as the plan F17 to F22 says, and the "What is NOT confirmed" list in `docs/ops/sendcloud.md` section 9 is answered.

result:

## M3 Click one real tracking number per carrier

The builder could not verify the URL templates in `apps/fulfilment/carriers.py`. For each carrier, take a real parcel number (from a past shipment), enter it as the tracking number on a test Standard order, ship, and click the link on the tracking page and in the customer mail.

Expected: the carrier's own page opens and shows that parcel (not an error or a search form with an empty box).

| Carrier | Template (`{number}` = the tracking number) | Real number used | Works? |
|---|---|---|---|
| BRT | `https://www.mybrt.it/it/mybrt/my-parcels/incoming?parcelNumber={number}` | | |
| GLS | `https://www.gls-italy.com/?option=com_gls&view=track_e_trace&mode=search&numero_spedizione={number}&tipo_codice=nazionale` | | |
| Poste Italiane | `https://www.poste.it/cerca/index.html#/risultati-spedizioni/{number}` | | |
| SDA (same page as Poste) | `https://www.poste.it/cerca/index.html#/risultati-spedizioni/{number}` | | |
| DHL | `https://www.dhl.com/it-it/home/tracking.html?tracking-id={number}` | | |
| UPS | `https://www.ups.com/track?tracknum={number}` | | |
| Other | no link (the number is shown as text) | | |

If one fails, note the working URL here; the fix is one line in `carriers.py`.

result:

## M4 Owner re-auth

Log in as **owner** (log in, then wait more than 5 minutes so the re-auth is stale).
1. Open the money panel of an order (`/portal/payments/orders/<number>/`): the **password page comes first**, before any form. After the password the panel opens.
2. Open an owner action on an order (Switch to pay-later, Reset PIN, Abort cancel, Remove Verified): password first, then the confirm form with a reason.
3. Cancel a **paid** order as owner: you are sent to the confirm page and asked for the password.
4. Log in as **staff** and open the same owner URLs: 403, never a password prompt.
5. Replay safety: on a money form (credit or manual refund) let the session go stale, submit, enter the password. The refund or credit is written **once**. Submit the same form again from the old tab: "already done" or "The order changed", nothing written.
6. Manual refund: only the reason codes that fit the status are offered (Cancelling: `cancel`; Delivery refused: `refused`; final: `late`; overpaid: `correction`).

result:
