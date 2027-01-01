# PayPal runbook

_Written 2026-12-16 (plan-006 build) for the owner and the next developer. Plan: [plan-006](../plan-006/plan.md) · decisions: [D0004](../decisions/0004-payments-ledger.md), [D0006](../decisions/0006-paypal-verification-gate.md) · manual test list: `.x/.test/plan-006-sandbox.md`._

Things marked **(check in the dashboard)** were not confirmed in PayPal's documentation when this was written. The PayPal developer dashboard changes its menus now and then.

## 1. What the integration does

The customer pays on our own pages with PayPal buttons (PayPal, card, "Paga in 3 rate"). Our server creates the PayPal order with a fixed amount, the browser only relays the PayPal order id back, and our server captures the money. Money enters the ledger (`orders.Payment`) only after our server has fetched the capture from PayPal itself and checked it: our merchant account, EUR, COMPLETED, the exact amount, the right order. Anything that does not fit is written down **and** flagged for the owner, never silently dropped. Webhooks are a safety net; a reconcile task also finds payments the browser never reported. Refunds start only from the portal (owner).

Where the code lives:

| Path | What |
|---|---|
| `integrations/paypal/` | The only code that talks to PayPal (`client.py` HTTP, `fake.py` for tests, `protocol.py`). |
| `apps/payments/` | Attempts, the gate, refunds, webhooks, reconcile, sweep, JSON views, checks, `paypal_check`. |
| `apps/orders/services/ledger_paypal.py` | The writers for PayPal ledger rows. Only `apps/payments/services/gate.py` calls them. |
| `apps/portal/payments/` | Owner screens: Needs review, order money panel, refund; staff screen: Collect QR. |

## 2. Settings and checks

Set these in the server's `.env` (never in git, never in the portal):

| Setting | Value |
|---|---|
| `PAYPAL_MODE` | `sandbox` or `live` |
| `PAYPAL_CLIENT_ID` | The app's client id (public: it is in the page's SDK URL). |
| `PAYPAL_CLIENT_SECRET` | The app's secret. Server only. |
| `PAYPAL_MERCHANT_ID` | The business account's **Account ID** (the "merchant id"). Captures to any other merchant are refused. |
| `PAYPAL_WEBHOOK_ID` | The id PayPal shows for our registered webhook (section 4). |

**All five or none.** A partial set stops Django at start (`payments.E002`). A mode other than `sandbox` / `live` is `payments.E001`. The fake client outside the test settings is `payments.E003`. The API address is derived from `PAYPAL_MODE`; there is no setting for it.

Go-live gaps (`apps/payments/checks.py`, shown by `orders.E002` when `ORDERS_CHECKOUT_OPEN=True`): keys not set · mode is not `live` · no passing `paypal_check` for exactly the current settings · the `payments_staff_summary` task is not registered. Production (`config/settings/prod.py`) also refuses to start with `ORDERS_CHECKOUT_OPEN=True` unless all five settings are present and `PAYPAL_MODE=live`. The plan-008 gap (`orders.checks._portal_gap`) is separate. The order screens are built now (plan-008 Build A); the gap closes by itself when `apps.portal` and `apps.fulfilment` are installed and the named order routes (orders, order detail, order act, deliveries, counter sale) no longer resolve to a placeholder view. While one still does, `orders.E002` names it.

## 3. Sandbox setup (step by step)

