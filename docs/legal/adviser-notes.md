# Legal pages: notes for the adviser
_Draft 2026-12-31. The texts are the page starters in `apps/content/starters/` (privacy, cookie, terms, returns, shipping; IT + EN). In the portal: Pages > the page > suggested text. Nothing is published. Claude is not a legal adviser: every text needs a professional check._

## Before publishing
1. Fill in the shop data (Settings > Shop info): legal name, P.IVA, address, email, phone. The `[...]` fields in the texts read them. REA and PEC have no field yet: tell us if they must be shown.
2. Delete the DRAFT note at the top of each text.
3. Publish privacy, cookie, terms, returns and shipping together: they link to each other.
4. The terms open with "Online orders are not open yet". Publish a new version without it on the day the checkout opens.

## Points to decide or check
| # | Point | Why |
|---|---|---|
| 1 | **Withdrawal button (art. 54-bis Consumer Code, D.Lgs. 209/2025), reported in force from 2026-06-19** | The site has no such function. It is needed before online orders open (customer returns, plan-012 slice B). We read secondary sources only; the wording of the article must be checked. |
| 2 | Shipping refund on withdrawal | Art. 56 asks for the standard delivery cost back. The text says so, but the portal suggests it only in some cases (see below). |
| 3 | Refused delivery: keeping shipping costs from the deposit | The shop's rule was "the deposit is kept". The draft says only the shipping costs, and that legal rights stay. Is this allowed? |
| 4 | Perishables and personalised items | Listed as exceptions under art. 59. Is the list right for what the shop really sells? |
| 5 | Return window | [return_window_days] is a shop setting (30 today). It must never go below 14. |
| 6 | Contact form | It has a consent box and the text also names the request as a basis. Which basis is right? |
| 7 | Transfers outside the EEA | Email (Gmail) and Google sign-in; Telegram for staff alerts (order number and total, no address). Contracts under art. 28 GDPR with each supplier. |
| 8 | Retention | Orders 10 years (art. 2220 Civil Code); messages 24 months; server logs 14 days; labels 30 days. |
| 9 | EU ODR platform | Closed on 2025-07-20, so the texts have no link. Does the shop belong to an ADR body? If so it must be named. |
| 10 | Tax Free | Which data and which legal basis apply to the shop's operator. |
| 11 | Newsletter choice | Customers can tick "news and offers by email" in their account; the choice is stored, but the site sends no newsletter yet. The privacy text names consent as the basis. |
| 12 | Fingerprint of discount codes | It stays after the account is deleted, to prevent abuse. Is there a maximum time? |

## Facts taken from the code
Session cookie 12 hours (7 days for customers), CSRF cookie 1 year, language cookie until the browser closes; contact messages deleted after 730 days; labels after 30 days; access log 14 days; coupons keep a salted hash of the email, and a personal coupon also the email itself (deleted with the account); an account cannot be deleted for 30 days after the last delivery, 180 days after a PayPal payment. Visitor analytics (plan-026) is not built, so no text mentions it.

## Sources (read 2026-12-31, search summaries, not the official text)
- [PMI.it on the withdrawal button](https://www.pmi.it/impresa/normativa/496173/pulsante-recesso-online-obbligatorio-ecommerce.html), [Studio Legale MP](https://www.studiolegalemp.info/blog/recesso-online-pulsante-obbligatorio-ecommerce-art-54-bis.html)
- [Art. 59 Consumer Code (Brocardi)](https://www.brocardi.it/codice-del-consumo/parte-iii/titolo-iii/capo-i/sezione-ii/art59.html)
- [MIMIT on the ODR platform](https://www.mimit.gov.it/it/mercato-e-consumatori/tutela-del-consumatore/controversie-di-consumo/odr-risoluzione-dispute-online)
- [Garante cookie guidelines, 10 June 2021](https://www.garanteprivacy.it/home/docweb/-/docweb-display/docweb/9677876)
