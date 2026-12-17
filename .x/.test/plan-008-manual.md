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

## M2 Sendcloud sandbox (Build B, after the keys)

Not built yet. Do this after Build B and after the owner has Sendcloud sandbox keys in `.env` (never read or printed by Claude).
1. Standard order, Confirmed: create a label, print the PDF, ship.
2. Void a label before shipping; "Check again" on a pending label.
3. Send a sandbox webhook: the carrier status changes, the order does not become Delivered.
4. With no keys: the label button is hidden, manual tracking works.

Expected: as the plan F17 to F22 says.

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