1. Log in at developer.paypal.com (a normal PayPal login works). Switch the dashboard to **Sandbox** **(check in the dashboard)**.
2. **Apps & Credentials** → Sandbox → **Create App** (type: Merchant). Open it. Copy the **Client ID** and **Secret** into `.env` (`PAYPAL_CLIENT_ID`, `PAYPAL_CLIENT_SECRET`) and set `PAYPAL_MODE=sandbox`.
3. **Testing Tools → Sandbox Accounts.** A developer account normally comes with one personal and one business sandbox account. Make sure the **business** account is the one the app is linked to **(check in the dashboard)**.
4. Open the business account (`⋮` → View/Edit Account). Its **Account ID** is the merchant id: put it in `PAYPAL_MERCHANT_ID`. If the page shows no Account ID, log in to sandbox.paypal.com with the business account and read it under Account Settings → Business information **(check in the dashboard)**. `paypal_check` proves the value is right (section 5).
5. Keep the **personal** account's email and password at hand: it is the buyer in the manual run.
6. Card tests: use a sandbox card from the dashboard (**Testing Tools → Credit Card Generator**) or PayPal's test card numbers **(check in the dashboard)**. For declines, use the PayPal testing guide's negative-testing values **(check in the dashboard)**; the manual list asks for one decline.
7. Register the webhook (section 4), put its id in `PAYPAL_WEBHOOK_ID`, restart the server, run `paypal_check` (section 5).
8. Run the manual list `.x/.test/plan-006-sandbox.md`.

Dev PC: `ORDERS_CHECKOUT_DEV_PREVIEW=True` in the dev settings opens the checkout locally; the production flag `ORDERS_CHECKOUT_OPEN` stays False.

## 4. Webhook registration

- **URL:** `https://<domain>/payments/paypal/webhook/` (HTTPS on port 443; PayPal retries a failing listener up to 25 times over 3 days).
- **Event types** (exactly these ten; `paypal_check` fails if one is missing):
  `PAYMENT.CAPTURE.COMPLETED`, `PAYMENT.CAPTURE.PENDING`, `PAYMENT.CAPTURE.DENIED`, `PAYMENT.CAPTURE.REFUNDED`, `PAYMENT.CAPTURE.REVERSED`, `PAYMENT.REFUND.PENDING`, `PAYMENT.REFUND.FAILED`, `CUSTOMER.DISPUTE.CREATED`, `CUSTOMER.DISPUTE.UPDATED`, `CUSTOMER.DISPUTE.RESOLVED`.
- Register it in the dashboard: **Apps & Credentials** → your app → **Webhooks** → **Add Webhook** (or the Webhooks Management API). PayPal then shows a **Webhook ID**: copy it to `PAYPAL_WEBHOOK_ID` in `.env`. One id per URL; the sandbox and live ids differ.
- Wrong id = every webhook fails the signature check (and after 5 failures per hour the owner gets an alert).

**Dev PC (no public address).** Webhooks are optional in dev: reconcile (every 5 min) and the daily sweep cover every money path. To test webhooks anyway:

1. Start the dev server on port 8000.
2. Start a tunnel, for example `cloudflared tunnel --url http://localhost:8000`. It prints an `https://<random>.trycloudflare.com` address.
3. Add that host to `ALLOWED_HOSTS` / CSRF trusted origins for the run if the dev settings do not already allow it. Through the tunnel you see the shop; the portal stays on `http://portal.localhost:8000`. To scan a pay QR code with a phone, also set `SITE_URL` to the tunnel address for that run.
4. Register a **sandbox** webhook with `https://<random>.trycloudflare.com/payments/paypal/webhook/` and the ten events. Put its id in `.env`.
5. The address changes every time the tunnel restarts: edit the webhook URL in the dashboard (the webhook id stays) and re-run `paypal_check`.

You can resend a past event from the dashboard (**Webhooks → Events / Webhooks Events** **(check in the dashboard)**): our server must not record anything twice.

## 5. `manage.py paypal_check`

```
.venv/Scripts/python manage.py paypal_check        # on the server: docker compose exec web python manage.py paypal_check
```

What it does, in order:

1. Needs all five settings and a valid mode, else it fails at once.
2. Gets an OAuth token and fetches **our webhook record** by `PAYPAL_WEBHOOK_ID`. Fails if the id differs, the URL does not end with `/payments/paypal/webhook/`, or any of the ten event types is missing (the message lists them).
3. Creates **one € 1.00 order that is never approved or captured** (it expires at PayPal) and compares its payee merchant id with `PAYPAL_MERCHANT_ID`. This is the only proof that the merchant id is right.

