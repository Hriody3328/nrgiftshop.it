# Sendcloud runbook

_Written 2026-12-18 (plan-008 Build B part 2) for the owner and the next developer. Plan: [plan-008](../plan-008/plan.md) · manual test list: `.x/.test/plan-008-manual.md` (M2)._

**The live test is still open.** The code was built against Sendcloud's documentation and tested with a fake client. Nothing has run against a real Sendcloud account yet; that waits for the owner's keys (M2). Things marked **(unverified)** were not confirmed. Section 9 lists them all.

## 1. What the integration does

Standard orders can get a shipping label from Sendcloud. Staff press **Create label** on a Confirmed Standard order, print the PDF, stick it on the parcel and press **Ship**. Sendcloud then sends status updates to our webhook. The updates only change the shipment's carrier status. **They never mark an order Delivered and never touch money.** When the carrier says "delivered", the order shows in the **Carrier delivered** filter of the orders list and staff tap **Deliver** (the normal rules still apply, for example balance = 0).

Without keys nothing breaks: the label buttons are hidden, the webhook answers 404 and manual tracking (carrier plus number typed by hand) works as before. Manual tracking is always available.

Where the code lives:

| Path | What |
|---|---|
| `integrations/sendcloud/` | The only code that talks to Sendcloud (`client.py` HTTP, `fake.py` for tests, `protocol.py`, `signature.py`). |
| `apps/fulfilment/services/labels.py` | Create, check again, void, read the PDF, void orphans. |
| `apps/fulfilment/services/webhooks.py` | Verify, store and apply a webhook. |
| `apps/fulfilment/carrier_status.py` | Sendcloud status ids to our shipment status (section 5). |
| `apps/fulfilment/services/purge.py`, `tasks.py` | Retention and the two ticks (section 8). |
| `apps/fulfilment/privacy.py` | Privacy section (erase, export, blocker). |
| `apps/portal/orders/views_labels.py` | The portal buttons and the PDF view. |

## 2. Settings and checks

Five keys. Set them in the server's `.env` (never in git, never in the portal):

| Setting | Value |
|---|---|
| `SENDCLOUD_PUBLIC_KEY` | Public key of the Sendcloud API integration. |
| `SENDCLOUD_SECRET_KEY` | Secret key of the same integration. Server only. |
| `SENDCLOUD_SHIPPING_OPTION_CODE` | The v3 shipping option code used for Standard labels, a string such as `brt:standard`. |
| `SENDCLOUD_SENDER_ADDRESS_ID` | The numeric id of the shop's saved sender address in Sendcloud (a positive whole number). |
| `SENDCLOUD_WEBHOOK_SECRET` | **Optional.** Only if Sendcloud signs webhooks with a separate "Webhook Signature Key". Empty means the secret key is used. |

Sendcloud counts as **configured** only when the first four are all set. All four empty = Sendcloud is off.

| Rule | Where | What happens |
|---|---|---|
| Keys partly set | `manage.py check` | `fulfilment.E001` (also for a sender address id that is not a positive whole number) |
| The fake client outside the test settings | `manage.py check` | `fulfilment.E002` |
| The Standard shipping method has carrier `sendcloud` but Sendcloud is off | `manage.py check` | `fulfilment.W001` (warning: manual tracking only) |
| Production: keys partly set, bad sender id, a webhook secret of only spaces, the fake client | start of Django | Django refuses to start (`config/settings/prod.py`) |

No secret appears in any check message or log.

## 3. Owner setup, step by step

