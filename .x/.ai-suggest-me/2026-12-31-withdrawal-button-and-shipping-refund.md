# Two consumer-law points to settle before online orders open (found 2026-12-31)

Found while drafting the legal pages. Read from secondary sources, **not** from the official text of the law: the adviser confirms both. Nothing in the code was changed.

## 1. Withdrawal button (art. 54-bis Codice del Consumo, D.Lgs. 209/2025)
- Since **2026-06-19** online shops that sell to consumers must offer a clearly labelled function to withdraw from the contract online, with a confirmation step and an acknowledgement on a durable medium (email).
- The site has none. It matters when online orders open (plan-012 slice B); counter sales are not distance contracts.
- Idea: a "Recedi dal contratto" link on the customer's order page and in the footer (guests: order number + email), one confirm step, an email receipt, a return request in the existing returns module.
- Sources: https://www.pmi.it/impresa/normativa/496173/pulsante-recesso-online-obbligatorio-ecommerce.html · https://www.studiolegalemp.info/blog/recesso-online-pulsante-obbligatorio-ecommerce-art-54-bis.html

## 2. Standard shipping is part of a withdrawal refund
- On a withdrawal the shop refunds what the customer paid, including the **standard** delivery cost (not the extra for express).
- `refund_suggestion` (`apps/orders/return_selectors.py`) offers shipping only for a shop fault with the whole order returned. Staff would be told too low an amount.
- Idea: for reason "changed mind" on a whole online order, suggest min(paid shipping, standard fee).

_2027-01-01: point 2 is built (`_delivery_fee_due` in `apps/orders/return_selectors.py`). Point 1: see `2027-01-01-eu-rules-open-points.md`._
