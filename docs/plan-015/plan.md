# Plan 015 — Go-live (release 1 on 2027-01-01)
Status: **v1.2** (owner answers §9a, 2026-12-28; Review 1, adversarial, written in: 2 blockers, 8 majors, 9 minors; verdict "release-ready on paper after fixes"); needs the owner's answers (§9) · Created: 2026-12-28 · Requirement: owner 2026-12-28 "release deadline next Friday" → **Friday 2027-01-01**
Rules: D0006 (PayPal gate), D0008, D0009, D0010 (VPS layout), D0011, D0014 (no analytics cookies) · BRD 06 · Runbooks: [deploy](../ops/deploy.md), [paypal](../ops/paypal.md), [sendcloud](../ops/sendcloud.md), [google-oauth](../ops/google-oauth.md)

## 1. Goal and acceptance criteria

The shop goes live on **https://nrgiftshop.it** on 2027-01-01 with real data. Nothing in this release may put money at risk. That is why it ships in two stages: the online checkout opens only when PayPal is proven (D0006), never on a date.

| # | Criterion |
|---|---|
| G1 | `https://nrgiftshop.it` and `www` serve the storefront over HTTPS (IT / EN, every published page); the old IP address redirects or answers only for the owner's checks. |
| G2 | The database holds **real data only**: the products, categories, pages, banners and settings the owner approves, real stock, no demo orders, customers, payments, purchases or activity. |
| G3 | The portal works on the domain for the owner and the staff: counter sale (cash / card / bank), stock, purchases, suppliers, returns, Tax Free. Every login is new and strong; no dev password exists on the server. |
| G4 | Backups: the existing encrypted `backup` service (`docker/backup.sh`, restic to the owner's Google Drive through rclone, `compose.prod.yml:138`) runs nightly with the DB and the media, keeps 30 days (BRD 06), and alerts the owner when it fails. **One restore from the off-VPS copy** (`docker/restore.sh`, into an empty scratch DB, media included) is done before G1. `RESTIC_PASSWORD` is kept off the VPS (the owner's password manager). |
| G5 | Monitoring: Sentry EU errors, an outside uptime check, and a Telegram (or email) alert to the owner when `shop_tick` / `watchdog` stop. |
| G6 | Email goes out (SMTP set, SPF / DKIM / DMARC on the domain); `OWNER_ALERT_EMAIL` is the owner's real address. |
| G7 | **Company data and legal pages.**<br>- Shop settings hold `legal_name`, `vat_number` (P.IVA: DPR 633/72 art. 35), the address and the email/PEC (D.Lgs. 70/2003 art. 7; REA if registered). The footer shows the P.IVA only when it is set (`footer.html:46`).<br>- Privacy, cookie, terms, returns and shipping are published in IT and EN. The texts say that online orders are not open yet.<br>- `LEGAL_VERSION` and `CONTACT_PRIVACY_VERSION` (`base.py:303,313`) match the published versions. |
| G8 | The checks are green on the release commit: the static checks, the unit suite (frozen failures only) and e2e (the `gates.md` procedure), plus a smoke test on the server at 360 and 1280 px. |
| G9 | **Stage 2 (online checkout) opens only after** the sandbox run proves one real capture, one decline and one refund, the live `paypal_check` says `ok (live)`, and one real small live payment and its refund succeed. Until then `ORDERS_CHECKOUT_OPEN` stays `False`. |

## 2. Approach: two stages

| Stage | When | What customers can do | Payments |
|---|---|---|---|
| **1: Shop window + store** | **2027-01-01** | Browse the catalogue, offers and pages in IT / EN, contact the shop, sign in with Google (if the keys are ready, §9 Q5), and buy **in the shop** (counter sale) | Counter only: cash, card, bank; the PayPal QR only after Stage 2 |
| **2: Online orders** | the day the G9 proofs pass (target: first week of January) | Order online: PayPal, deposit, pay later, as built in plan-005 / 006 / 008 | PayPal live, via the verified capture gate only |

