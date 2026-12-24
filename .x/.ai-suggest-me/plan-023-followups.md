# plan-023 (Tax Free) follow-ups, not done in the 2026-12-25 review fix round

- **Staff 7-day limit is a raw 403** (reviewer nit 15). A staff member who opens an old counter sale sees no add form (the card says "only the owner"), but a crafted POST answers a bare 403. A message + 303 like the other refusals would be friendlier. Effort: small.
- **Redundant FK index** (reviewer nit 14): `ord_taxfree_order` (order, id) and the FK's own index overlap. Drop one in a later migration. Effort: small, migration.
- **`TAX_FREE_OTHER` is defined twice** (orders models + shop settings) on purpose, so shop never imports orders. A test that the two are equal would stop them drifting. Effort: tiny.
- **Orders list "Cash · this month" tile keeps `tf=1`** when the Tax Free filter is on (ui-verifier). Decide whether summary tiles should drop the TF filter. Effort: small.
- **Settings Users tab partly off-screen at 360 px** (ui-verifier; not plan-023). Check the settings tab strip scrolls or wraps on phones. Effort: small, CSS.
- **Review uses the current minimum**: after the owner raises `tax_free_min`, a later ledger change on an older sale can flag it although it met the rule on the sale day. Store the minimum on the record at add time if this matters. Effort: small, migration.
