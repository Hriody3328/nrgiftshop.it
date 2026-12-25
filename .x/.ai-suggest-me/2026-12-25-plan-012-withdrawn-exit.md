# plan-012 follow-up: a "withdrawn" exit for returns

**What:** a separate final status (or close reason) for a return the customer withdraws, with its own customer mail ("Your return request was withdrawn") instead of the "rejected" mail.

**Why:** in v1 a withdrawn request is rejected or closed by the owner, so the customer gets a "not accepted" mail, which reads as a refusal (adversarial review 1, m7).

**Effort:** small: one status or reason code, one mail template, guard graph entry, tests.
