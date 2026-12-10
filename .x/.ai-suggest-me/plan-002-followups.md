# plan-002 follow-ups (not asked for; decide later)
- History shows the actor as a role label ("Owner") instead of the user name (tables.actor_label uses role.capitalize()).
- Moving (reordering) option values stays open to staff; only renaming a value used by a priced variant is owner-only. Make move owner-only too if wanted.
- Messages built from f-strings (TooManyIdsError, "at most N photos") are not translated.
- Owner-generated variants copy the default's price and are active when the default is active; duplicate copies image files. Confirm with the owner.
- Lighthouse /portal/products/ scored 0.83 once on the DEBUG dev server (gate 0.85): re-check with 3 runs in CI on a production-like server.
- The Playwright MCP browser (chromium-1255) is not installed on this PC; UI checks used system Chrome via Python Playwright (`--browser-channel chrome`).
- plan-003: demo card buttons .pc-fav 36px / .pc-add 34-38px are below 44px.
- Local dev DB holds 52 demo products with placeholder images plus an owner and a staff test user (credentials are NOT stored in the repo).
- portal.css has layered sidebar overrides (dense desktop, v2, v3); consolidate into one sidebar.css when the portal is next touched.