Output: `paypal_check ok (<mode>): token, webhook and merchant id ok` and exit code 0, or `CommandError: paypal_check FAILED (<mode>): <reason>` and exit code 1. Every run writes a `PayPalCheck` row (mode, a hash of the client id and of the merchant id, webhook id, ok, detail). No secret is stored or printed.

**Run it again after every key change** (client id, secret, merchant id, webhook id, mode). The go-live check accepts only the **newest** run made for exactly the current settings, so after a change, or after a newer failed run, the gap "no passing paypal_check" is back and the checkout cannot be opened.

## 6. Ticks (`apps/payments/tasks.py`)

The `shop_tick` command runs every minute (`docker/compose.prod.yml`) and starts each task when it is due. If a task has not run for its `max_age`, the core watchdog alerts the owner.

| Task | Every | Watchdog | What it does |
|---|---|---|---|
| `payments_webhooks` | 1 min | 30 min | Processes stored webhook events (always re-fetching from PayPal). Retries with back-off 1, 5, 15, 60, 180 min; after 8 tries the event is `failed` and the owner is alerted. |
| `payments_reconcile` | 5 min | 30 min | Settles attempts and refunds that are not final: a payment the customer approved but the browser never finished is captured (same request id); stale `created` attempts expire; a `capturing` attempt older than 30 min is closed (or flagged when we cannot verify it); `pending` over 24 h is flagged; pending refunds are finished. It also re-checks closed attempts of the last 72 h once per run, which finds a capture made outside our server. Max 60 s, 20 items per kind per run. |
| `payments_sweep` | daily | 2 days | For each PayPal payment on an open order (or Delivered / Partially returned in the last 180 days): asks PayPal for its status; if PayPal shows a refund or reversal the ledger lacks, flags the order (`paypal_mismatch`) and alerts. It never writes money. |
| `payments_purge` | daily | 2 days | Blanks stored webhook bodies and headers older than 90 days (no payer data is kept). |
| `payments_staff_summary` | daily | 2 days | Sends the owner the cash / card / bank payments each staff member recorded (fraud control; a go-live requirement). |

## 7. Owner playbook: alerts and the Needs review list

Alerts arrive on Telegram, or by email when Telegram fails. The **Needs review** list is in the portal at **Payments → Needs review** (`/portal/payments/review/`). Each flagged order shows its reasons in words. A flagged order cannot be shipped, marked ready or delivered, and does not expire.

The order's money panel is `/portal/payments/orders/<number>/`. There you can **Clear** the flag (type a reason; clearing writes no money), **Classify** a dashboard refund, **Refund** through PayPal, and **Refund did not happen**. Always open the PayPal dashboard first (Activity → search by the PayPal id shown in the panel).

Rule of thumb: the system never refunds by itself. Money that arrived in the wrong place stays until you decide.