**Rejected: open the checkout on 2027-01-01 whatever happens.** No real PayPal capture has ever passed in the sandbox (the buyer login was missing, RESUME 2026-12-28). Going live with an unproven payment path breaks the project's first rule (CLAUDE.md §6, D0006). The code also refuses it: `ORDERS_CHECKOUT_OPEN` needs `PAYPAL_MODE=live` and a passing `paypal_check` (`config/settings/prod.py:41`, `apps/payments/checks.py:110`).

**Rejected: keep the current VPS database and delete the demo rows.** The ledger and the activity log are append-only (database triggers), and demo orders hold stock lots and money rows. A partial clean-up would leave half-deleted history. A fresh database plus a reviewed export of the catalogue is safer (§4).

**Not in release 1** (each stays as it is: planned or built, off): plan-027 dynamic roles (2-3 weeks, starts after the release on its own branch), plan-028 separate hosts, plan-026 visitor analytics (D0014: no analytics, so no banner is needed), plan-013 reviews, plan-014 reports, plan-016 AI chat, plan-012 returns slices B / C.

## 3. Work packages

Tracks A-F are mostly owner tasks or server work, so they run side by side. Track C changes code and is checked by the full test procedure.

### A. Owner inputs (blocking; §9 lists them with dates)
Company data, the domain's DNS access, the email account, and the Sentry / UptimeRobot / Telegram / Google / PayPal / Sendcloud accounts and keys, the opening stock, staff names. **Every secret goes straight into the server `.env` over SSH, never through chat** (the owner's rule on PayPal keys applies to all of them).

### B. Server and domain (on the VPS, with the owner's OK for each outward step)
1. **DNS on Tue 29** (owner, at the registrar; first confirm that the domain is registered and that the owner has DNS access).
   - `nrgiftshop.it` and `www` A → `173.249.14.4`.
   - Remove any parking A / **AAAA** records: Let's Encrypt prefers IPv6.
   - Check `dig A`, `dig AAAA` and `dig CAA` against the authoritative NS and 8.8.8.8 before Caddy loads the domain.
   - Caddy asks for the certificate when the site loads, and failed checks count towards the Let's Encrypt limits (5 failures per hostname per hour).
2. Caddy site `nrgift.caddy`:
   - the domain names, `www` → apex;
   - **early, on Tue 29:** a holding `respond "Apertura 1 gennaio" 503` on the domain, so the certificate exists before the 31st and the preview's demo data is never served on the domain;
   - after the cutover, the IP site and the IP `default_sni` (`deploy/edge/Caddyfile:6`) go. With `ALLOWED_HOSTS` set to the domain, the bare IP answers 400, which is accepted.
