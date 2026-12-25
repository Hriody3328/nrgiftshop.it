# plan-012 follow-ups (noted during the slice A build, 2026-12-25)

1. **Late refund mail.** A refund that completes after a Drop (B2) or a second PayPal refund on the same part (B1) sends the customer no mail, because `payments/emails.on_event` suppresses `order_refunded` for every return-part row. Option: suppress only while the return is still `refunding`. Effort: small (one condition + a test).
2. **Send again keeps the owner's PayPal note.** `retry_return_part` uses "NR Gift Shop return <number>" instead of the note typed on the refund page. Store the note on the part (or the return) and reuse it. Effort: small, needs a column (migration).
3. **Stuck settle retry.** A part whose settle keeps failing is retried by reconcile every 5 minutes and alerted only once. Consider a back-off or a counter. Effort: small.
4. **Withdrawn exit** (see 2026-12-25-plan-012-withdrawn-exit.md).