1. Log in to the Sendcloud panel. Make sure the account has the carrier contract(s) you want (for example BRT) and a saved **sender address** (Settings → Addresses) **(check in the panel)**.
2. **Settings → Integrations → Sendcloud API** → create an integration (name it for example "NR Gift Shop"). Copy the **Public key** and the **Secret key** **(check in the panel; menus change)**. The secret is shown once, so keep a copy.
3. Find the **sender address id**: open the sender address in the panel; the number in the page address, or the id shown in the details, is the id **(check in the panel)**. If the panel does not show it, ask the developer: it can be read with the API call `GET https://panel.sendcloud.sc/api/v3/addresses/sender-addresses` using the keys **(unverified)**.
4. Find the **shipping option code**: it is the code of the carrier service you ship Standard orders with, for example `brt:standard`. The list is in the panel's shipping options, or from the API call `GET https://panel.sendcloud.sc/api/v3/shipping-options` **(unverified)**. Use a service that your contract really offers for Italy and the parcel sizes you ship.
5. Put the keys in `.env`:
   - **Server:** edit `/srv/apps/nrgift/.env` as in [deploy.md](deploy.md), then `$C up -d` (restart web and tick).
   - **Dev PC:** edit the repo's `.env`, restart the dev server.
   - Never paste the keys into chat, a ticket or git. `docker/prod.env.example` lists the names with empty values.
6. Run `manage.py check` (on the server: `docker compose exec web python manage.py check`). It must show no `fulfilment.E00x`.
7. In the portal, open the shop settings and set the **Standard** shipping method's carrier to **Sendcloud** (so the label button appears). Until then `fulfilment.W001` does not apply and no label is offered.
8. Register the webhook (section 4).
9. Confirm the status ids (section 5) before go-live.
10. Run the manual list M2 in `.x/.test/plan-008-manual.md`.

## 4. Webhook registration

- **URL:** `https://<domain>/fulfilment/sendcloud/webhook/` (HTTPS). Live: `https://nrgiftshop.it/fulfilment/sendcloud/webhook/`.
- In the Sendcloud panel: **Settings → Integrations →** your Sendcloud API integration → **Webhooks** **(check in the panel)**. Add the URL and tick the event **Parcel status changed** (`parcel_status_changed`). Choose **Webhook feedback required**, so that Sendcloud retries when we answer with an error.
- **Signature:** Sendcloud sends the header `Sendcloud-Signature`: the hex HMAC-SHA256 of the raw body. The key is the "Webhook Signature Key" if the panel has one, otherwise the integration's secret key. If you set a signature key in the panel, put the same value in `SENDCLOUD_WEBHOOK_SECRET`; otherwise leave it empty.
- Sendcloud retries a failing listener up to 10 times (first after 5 minutes, at most 1 hour apart), then lists it in its failed-request log.
- **The VPS preview** runs on a bare IP, `https://173.249.14.4`. That works for the webhook only if Sendcloud accepts an IP address as a webhook URL. **This is unverified.** If it does not, test the webhook on a dev PC with a tunnel (see [paypal.md](paypal.md) section 4: `cloudflared tunnel --url http://localhost:8000`, register the tunnel address, add the host to `ALLOWED_HOSTS`), or wait for the domain.
- The endpoint is outside the language prefix and CSRF-exempt; the signature is the authentication. No login, no IP allow-list.

What the endpoint answers:

| Answer | Meaning |
|---|---|
| 200 | Accepted, duplicate, ignored, or an unknown parcel (so Sendcloud does not retry forever). |
| 400 | Valid signature but the body is not usable. The delivery is stored with result `error`. |
| 401 | Bad or missing signature. Nothing is stored. |
| 404 | Sendcloud is not configured (no keys). |
| 413 | Body over 64 KB. |
| 429 | More than 10 **failed signatures** in 10 minutes from one IP. Valid events are never limited. |
| 500 | A database error. Sendcloud retries. |

## 5. Status ids

The webhook carries a **numeric** status id (API answers carry text codes). The mapping lives in `apps/fulfilment/carrier_status.py`.

