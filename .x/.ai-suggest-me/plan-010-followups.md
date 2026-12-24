# plan-010 follow-ups (2026-12-23)

## 1. Price-reduction law (Omnibus / Codice del Consumo art. 17-bis)
- What: when a reduced price is shown, Italian law asks that the "previous price" is the lowest price applied in the 30 days before the reduction. plan-010 strikes the variant's normal price.
- Why: legal exposure for "−20 %" badges if the normal price was raised shortly before the offer.
- Effort: small to medium (price history per variant exists in the product history log; a "lowest 30-day price" selector + use it as the struck price). Owner to check with the accountant first.

## 2. Bulk "add to an offer" from the products table (BRD 04 §6.1)
- What: select many products in the portal products table -> "Add to an offer" (pick an existing scheduled / active offer or start a new one).
- Why: BRD asks for it; plan-010 ships the offer form with product search and "add a whole category" only.
- Effort: medium (a bulk action like "Change prices" that opens the offer form with the lines pre-filled).

## 3. Offer price in the portal product Site-view preview (BRD 04 §6.2)
- What: the product preview card shows the offer badge / struck price while an offer is active.
- Effort: small if the preview renders through `shop_cards`.
