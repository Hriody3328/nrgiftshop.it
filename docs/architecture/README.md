# Architecture

Cross-plan reference. Read these before writing or building any plan.

| File | What |
|---|---|
| [data-model.md](data-model.md) | Every table, by Django app and owning plan, with constraints and ER diagrams |
| [data-flow.md](data-flow.md) | System context, trust rules, and how price, stock, money, notifications, reports and personal data move |
| [process-flows.md](process-flows.md) | 17 business processes step by step (order lifecycle, payments A/B/C, delivery, cancel, purchase, return, offer, coupon, login, review, content, AI chat, job, counter sale) |

Diagrams are Mermaid: they render in VS Code's Markdown preview (with a Mermaid extension) and on GitHub.
When a plan changes a table or a flow, update the matching file here in the same change.