3. `.env`:
   - `SITE_URL`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`;
   - new random `SECRET_KEY`, `PICKUP_PIN_KEY` and `IP_HASH_SALT`, **generated on the server**. This is safe because the DB is fresh. **Never rotate `IP_HASH_SALT` after launch:** it keys the coupon identity (`apps/marketing/identity.py:43`) and the audit IP hashes. Rotating `PICKUP_PIN_KEY` later breaks the PINs of open pickup orders.
   - a random `ADMIN_URL` (the default is `nr-control/`, `base.py:207`);
   - `DEFAULT_FROM_EMAIL` on the domain (the default is `no-reply@localhost`, `base.py:212`), the account or a verified alias, aligned with SPF / DKIM.
4. The ports are published only on 127.0.0.1 behind Caddy (vps.md: Docker ports bypass ufw). Check it with `ss -tlnp`.
5. Clock and time zone are right (needed by the PayPal webhooks): `timedatectl`.
6. **Email:** Workspace setup and DKIM can take 24-48 h, so they start on Mon 28. DMARC starts at `p=none`. Send a test mail to Gmail and to Outlook.
7. HSTS goes out with one year, includeSubDomains and preload from day 1 (`prod.py:114-116`). No subdomain may be plain HTTP, and the domain is **not** submitted to the preload list.
8. A `robots.txt` that disallows `/portal/`, `/accounts/` and the admin URL (C6).

### C. Code (small, each change checked; branch `release-1` from `main`)
1. **Portal menu placeholders:** Reports, Reviews and AI chat lead to unbuilt pages. Hide them when their plan is not built (one flag per item in `apps/portal/menu.py`, no new page). Pin it with a menu test.
2. **CI config** (`.x/.ai-suggest-me/2026-12-27-ci-red-config.md`): the dummy env values and a dummy `app.caddy`, so that CI runs the tests again before the release.
3. **Italian strings** still missing (Share PDF, Tap again to share, Download PDF / Excel, Sale, Details, mode hints): portal strings are English only (D0012). Only storefront and email strings need IT. Check with `apps/orders/tests/test_i18n.py`.
4. **`.env.example`:** list `PICKUP_PIN_KEY`, `IP_HASH_SALT`, the PayPal keys and the Sendcloud keys. This also fixes the known failure `test_env_example_lists_every_settings_key`. The owner unlocks the file: it is protected from Claude by a deny rule.
   - Also: `docs/user pass.txt` is untracked but **not git-ignored**, so a `git add -A` would commit it. Before any release commit the owner moves it out of the repo, or it is added to `.gitignore`.
5. **Data copy script** (§4, Review 1 B1): keeps the primary keys (no model has natural keys), never inserts rows that the migrations seed, nulls the user FKs or points them at the new owner, then runs the checks of §4. Unit test on an empty test DB with a small export.
6. `robots.txt` (B8) and `noindex` on the portal and login pages.
7. Before the freeze, **if the owner wants it:** a one-off opening-stock import from a spreadsheet through `adjust_stock` (§4). C1 and C3 can be dropped if time runs short; C2, C4, C5 and C6 cannot.
8. **plan-029 package A** (owner 2026-12-28): each selling price change logs its source. Built, no migration.
9. Nothing else. No feature work enters `release-1` after **2026-12-30 18:00** (code freeze); only fixes for a red check.

### D. Data (§4)
Export the approved catalogue from the chosen source DB, then import it into a fresh production DB. The owner then enters the opening stock and creates the real users.

### E. Safety nets
1. **Backups (G4):**
   - switch on the existing `backup` profile; the owner does the rclone Google Drive OAuth once;
   - fix the stale cron path in `compose.prod.yml:10` (`/srv/nr-gift-shop`, and `compose.edge.yml` is missing);
   - alert the owner when the job exits non-zero;
   - restore test from Drive with `restore.sh`, media included.
   - **RPO is 24 hours** for counter sales: the owner accepts it, or a second dump runs at midday (§9 Q7).
   - **Rollback:** `update.sh` runs `docker image prune -f` (`update.sh:30`), so the old image is gone after an update.
     - Tag the release image (`nr-gift-shop-web:release-1`) before every later update.
     - Take a manual dump right before the fresh-DB cutover, and keep the preview DB dump.
     - Restoring a DB after go-live loses every real sale since that dump.
2. **Monitoring:**
   - `SENTRY_DSN` (EU), with the `sentry_before_send` filter that already exists;
   - UptimeRobot on `/healthz` and `/it/`;
   - the `watchdog` alert reaches the owner over Telegram (the bot token, then the owner links at `/portal/telegram/`), or email (needs working SMTP);
   - **one forced test alert** proves it.
3. **Security pass:**
   - `manage.py check --deploy` on the server;
   - the response headers (CSP, HSTS, cookie flags) on the domain;
   - the admin URL is owner-only;
   - all dev logins are gone, the owner's password is strong, and owner 2FA is on if it is ready (BRD 06 "optional").

### F. Release and stage-2 proofs
1. **2026-12-31:** deploy the release commit to the domain, import the data, then do the owner's walkthrough (go / no-go, §6).
2. **2027-01-01:** switch on: tell customers, and keep watch on Sentry and the uptime check.
3. **Stage 2 proofs** (G9), when the sandbox buyer login exists:
   - **Where the sandbox runs:** production refuses sandbox keys (`prod.py:63-65`), so it runs on the dev PC behind a tunnel. The webhook and a phone scanning the QR both need a public HTTPS URL (`.x/.tmp/tunnel/`, RESUME 2026-12-28).
   - sandbox: capture, decline and refund, with the webhooks.
   - **Live keys switch the counter PayPal QR on at once** (`paypal_ready()`, `apps/payments/selectors.py:63`), and no setting hides it. So the keys go in only with the owner present, and the live proof uses the counter QR: a € 1-5 payment and its refund. After that, staff are told the QR may be used.
   - Then one code change sets **both** `ORDERS_CHECKOUT_OPEN = True` and `STOREFRONT_CART_ENABLED = True` (both are code constants, `base.py:299,311`; with only one, `orders.W003` warns), followed by a deploy.
   - The first online orders (A and B) are owner test orders, refunded at once.
   - **Kill switch:** closing the checkout again = the same code change back plus a deploy (about 2-3 min).
   - paypal.md §9 step 7 wrongly says that `ORDERS_CHECKOUT_OPEN` is an env value; fix that text.

## 4. Data and migrations

- **No new migration** in release 1 (§3 C adds none). The production DB is created with `migrate` from empty.
- **What comes over** (default, owner confirms, §9 Q3):
  - categories, occasions, recipients;
  - products, options, variants and their images;
  - published pages and versions;
  - banners;
  - shop settings, shipping methods, CAP zones;
  - suppliers (optional).
- **What does not come over:**
  - orders, payments and ledger rows, customers, carts, coupons used, returns;
  - purchases, stock lots and movements (stock starts from the owner's opening count);
  - activity log, sessions, rate buckets, job runs.
- **Source:** the office PC dev DB holds the owner's latest edits, but also demo stock, coupons, offers, banners and pages (facts 2026-12-28). The owner names the source and checks the list on a page before the import.
- **How the copy works (Review 1 B1):**
  - Keep the primary keys: no model has natural keys, and `Page.draft_image_ids` / `PageVersion.image_ids` are id lists, not FKs (`apps/content/page_models.py:103,166`). The copy runs on the freshly migrated DB.
  - Never insert the rows the migrations seed. ShopSettings pk=1 is updated in place, ShippingMethod is updated by `code`, and the 8 system Pages are updated by `key`, with their pks remapped. The trigger `content_page_guard` refuses a change of key or kind.
  - User FKs with PROTECT (`created_by`, `published_by`) are nulled or set to the new owner.
  - Then:
    - create a `VariantStock` for every variant (`apps/stock/catalogue_hooks.py:15-18`);
    - run `sqlsequencereset`;
    - check that every image id and media path exists;
    - stock `run_checks()` gives 0 problems.
  - **No dev `PageVersion` history:** only the drafts come over, and the owner publishes v1 on production.
  - Only the `media/public` files that the DB references are copied. **Never `media/private`** (demo labels, return photos, receipts).
  - No-go if any of these checks fails.
- **Opening stock (Review 1 M3):**
  - It is entered as **stock adjustments** with the unit cost and the note "opening count" (`apps/stock/services/adjustments.py:72-80`), which also creates FIFO lots with a real cost. Opening purchases are not used: `Purchase.pay_state` defaults to unpaid (`apps/stock/models.py:116`), so they would show as fake supplier debt.
  - Without stock on hand no counter sale is possible. Counting 52+ products with their variants is a real owner task on 30-31 December (§9 Q4), or a one-off spreadsheet import (C7).
- Offers and coupons: only the ones the owner wants live (the demo `christmas-offers` ends 2027-01-06).

## 5. UI (pages, states)

No new pages. Two visible changes:
- the hidden portal menu items (§3 C1);
- the storefront with the checkout closed. The cart behaves as today with `STOREFRONT_CART_ENABLED` (owner choice, §9 Q2): on, the cart shows "online orders open soon" through the existing `sf.checkout_open` branch; off, there are no add buttons.

The existing layouts are checked at 360 / 390 / 768 / 1280 by the e2e suite, plus the server smoke test.

## 6. Timeline (go / no-go on 2026-12-31)

| Day | Claude (with the owner's OK for outward steps) | Owner |
|---|---|---|
| **Mon 28** | This plan and the review (done) | Answer §9; confirm the domain and DNS access; start the Workspace email (DKIM needs 24-48 h), Sentry and UptimeRobot |
| **Tue 29** | C2, C4-C6 (C1, C3 if there is time) with tests; CI green; the data copy dry run; holding 503 page on the domain, certificate issued | **DNS pointed**; company data in shop settings; legal texts final; source DB named; the backup Drive OAuth; the sandbox buyer login (for stage 2) |
| **Wed 30** | Full test procedure on the release commit (`gates.md` method); **code freeze 18:00**; restore test; monitoring on | Approve the export list; staff list |
| **Thu 31** | Fresh production DB, import, DNS live, certificates, smoke test at 360 / 1280; **go / no-go at 18:00** | Opening stock entered; new strong passwords; walkthrough: one counter sale, one purchase, the pages |
| **Fri 1** | Watch Sentry, uptime and logs; fix only what blocks | Announce |
| first week of Jan | Stage 2 proofs, then the checkout opens | PayPal live keys into `.env` (with Claude over SSH) |

**No-go rule:** the release moves to the next day if any of these holds:
- G4 has not passed (no restore test);
- a login is still a dev one;
- the domain has no valid certificate;
- the release commit has a red check;
- **the company data (G7) is not set, or a linked legal page is not published;**
- **a data-copy check (§4) fails;**
- **there is no opening stock.**

A stage-1 release on 2 or 4 January is better than a broken one on the 1st.

## 7. Risks

| Risk | Mitigation |
|---|---|
| DNS or certificate not ready in time | Lower the TTL on Mon 28; Caddy issues the certificate on the first request; the no-go rule. |
| Demo data leaks into production | Fresh DB; export of named apps only; the owner checks the list; a check after the import (0 orders, 0 payments, 0 customers). |
| Owner tasks (stock, texts, keys) late over New Year | The list is given today with dates (§9); stage 1 needs no PayPal or Sendcloud keys. |
| Holiday: no one to fix a problem on 1 January | Code freeze on the 30th; stage 1 has no money path online; rollback = the previous image plus the nightly dump (deploy.md). |
| Opening the checkout too early | It is a code constant plus start-up checks (`prod.py`); stage 2 needs the G9 proofs and the owner's word. |
| Email blocked as spam | SPF / DKIM / DMARC before the 31st; test mail to Gmail and Outlook. |
| A secret pasted into chat | Every key goes into `.env` over SSH, typed by the owner or piped from a file the owner made. |

## 8. Verification

```
# release commit, on the office PC
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports
uv run python manage.py check && uv run python manage.py makemigrations --check --dry-run
uv run --with pytest-xdist pytest apps tests --ignore=tests/e2e -n 6 -p no:randomly -q   # frozen failures only
# e2e: docs/plan-027/gates.md procedure (every file, -m mobile, seeded customer + order): 636 / 636

