# Memory index (project-local)

All Claude memory for this project lives in this folder and travels with git. One file per memory; one line per file here.

- [Project facts](facts.md) — conventions, gotchas, decisions learned while working
- [Docs first, no build](docs-first-no-build.md) — finish all docs/plans; build only when the user says so
- [Payment security first](nr-gift-shop-payment-security.md) — no payment bypass; adversarial review on money plans
- [Everything stays in this project](project-local-only.md) — no global paths, no published artifacts
- [Ask as little as possible](feedback-fewer-questions.md) — decide with defaults, keep building; ask only real blockers
- [feedback-pagination.md](feedback-pagination.md): numbered pager on lists; scroll-loading only inside dropdowns
- [feedback-amounts.md](feedback-amounts.md): all amounts English + €, one formatter
- [feedback-font-size.md](feedback-font-size.md) — same font size on every desktop screen, no big-screen scaling
- [vps.md](vps.md) — Contabo VPS: IP, key-only SSH, users, firewall, fail2ban; Docker + edge proxy + NR Gift Shop preview on https://173.249.14.4 (2026-12-17)
- [feedback-spa-navigation.md](feedback-spa-navigation.md) — no browser reload on any click: hx-boost + top bar (D0011), rule for every future page
- [feedback-small-ui-checks.md](feedback-small-ui-checks.md) — small UI tweaks: check in the browser and report; no new tests or long suites
- [feedback-one-branch.md](feedback-one-branch.md) — all work on `main`, no separate branches
- [feedback-password-dialog.md](feedback-password-dialog.md) — big New/Edit forms are pages in the view page's look; only the password opens in the dialog
- [feedback-portal-shop-apart.md](feedback-portal-shop-apart.md) — portal and shop act like two separate projects: no link or redirect between them (2027-01-01)