| Alert / reason (as shown) | What happened | Check in PayPal | What to do in the portal |
|---|---|---|---|
| **PayPal capture for another merchant** | A capture we looked up was made to a different merchant account. Nothing recorded. | Is `PAYPAL_MERCHANT_ID` right? Was the live/sandbox mode mixed up? | Nothing in the portal. Fix the settings if wrong and run `paypal_check`. If a customer paid a different account, that is not our money. |
| **PayPal capture without an order** (orphan) | PayPal money matches no attempt of ours. Nothing recorded. | Find the capture id from the alert. Who paid, which amount, what does the note say? | If it is a customer's payment, refund it **in the PayPal dashboard** (or contact the customer). Then check the order, if any, by hand. |
| **PayPal capture in a foreign currency** (`foreign_currency_capture`) | COMPLETED but not EUR. Nothing recorded, order flagged, attempt needs owner. | Capture currency and amount. | Refund it in the PayPal dashboard, ask the customer to pay again, then **Clear** (no money). |
| **PayPal payment does not fit the order**: *amount differs* / *order reference differs* / *attempt is declined / voided / expired / failed* / *attempt already paid* / *order not payable* / *overpaid* | Real money was captured, written to the ledger, and the order flagged first (so it was not auto-confirmed). | The capture amount and time against the order. | Decide: keep it (the order total is covered or a balance remains: **Clear**), or give it back (**Refund**, reason `correction` if overpaid, `late` if the order is Expired / Rejected / Cancelled). |
| **The order expired while it held money** (`expired_with_money`) | Money arrived and the order expired anyway. | The payment and order status. | Refund with reason `late` (amount is pre-filled), or re-create the order by hand if the customer still wants it, then **Clear**. |
| **A late PayPal payment is still pending** (`late_capture_pending`) | A capture is PENDING after its attempt closed. | The capture status. | Wait. When it completes it is recorded and flagged; then decide as above. |
| **A PayPal payment has been pending too long** (`payment_pending_long`) | Pending over 24 h. | Why PayPal holds it (eCheck, review). | Do not ship. Wait for PayPal, or ask the customer. **Clear** only when the payment is recorded or gone. |
| **A payment could not be verified with PayPal** (`payment_unverified`) | We could not read the capture for over 30 min (PayPal outage?). The customer may have paid. | Activity: is there a COMPLETED payment for this order? | If yes and it is recorded, **Clear**. If yes but not recorded, wait one more reconcile run (it will record and flag it). If no payment exists, **Clear** and let the customer try again. |
| **PayPal payment attempt stuck** (alert only) | An attempt sat in "capturing" for 30 min and PayPal shows no capture; it was closed. | Whether the customer really paid. | Usually nothing. If the customer says they paid, look in PayPal: a late capture is recorded by reconcile. |
| **A refund was made in the PayPal dashboard** (`dashboard_refund`) | Someone refunded in PayPal. The refund row is in the ledger, with **no credit** yet, so the balance looks open again. | The refund and why it was made. | Under "Refunds made in the PayPal dashboard", type the reason and press **Classify**: this adds the matching credit once (the order's balance does not re-open). Then **Clear**. Prefer refunding from the portal. |
| **PayPal refund does not fit the order**: *more than the capture* / *more than was paid* / *refund while the order is not cancelling* / *refund seen twice* | A refund was written but does not fit the order's state. | The refund and the order. | Check the amounts, then **Clear**. Correct a wrong credit through the owner tools of plan-005, not by editing rows. |
| **A refund appeared after a failed one** (`refund_after_failed`) | We marked a refund failed, but PayPal did refund. | PayPal Activity. | It is recorded and flagged. Check the totals, then **Clear**. |
| **PayPal refund failed** (alert) | PayPal refused or failed the refund. Nothing was refunded. | The reason PayPal gave (balance too low, capture too old). | Fix the cause and **Refund** again, or refund in the PayPal dashboard and **Classify**. |
| **PayPal refund outcome unknown** + banner "A refund may or may not have happened" | Our refund call got no answer and the safe repeat window passed. | **The PayPal dashboard: was the refund made?** | If **yes**: the webhook (or the next check) normally records it; wait, or use **Classify** if it appears as a dashboard refund. If **no**: press **Refund did not happen** on that attempt; its amount is free again and you may refund once more. Never refund again before checking. |
| **PayPal refund pending for over a day** (`refund_pending_long`) | PayPal still shows the refund as pending. | The refund status (the customer's bank). | Wait. It finishes by itself, or press nothing. **Clear** when done. |
| **PayPal reversal / chargeback** and **PayPal reversal needs your check** (`paypal_reversal_unverified`) | PayPal took money back. A reversal row is written (or, if we could not verify it, only the flag), the balance goes up, delivery is blocked, the customer loses Verified. | Disputes → the case. | Do not ship. Answer the dispute in PayPal with proof. When settled, **Clear**. If you lost, the order stays unpaid: contact the customer or cancel. |
| **PayPal dispute** / **dispute resolved** | A customer opened or closed a dispute. No money row. | The case and outcome. | Answer the case in PayPal. If you won, money may come back: the system does **not** add it automatically (R7); check the order's balance and ask the developer before **Clear** if it looks wrong. |
| **PayPal and our records disagree** (`paypal_mismatch`) | The daily sweep saw a refund or reversal at PayPal that the ledger lacks. | The capture's history in PayPal. | Decide whether the webhook was lost: usually a refund (use **Classify** once it appears) or a reversal (do not ship). **Clear** after checking. |
| **PayPal webhook event failed** | An event failed 8 times. | The event id in the alert, in the dashboard's webhook events. | Resend the event from the dashboard. If the same event fails again, report it to the developer with the event id. |
| **PayPal webhook signature failures** | More than 5 bad signatures in an hour. | Is `PAYPAL_WEBHOOK_ID` right? Is someone probing the URL? | Re-run `paypal_check`. If the id is right and failures continue, ignore (our server refuses them) or tell the developer. |
| **A credit was capped at the amount due** (`credit_capped`) | A refund credit would have gone above what the order is worth, so it was cut. | Order total and credits. | Check the figures, then **Clear**. |
| **PayPal refund without a capture** / **reversal for an unknown capture** / **dispute for an unknown payment** | PayPal sent an event we cannot match to our payments. Nothing recorded. | The ids in the alert. | Look it up in PayPal. If it concerns another system on the same business account, ignore. |
| **The order could not be expired** (`expiry_failed`) | A technical error while expiring. | — | Tell the developer; the order stays flagged. |
| **PayPal money arrived after the counter sale's time was over** (`store_paid_late`) | A counter QR was paid more than 10 minutes after its hold ended. The money is recorded; the sale is still open and the goods are **not** marked as given. | The capture time. | Ask the shop: does the customer want the goods, or did they leave? Goods given or to be given: **Clear** (the sale completes: Delivered, stock sold). Otherwise **Cancel order** on the order page, then **Refund** in the money panel. |
| **A paid counter sale could not be completed** (`store_completion_failed`) | The money is recorded, but the sale could not be delivered (for example the stock figures no longer allow it). | The capture matches the order total. | Check the stock of the items. Fix the cause, then **Clear** (the sale completes). If the goods cannot be given: **Cancel order**, then **Refund**. |

On a counter sale that is already **Expired** or **Cancelled** and holds money, **Clear** is refused: refund it first (reason `late`).

## 8. Key rotation

Do this if the secret may have leaked, when staff who knew it leave, and once a year.

1. In the PayPal dashboard open the app → add a **new secret** (the old one keeps working) **(check in the dashboard)**.
2. Put the new value in `.env` (`PAYPAL_CLIENT_SECRET`; the client id changes only if you create a new app, then also the webhook, section 4).
3. Restart the web and tick containers (`docker compose up -d`). The OAuth token is kept in process memory only, so a restart drops it.
4. Run `paypal_check` and wait for `ok`.
5. Make a test payment in sandbox or a € 1.00 live payment and refund it.
6. Only then delete the old secret in the dashboard.

If the webhook id or merchant id changes: update `.env`, restart, run `paypal_check`. Between a key change and a passing `paypal_check` the checkout must stay closed (`ORDERS_CHECKOUT_OPEN` is refused at start while the check does not pass).

## 9. Sandbox → live

1. Finish the manual sandbox run (`.x/.test/plan-006-sandbox.md`) with every box ticked and the open assumptions (section 11) resolved.
2. In the PayPal dashboard switch to **Live**: **Apps & Credentials → Live → Create App** (needs the shop's verified PayPal Business account, Italy). Copy the live client id and secret.
3. Find the live **Account ID** of the Business account (Account Settings → Business information) **(check in the dashboard)**.
4. Register a **live webhook** at `https://nrgiftshop.it/payments/paypal/webhook/` with the ten events; copy its id.
5. Edit the **production** `.env`: `PAYPAL_MODE=live`, the four new values (client id, secret, merchant id, webhook id). Never copy sandbox values.
6. Restart, then run `paypal_check` on the server. It must say `ok (live)`. It creates one uncaptured € 1.00 order; nothing is charged.
7. Set `ORDERS_CHECKOUT_OPEN=True` only after all go-live gaps are gone (this also needs the plan-008 order screens, now built, and the staff-money summary task). Django refuses to start while a gap remains. Production refuses `PAYPAL_MODE=sandbox` at start even while checkout is closed (the pay page and the QR collect screen still serve existing orders); sandbox runs only on a dev machine (sections 3-4).
8. Make one real small payment (a cheap product) and refund it from the portal. Check the ledger, the emails and the PayPal fee/net in the money panel.

## 10. Production notes

- **CSP and COOP are relaxed on exactly two pages:** the A/B done page (`/<lang>/checkout/done/<number>/`, only while buttons are shown) and the pay page (`/<lang>/order/<number>/pay/`). Their policy is the normal one plus `*.paypal.com` and `*.paypalobjects.com` in `script-src`, `connect-src`, `frame-src`, `child-src`, `img-src` and `style-src`, with a nonce; `frame-ancestors 'none'` and `object-src 'none'` stay. They also send `Cross-Origin-Opener-Policy: same-origin-allow-popups` (PayPal's popup needs it). The order tracking page (address, pickup PIN) never loads PayPal's script and keeps the strict policy. If the reverse proxy (Caddy) adds its own CSP or COOP header, it must not override these two pages.
- **The webhook endpoint must be reachable over HTTPS** from PayPal: no login, no IP allow-list, no redirect from http. It is outside the language prefix (`/payments/paypal/webhook/`) and CSRF-exempt; the signature is the authentication.
- **Gunicorn budget:** 3 sync workers, 30 s timeout. One capture request makes one PayPal call of at most 15 s (connect 3 s, read 12 s) plus the verifying GET, so stay under about 25 s. All retries run in the tick tasks, never inside a web request. A slow PayPal can tie up workers: watch `/healthz` and the alerts.
- **Server clock** must be right (webhooks outside ±5 minutes are refused).
- **Logs** never hold payer email, name or address; PayPal's `debug_id` is kept for support tickets.
- **Backups** include the ledger; PayPal rows are append-only (database triggers).

## 11. Open PayPal assumptions (confirm in the sandbox)

Each is marked `PAYPAL-ASSUMPTION` in the code. Until confirmed, the code is written to fail safe. Record the result in `.x/.test/plan-006-sandbox.md`.

| Where | Assumption | Confirm |
|---|---|---|
| `integrations/paypal/client.py:55` | The 422 issues in `DECLINE_ISSUES` are definite declines (no money moved, a new try is fine). | Make a declined card payment: the issue name is in the set, and nothing was captured. Note any other issue name that appears. |
| `integrations/paypal/client.py:70` | PayPal accepts BCP-47 locales such as `it-IT` / `en-US` in the order's experience context. | Create an order from an Italian and an English page: no error, PayPal page language is right. |
| `integrations/paypal/client.py:286` | The capture call takes no body (PayPal accepts an empty body with a JSON content type). | A capture succeeds. |
| `integrations/paypal/client.py:312` | `note_to_payer` allows 255 characters. | Refund with a long note. PayPal's field limit was not re-checked. |
| `integrations/paypal/protocol.py:194` | A refund's `links[rel=up]` points at the capture on `api(-m)[.sandbox].paypal.com`. | Read a real refund's links in the sandbox; the strict capture-id parse must find the capture. |
| `integrations/paypal/protocol.py:320` | **A7:** `GET /v2/payments/refunds/{id}` returns the `custom_id` we sent. | After a portal refund, the stored refund has our `custom_id` (the request id). Needed to match a webhook that arrives before our own answer. |
| `apps/payments/services/gate.py:332` | `GET /v2/payments/captures/{id}` carries `supplementary_data.related_ids.order_id`. | Read a real capture: the PayPal order id is there. If not, orphan handling and the attempt lookup need a different link. |
| `apps/payments/services/refunds.py:42` | **A8:** PayPal replays the stored answer for a repeated `PayPal-Request-Id` for at least `PAYPAL_REFUND_IDEMPOTENCY_WINDOW` (code: **1 hour**). | PayPal's migration guide says the v2 default retention is **6 hours** (72 h by agreement), which agrees with the 1 h we use (safe side). Confirm in the sandbox that a repeated refund call with the same id inside the window returns the first refund and does not refund twice. |
| `apps/payments/services/refunds.py:54` | The refund 4xx issues in `DEFINITE_REFUSAL_ISSUES` mean "refused before refunding". | Trigger a refund above the refundable amount and a refund of a fully refunded capture; note the issue names. |
| `apps/payments/services/webhooks.py:438` | A refund-shaped event whose resource cannot be fetched as a refund is treated as not retrievable (R6). | Replay a `PAYMENT.CAPTURE.REVERSED` event: record how the resource looks (id, `links`, parent). |

Also open from the plan: the exact shape of `PAYMENT.CAPTURE.REVERSED` and the dispute events (save real ones as fixtures in `tests/fixtures/paypal/`), and whether PayPal sends any "reinstated" event after a won dispute (R7: none is booked automatically until the shape is known).

PayPal facts confirmed from the PayPal developer documentation on 2026-12-16: the OAuth call is `POST /v1/oauth2/token` with the client id and secret; the Apps & Credentials page holds client id and secret; sandbox accounts are under Testing Tools → Sandbox Accounts (one personal and one business by default); webhooks are subscribed per URL, get a Webhook ID, need HTTPS on 443, and are retried up to 25 times over 3 days; `PayPal-Request-Id` is kept 6 hours by default in v2; a refund's `description` is `note_to_payer` in v2, and the parent capture is the `links[rel=up]` link.

## 12. PayPal QR at the counter (plan-024)

The portal counter sale has a fourth way to pay, **PayPal QR**. It is offered only when PayPal is fully configured (client id, secret and merchant id). PayPal charges its usual fee on these sales.

### What staff do and see

1. Pick the items, choose **PayPal QR**, press **Show PayPal QR**. The items are held (not sold) for 15 minutes.
2. The customer scans the QR with their own phone and pays. Their page shows only the logo, order number and amount.
3. The till turns green by itself: **Paid. Give the goods.** Do not give the goods before that. A "paid" screen on the customer's phone is not proof.

| The till shows | Meaning | What to do |
|---|---|---|
| Waiting for payment, Valid until hh:mm | Not paid yet | Wait. **Check payment** asks PayPal now. |
| QR already shown | The page was opened again, or another tab or till made a new QR | The old QR may still work. **New QR** makes a new one and stops the old one (15 more minutes, at most 60 minutes after the sale). |
| PayPal is checking the payment (amber) | Money may be on its way | Do not give the goods and do not take other money. Wait. |
| Time is over / Sale cancelled | Nothing was paid; the items are back in stock | **Start again with the same items** if the customer still wants them. |
| The owner must check this sale (red) | See section 7 | Do not give the goods. Call the owner. |

- **Pay another way** finishes the same sale with cash, card terminal or bank transfer (same number, same prices). The QR stops working.
- **Cancel sale** frees the items. Neither is possible while PayPal is checking a payment. A sale the owner must check can be cancelled by the owner only.
- **No customer mail:** a counter sale sends no payment or refund mail to the customer. When you refund one, tell the customer yourself.
- The counter page lists **PayPal sales**: waiting ones, ones the owner must check, and ones paid in the last 30 minutes ("Were the goods given?").
- While your own sale is waiting, a new sale asks you to confirm **This is another customer**.
- The phone must be able to reach the shop's public HTTPS address: a QR made on `localhost` cannot be opened by a phone.
