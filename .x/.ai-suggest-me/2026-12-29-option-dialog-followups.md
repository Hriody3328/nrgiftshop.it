# Option dialog and browser tests: found, not changed (2026-12-29)

1. **A stale option form can undo a colleague's rename.** A opens "Edit Colour", B renames Rosso to "Rosso scuro",
   A saves something else: the old name comes back without a warning. The product and variant forms have `loaded_at`
   for this; the option form does not. Fix: post the names the form was opened with and raise `ConflictError`
   in `save_option` when they no longer match.
2. **`test_portal_shell.py::test_phone_list_loads_more_while_scrolling[table]` is unstable.** Failed once with
   2060 of 2078 products counted, then passed alone; a separate script on the same page counted 2168 of 2168. The cause was
   not established. The e2e database has over 2000 products by now, so the test takes minutes: clean it or cap the test.
3. The single option operations (`rename`, `add_value`, `rename_value`, `move_value`, value delete) have no UI any more.
