---
name: Small UI tweaks: look, don't run suites
description: For small visual fixes, check in the browser (screenshots at phone + desktop) and report; no long test runs or new tests
type: feedback
---
For a small UI / CSS tweak (spacing, sizes, colours, one template's layout), do not write new tests or run long e2e / unit suites. Open the page in a real browser (Playwright screenshots at a phone width and a desktop width, plus a quick measurement if useful), look at it, and tell the user what changed. Keep full test runs for features, data, money, permissions and multi-file logic changes.

**Why:** the user said (2026-12-20) "ei ekta choto kajer jonno eto test lagbe na. eigolo tumi frontend theke dekhe nilei hobe, r amake bollei hobe": a small job does not need so many tests; checking the frontend and telling them is enough.

**How to apply:** small visual fix -> edit -> screenshots / measure -> report. If the change touches shared JS, forms, money or access rules, it is not "small": run the matching tests.