# on the server
docker compose ... exec web python manage.py check --deploy
docker compose ... exec web python manage.py migrate --check
curl -sI https://nrgiftshop.it/it/  # 200, HSTS, CSP
curl -sI https://www.nrgiftshop.it/  # 301 → apex
# restore test: pg_restore into a scratch DB, migrate --check, row counts equal
# data check after import: 0 orders / payments / customers; products and pages as approved
```

Manual (owner + Claude), at 360 and 1280:
- storefront home, shop, product, offers, every linked page, contact form (mail arrives);
- the portal login, Home, counter sale paid in cash, a purchase, the stock card;
- the staff login (sees no money pages).

## 9. Owner questions (answers needed now; defaults in brackets)

1. **Is the two-stage release OK?** Online orders open only after PayPal is proven. [yes]
2. In stage 1, show the cart with "online orders open soon", or hide the add buttons? [hide them: `STOREFRONT_CART_ENABLED` is already False in prod, so nothing changes]
3. Which data comes over, and from which PC's DB? [office PC dev DB: catalogue, pages, banners, settings; no orders, customers or stock; offers and coupons only the ones you name]
4. Opening stock: who counts it and when (30-31 December), and with what unit cost? Typed in the portal as adjustments, or one spreadsheet that I import? [adjustments; the spreadsheet only if more than about 60 variants]
5. Google sign-in in stage 1? It needs `CUSTOMER_ACCOUNTS_ENABLED=True`, which opens public customer sign-up with no checkout to use it. [later, with stage 2]
6. Email: which account sends (Gmail / Workspace app password)? [Workspace on the domain]
7. Off-VPS backup: the existing encrypted Google Drive backup needs one Google sign-in by you; RPO 24 h, or a second dump at midday? [Drive now; 24 h]
8. Sentry EU and UptimeRobot accounts: you create them and give me the DSN / URL over SSH? [yes]
9. Staff for day 1: names and emails (each gets an invite link). [—]
10. Sendcloud labels on day 1? Not needed in stage 1, because there are no online orders. [later, with stage 2]
11. **Is the domain `nrgiftshop.it` registered, and who has the registrar / DNS login?** [—]
12. Company data: legal name, P.IVA, address, email / PEC, REA. [—]
13. The counter receipt is **not fiscal** (BRD Q30). The cash register (RT) stays the legal record. "Bank transfer" at the counter is booked as paid at once: should staff check the credit first, or should that method be owner-only? [staff check first; a rule in the staff training]
14. Is the GitHub repo public? If so, the admin URL must be random (it is set in `.env` anyway). [—]

## 9a. Owner answers (2026-12-28, interview)
| # | Question | Answer | What it changes |
|---|---|---|---|
| Q11 | Domain and DNS | The domain and its DNS are with the client. **The client changes the records** from Claude's written steps (§9b); Claude checks them with `dig`. No login passes through chat. | Tue 29: §9b goes to the client. |
| Q12 | Company data | **By 2026-12-30.** | Legal drafts get placeholders until then; G7 stays a no-go item. |
| Legal | Who writes the legal pages | **Claude drafts them** in IT and EN (privacy, cookie, terms, returns, shipping), from BRD 10, the plan-026 drafts and the real behaviour of the site, with the company data left as placeholders. The client or their adviser reads and approves them; Claude is not a legal adviser. | New task L1 on Tue 29; published on production by the owner as v1. |
| Q6 | Email | **For now a gmail.com address** (an app password). `DEFAULT_FROM_EMAIL` is that address. A gmail.com sender needs no SPF, DKIM or DMARC of our own. A domain address comes later. | §3 B6 shrinks to: an app password and a test mail. |
| Q4 | Opening stock | **The client enters it on 2026-12-31** (portal adjustments with the unit cost, note "opening count"). If it is not in, the release moves a day (no-go rule stays). | Owner task on Thu 31. |
| Q3 | Data source | **The office PC dev DB**: catalogue, pages (drafts), banners and settings. The owner checks the list before the copy, and demo items are dropped. | C5 reads this DB. |
| Q7 | Backup | **The client's Google Drive** through the existing restic + rclone service. The client signs in once; `RESTIC_PASSWORD` goes into the client's password manager. RPO 24 h. | Tue 29 / Wed 30: the OAuth with the client. |
| Q9 | Users on day 1 | **Only the client as owner.** The client sends the staff list by the 30th and invites staff from the portal. | No staff account is made by Claude. |
| Q13 | Bank transfer at the counter | **Staff check the money first** (a training rule; no code change). | Staff training note. |
| Order after the release | | **Portal design → plan-026 tracking → plan-027 roles.** plan-026 is switched on only after the adviser's OK on its texts. | ROADMAP / tasks. |
| Design before the freeze | | **Storefront and portal**, each change committed with tests, until **Wed 30 18:00**. The owner sends the list. The full test procedure runs again on the 30th. | Adds work to Tue 29 and Wed 30; C1 and C3 are dropped first if time runs short. |
| Q14 | GitHub repo | **Private.** The admin URL is random anyway. | none |
| Q1, Q2, Q5, Q8, Q10 | | Defaults taken: two stages; add buttons hidden; Google sign-in later; Sentry and UptimeRobot accounts by the owner; Sendcloud later. | — |

## 9b. DNS steps for the client (to send on Tue 29)
1. At the registrar of `nrgiftshop.it`, set the TTL to 300 s, if the registrar allows it.
2. Records:
   - `A  @    173.249.14.4`;
   - `A  www  173.249.14.4` (or `CNAME www nrgiftshop.it.`).
3. Delete any parking **A** or **AAAA** record for `@` and `www`; keep the MX records.
4. If a CAA record exists, it must allow `letsencrypt.org`.
5. Tell Claude when the records are saved. Claude checks them with `dig` against the authoritative name server and 8.8.8.8, and only then loads the domain in Caddy.

## 9c. Blocks stage 2 (online orders), found 2026-12-31
The adviser confirms both points first (they were read in secondary sources). Details and links: `.x/.ai-suggest-me/2026-12-31-withdrawal-button-and-shipping-refund.md`.
- **Withdrawal button:** required for online sales since 2026-06-19. The site has none.
- **Refund of standard shipping on a withdrawal:** the return screen does not suggest it.

## 10. Not checked while planning
- Caddy's handling of the domain plus the old IP site at the same time (the deploy.md text is from 2026-12-17).
- The size of the catalogue export with images.
- Whether the registrar allows a low TTL.
- The current content of the published pages in the source DB.
- (Answered by Review 1: `STOREFRONT_CART_ENABLED` is a code constant, False in prod.)
- The demo / Unsplash product photos (`IMAGE_FETCH_ALLOWED_HOSTS`): the owner checks that no product shows an item the shop does not sell.

## Review 1 (architect, adversarial, 2026-12-28)
Verdict: **release-ready on paper after these fixes**; the two-stage approach is sound. On the main question, a closed checkout closes every online money path in stage 1:
- the checkout, quote, coupon and cart are gated;
- the counter PayPal QR needs PayPal keys;
- staff can record only cash, card or bank;
- a fresh DB has no online orders.

The claims below were checked by the main session in the code.

| Id | Finding | Verdict | Where |
|---|---|---|---|
| B1 | An import with natural keys would corrupt content and stock (no natural keys, id-list images, seeded rows, guard trigger, PROTECT user FKs, VariantStock by hook) | accepted | §3 C5, §4 |
| B2 | Company data and legal pages not ready; no no-go rule | accepted | G7, §6 no-go, §9 Q12 |
| M3 | Opening purchases default to unpaid, so they would show as fake supplier debt | accepted | §4, §9 Q4, C7 |
| M4 | Live keys switch the counter QR on at once; no public place for the sandbox | accepted | §3 F3 |
| M5 | The restic → Drive backup already exists; 30 days; stale cron path | accepted | G4, §3 E1, §9 Q7 |
| M6 | Rollback claim false (`image prune`) | accepted | §3 E1 |
| M7 | DNS / certificate timing and Let's Encrypt limits | accepted | §3 B1-B2, §6 |
| M8 | `DEFAULT_FROM_EMAIL`; Workspace and DKIM lead time | accepted | §3 B3, B6 |
| M9 | `docs/user pass.txt` not git-ignored | accepted | §3 C4 |
| M10 | Google sign-in opens public sign-up with no checkout | accepted (default: later) | §9 Q5 |
| m11-m19 | Cart constant; admin URL; salt rotation; IP 400; HSTS; robots / noindex; non-fiscal receipt and bank transfer; droppable C1 / C3 and no-go on data; forced test alert | accepted | §3 B, C, E; §6; §9 Q13-14; §10 |