**Confirmed** (from Sendcloud's documentation):

| Id | Meaning | What we do |
|---|---|---|
| 3 | En route to sorting center | Shipment `in_transit` |
| 4 | Delivery delayed | `in_transit` |
| 5 | Sorted | `in_transit` |
| 6 | Not sorted | `in_transit` |
| 11 | Delivered | `delivered_by_carrier` (shows in the "Carrier delivered" filter; the order stays Shipped) |
| 1000 | Ready to send | No change |
| 1002 | Announcement failed | `problem` (one alert to owner and staff) |
| 2000 | Cancelled | `voided` while the label was never used (`label_pending` / `label_created`); otherwise `problem` |

**Every other id is neutral:** its code and text are stored on the shipment, the status does not change and no alert is sent. So a missing id can never create a false "delivered" or a false problem, but a real problem (failed delivery, refused, returned) will not alert anyone until its id is added.

**Before go-live, with real keys:**

1. Fetch the full list once: `GET https://panel.sendcloud.sc/api/v2/parcels/statuses` with HTTP Basic auth (public key as user, secret key as password). It returns `{id, message}` pairs. (The v3 list returns only text codes, no ids.) Do not paste the keys into chat; run it on your own machine.
2. Compare it with the table above and with the status names in section 9.
3. Ask the developer to add each id to `apps/fulfilment/carrier_status.py`, with a test. Add an id **only after it is confirmed**. Suggested meaning by name (unverified ids):
   - in transit: Announced, Announced: not collected, Parcel en route, Driver en route, Being sorted, At sorting centre, Shipment picked up by driver, Delivery date / method / address changed;
   - problem: Delivery attempt failed, Unable to deliver, Refused by recipient, Returned to sender, Address invalid, Exception, At customs, Error collecting;
   - cancelled: Cancelled upstream, Cancellation request, Submitting cancellation request;
   - service point pickups (Awaiting customer pickup, Shipment collected by customer): decide with the owner whether they count as delivered.
4. A change of this file needs a deploy. Webhooks that arrived earlier keep their stored status code and text, but the shipment status is not recomputed; staff can read the carrier text on the order.

## 6. How to check that it works

1. `manage.py check` shows no `fulfilment.E001`, `E002` or `W001`.
2. Create a label on a test Confirmed Standard order. The shipment goes `label_pending` then `label_created`; the carrier and the tracking number appear. Print the PDF.
3. In the Sendcloud panel, use **Test API Webhook** **(check in the panel)**. In the Django admin, **Sendcloud webhook events** shows a new row with a result (`ok`, `unknown_parcel`, or `ignored`; a test payload usually has an unknown parcel). `401` in the panel's log means the signature key is wrong (section 7).
4. Run the whole list M2 in `.x/.test/plan-008-manual.md`.

## 7. What staff and the owner see, and what to do when it goes wrong

**Labels**

- **Create label** (two phases): the shipment is saved as `label_pending`, then Sendcloud is called, then the shipment becomes `label_created`. Weight defaults to the sum of variant weights (500 g for a variant with no weight); staff may type a weight (1 to 70000 g).
- **Refused by Sendcloud:** the shipment becomes `voided` with a fixed reason such as "Sendcloud refused the label (HTTP 400 validation_error address)": HTTP status, Sendcloud's error code and the field name, never Sendcloud's own text (it may repeat the customer's address). Fix the cause (usually the address or the shipping option) and create again.
- **No answer from Sendcloud:** the shipment stays `label_pending`. After **10 minutes** staff press **Check again**: we look the parcel up by our own reference. Found = `label_created`. Not found = `voided`, create again. Pressing it earlier only says "not confirmed yet".
- **Void** (cancel the label): only on a Confirmed order and a `label_created` or `problem` label; a reason is required. If Sendcloud refuses, nothing changes. If the order was shipped during the cancel call, the shipment is marked `problem`, the label is cancelled at Sendcloud, and owner and staff get an alert: add the tracking by hand.
- **Print:** the PDF is cached in private storage and served only by `/portal/orders/<number>/label.pdf` to the owner or staff (headers `no-store`, `nosniff`, `Content-Security-Policy: sandbox`). The generic `/portal/media/` route refuses every path under `fulfilment/labels/`, so retention cannot be bypassed. It is not served after the order is final or 30 days after shipping. If Sendcloud cannot be reached, a short error page (502) shows with a way back.
- **Ship with a label** needs no tracking input; the shipment goes to `in_transit` and the customer mail carries the carrier and number. If the carrier's tracking number is in a format we cannot store, the page shows "tracking pending" until the webhook brings a usable one.

**Troubleshooting**

| Symptom | Likely cause | What to do |
|---|---|---|
| Label button not shown | No keys, partly set keys (the check says which), or the Standard method's carrier is not Sendcloud | `manage.py check`; shop settings → Standard → carrier Sendcloud. |
| Label stuck `label_pending` | Sendcloud did not answer | Wait 10 minutes, press **Check again**. If Sendcloud is down, ship with manual tracking instead (void or let the pending label be voided first). |
| "Sendcloud refused the label (HTTP 400 ...)" | Wrong address data, an option code your contract does not offer, weight, sender address | Read the code and field in the reason; check the option code and the sender address id in the panel. |
| "Sendcloud refused ... HTTP 401" | Wrong or revoked keys | Re-copy the keys from the panel, restart, `manage.py check`. |
| Label PDF error page (502) | Sendcloud unreachable, or a carrier that provides only a ZPL label (our PDF check fails) | Try again; or print the label from the Sendcloud panel. |
| Webhook 401 in Sendcloud's log | Signature key mismatch | Panel "Webhook Signature Key" set? Then `SENDCLOUD_WEBHOOK_SECRET` must be the same value. If not set, remove `SENDCLOUD_WEBHOOK_SECRET` so the secret key is used. Restart. |
| Webhook 404 | Sendcloud not configured (some of the four keys empty) | Fill all four, restart. |
| Webhook 429 | More than 10 bad signatures in 10 minutes from that IP | Fix the 401 cause first; the limit lifts after the window. |
| Webhook 400 | Valid signature, unusable body | Open the event in the admin (result `error`, `error_text`) and tell the developer. |
| Alert "Parcel problem" | The carrier reported a problem for the order's parcel (status id mapped to `problem`) | One alert goes to owner and staff, with the order link. Open the order: read the carrier text, contact the carrier or the customer. Replace the parcel by voiding the label (if still allowed) or by retracking by hand. |
| Alert "Label not cancelled" | The hourly tick could not cancel the label of a cancelled / expired / rejected order: Sendcloud refused | The shipment became `problem`. Cancel the label in the Sendcloud panel so it is not billed. |
| Alert "Label cancelled after shipping" | Race: the order was shipped while the label was being cancelled | Add the tracking by hand (retrack). |
| Order never shows in "Carrier delivered" | The carrier's "delivered" id is not 11, or the webhook was not received | Check the event rows in the admin and the status ids (section 5). Staff can always Deliver by hand. |

**Orphan labels.** The `fulfilment_void_orphans` tick cancels labels (`label_created`) of orders that became Cancelled, Expired or Rejected, so they are not billed. It handles at most 10 per run. A label that Sendcloud refuses to cancel becomes `problem` and the owners get one alert (table above).

**Out-of-order and repeated webhooks.** A delivery with the same body is a duplicate (answered 200, nothing changes). Updates are ordered by `carrier_status_change_timestamp` (when the carrier reported it). An older one is stored with result `stale`. A webhook for a voided shipment (for example one left behind after a retrack) is `ignored` with 200. A webhook for a parcel we do not know is `unknown_parcel` with 200.

## 8. Ticks, retention and privacy

The `shop_tick` command starts each task when due (see [paypal.md](paypal.md) section 6); the watchdog alerts the owner if a task stops running.

| Task | Every | Watchdog | What it does |
|---|---|---|---|
| `fulfilment_purge` | daily | 2 days | Deletes label PDFs 30 days after the order shipped, or at once when the order is final or the label is voided. Blanks stored webhook bodies (`raw_body`) after 90 days; the event row stays as the audit trail. |
| `fulfilment_void_orphans` | hourly | 3 hours | Cancels labels of cancelled / expired / rejected orders (at most 10 per run). |

**Privacy.** Sendcloud receives the customer's name, address, phone and email to make the label, so it is a **data processor**. The privacy page must name it (plan-009 task). The webhook body is the only column that can hold personal data, which is why it is blanked after 90 days. Account erasure (`apps/fulfilment/privacy.py`, rank 15):

- is **blocked** (`label_open`) while the customer's order has a live Sendcloud label and is not final. Void the label first, or wait until the order is final;
- deletes the label files, blanks the matching webhook bodies and the staff-typed void reasons (they may name the customer);
- exports the carrier and tracking numbers.

Logs contain ids, codes and carrier names only: never a name, address or tracking number.

## 9. What is NOT confirmed

The live test (M2) must check each of these. The code fails safe where it can.

- **Account age and API version.** The adapter uses API v3. v2 is in maintenance mode and closed to new accounts since 13 April 2026. Whether the shop's account is older is unknown; v3 works for every account.
- **Status ids.** Only the eight ids in section 5 are confirmed. No documentation page lists the others.
- **Webhook signature key.** The documentation says the "Webhook Signature Key" if set, otherwise the integration's secret key, depending on the integration type. Which one our integration type uses must be seen in the panel.
- **Webhook on a bare IP.** Whether Sendcloud accepts `https://173.249.14.4/...` is not known.
- **Weight format.** We send the weight as a string in grams (`"750"`). The documentation shows string and number forms; which is stricter is not known.
- **409 on a repeated reference.** The body of a "shipment with this external reference exists" answer is not documented. The client falls back to a search by external reference.
- **Shipping option codes.** An integer shipping method id is not accepted by v3. The sender address id and option code lookups in section 3 steps 3 and 4 are from the documentation, not tried.
- **Tracking number format.** Not documented (carrier specific). Our rule is `^[A-Z0-9-]{4,40}$` after cleaning; anything else gives "tracking pending".
- **Rate limits.** Not checked; a 429 from Sendcloud is treated as "no answer".
- **ZPL-only carriers.** A label the carrier provides only as ZPL is not a PDF; the PDF check fails and the page shows the error.
- **Time between "cancel" and "cancelled".** A cancel may be queued (202) instead of done (200); we treat both as success.

## 10. Facts and sources

Checked on 2026-12-17 against sendcloud.dev (through context7 and the web). They live here so they are in git.

**Version.** [API version guide](https://sendcloud.dev/docs/getting-started/api-version-guide.md): "API v2 is starting to enter maintenance mode as of April 2026"; new users should use v3. [v2 create-parcel page](https://sendcloud.dev/api/v2/parcels/create-a-parcel-or-parcels.md): accounts created after April 13, 2026 should use v3. No shutdown date is given. Webhooks are identical in v2 and v3 ([migration guidelines](https://sendcloud.dev/docs/getting-started/migration-guidelines-for-api-v3)).

**Base URL and auth.** `https://panel.sendcloud.sc/api/v3`, HTTP Basic (public key : secret key). OAuth2 client credentials exist but are not used.

**Endpoints used**

| Need | Call | Source |
|---|---|---|
| Create and label one parcel (synchronous) | `POST /shipments/announce` | [create-and-announce](https://sendcloud.dev/api/v3/shipments/create-and-announce-a-shipment-synchronously.md) |
| Get a parcel by id | `GET /shipments?ids=<parcel id>` (parcel ids, max 100) | [keep your system in sync](https://sendcloud.dev/docs/shipments/keep-your-system-in-sync) |
| Find by our reference | `GET /shipments?external_reference_id=<ref>&page_size=100` | [retrieve shipments](https://sendcloud.dev/api/v3/shipments/retrieve-shipments.md) |
| Label PDF | `GET /parcels/{parcel id}/documents/label` with `Accept: application/pdf` | [retrieve a parcel document](https://sendcloud.dev/api/v3/parcel-documents/retrieve-a-parcel-document.md) |
| Cancel | `POST /shipments/{shipment id}/cancel` (200 cancelled, 202 queued, 404, 409 rejected) | [cancel a shipment](https://sendcloud.dev/api/v3/shipments/cancel-a-shipment.md) |

Cancel takes the **shipment** id (a string), not the parcel id. We store it (`Shipment.sendcloud_shipment_id`); for older rows the client looks it up with `GET /shipments?ids=` first.

**Create request fields used.** `from_address {sender_address_id}` (required in v3: either the id or a full address) · `to_address {name, address_line_1, house_number?, postal_code, city, country_code, email?, phone_number?}` (required: name, address_line_1, postal_code, city, country_code) · `ship_with {type: "shipping_option_code", properties: {shipping_option_code}}` · `parcels [{weight {value, unit}}]` (1 to 15) · `order_number` · `external_reference_id` (our `Shipment.external_ref`; "should be unique, so retries don't create duplicate labels"). Our order keeps street and number in one line, so the whole line goes in `address_line_1`.

**Create response.** 201 with `data`: `id` (shipment, string), `parcels[]` (`id`, `tracking_number`, `tracking_url`, `status {code, message}`, `documents`), `carrier {code, name}`, `errors[]`, `label_file` (base64, single parcel). A 2xx does **not** mean the carrier accepted it: check `data.errors` and `parcels[].status.code` (`ANNOUNCEMENT_FAILED`; no charge). The client maps both to "rejected". 400: `{"errors": [{status, code, detail, source.pointer}]}`. 409: a shipment with this external reference exists.

**API status.** v3 parcel status is `{code, message}` with codes such as `READY_TO_SEND`, `ANNOUNCING`, `ANNOUNCED`, `CANCELLED`, `ANNOUNCEMENT_FAILED`. There is **no numeric id** in API answers. [GET /parcels/statuses (v3)](https://sendcloud.dev/api/v3/parcel-statuses/retrieve-a-list-of-parcel-statuses.md) returns code and message only. The label default is A6 at 72 dpi.

**Webhook `parcel_status_changed`.** Sources: [v3 page](https://sendcloud.dev/api/v3/webhooks/parcel-status-changed.md), [v2 page](https://sendcloud.dev/api/v2/webhooks/index.md).

- Header `Sendcloud-Signature`: hex HMAC-SHA256 over the **raw** body. Secret: the "Webhook Signature Key" if set, otherwise the integration's secret key.
- Fields: `action` (`parcel_status_changed`) · `timestamp` (Unix ms, when Sendcloud processed it; "don't use it to order updates") · `carrier_status_change_timestamp` (Unix ms or null, when the carrier reported it; use it to find the latest update) · `parcel`: `id` (int), `tracking_number` (string or null), `status {id: int, message}` (no code), `carrier`, `external_reference`, `order_number`, `shipment_uuid`, `tracking_url`, `date_updated`, `is_return`. The payload "may contain more fields than documented".

**Status ids and names.** Confirmed ids come from the cancel page and the [v2 status-list example](https://sendcloud.dev/api/v2/parcel-statuses/retrieve-a-list-of-parcel-statuses.md): 3, 4, 5, 6, 11, 1000, 1002, 2000 (section 5). Names that exist ([tracking statuses, v2, no longer maintained](https://sendcloud.dev/docs/archive/tracking/tracking-statuses.md)): Address invalid; Announced; Announced: not collected; Announcement failed; At customs; At sorting centre; Awaiting customer pickup; Being announced; Being sorted; Cancellation request; Cancelled; Cancelled upstream; Delivered; Delivery address changed; Delivery attempt failed; Delivery date changed; Delivery delayed; Delivery method changed; Driver en route; En route to sorting center; Error collecting; Exception; No label; Not sorted; Parcel en route; Ready to send; Refused by recipient; Returned to sender; Return payment failed; Shipment collected by customer; Shipment picked up by driver; Sorted; Submitting cancellation request; Unable to deliver; Waiting for the return payment.
