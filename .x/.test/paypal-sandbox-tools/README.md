# PayPal sandbox scripts (dev PC only)

Used for the run in `../plan-006-sandbox-results.md`. They create orders in the local dev DB and use the PayPal **sandbox** only.
Kept as they ran: throwaway scripts, not project code.

1. `.env` needs the sandbox `PAYPAL_*` keys; `manage.py paypal_check` must say ok. Playwright needs its Chromium.
2. The scripts use the paths of `.x/.tmp/sandbox/`: `mkdir -p .x/.tmp/sandbox/shots .x/.tmp/tunnel`, copy the `.py` files
   there (`webhook_proxy.py` goes to `.x/.tmp/tunnel/`), run them from the project root.
3. Server: `EMAIL_HOST= .venv/Scripts/python manage.py runserver 8010 --noreload`.
4. `h.py` is the harness; it creates or switches on two `pp-sandbox-*` test users with a random password on every run.
   Switch them off again (`is_active=False`) when done. `s1`..`s11` are the scenarios; `s4`, `s5` and `s7` read files that
   earlier scenarios write.
5. Webhooks only: run `webhook_proxy.py` (8099 to 8010, only the webhook path), then a cloudflared quick tunnel to 8099 with its
   log in `.x/.tmp/sandbox/tunnel.log`, then `hook.py`. It **changes the webhook URL of the sandbox app**. Close the tunnel after.
6. Popup login test (still open): put the sandbox Personal login in `.x/.tmp/sandbox/buyer.txt` (`EMAIL=`, `PASSWORD=`).
   Never commit that file.
