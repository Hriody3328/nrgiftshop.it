# plan-009 slice A (Home & banners): follow-ups, not done

1. **Lighthouse not run.** Measure mobile `/it/` with a live banner (goal: Perf ≥ 90, CLS 0) and `/portal/banners/` (Perf ≥ 85, A11y ≥ 90) on an idle PC. Effort: 15 min.

2. **The stale e2e seed offer `zz-spring`.**
   - `tests/e2e/offer_seed.py` creates it as "starts in 3 days". The run 3 days ago left it in the e2e DB, so it is active now.
   - Because of that, `test_offer_storefront_ui.py` fails 3 tests (strip at 1280, two "offer ends" tests).
   - Fix: refresh `starts_at` on every seed run, or delete the ZZ offers before seeding. Effort: 20 min.

3. **The dark tone veil is strong.** The cream veil is 0.88–0.95 on the hero and 0.82–0.94 on promos, so a photo is almost washed out with dark text. Show the owner one dark banner and ask whether it should be lighter.
   - If it changes, update `banner_rules.VEILS` too: the readability warning reads the same numbers.
   - Effort: 15 min + owner look.

4. **The readability note.** The editor note "Readability of a new image is checked when you save" is close to noise now, because the veil-aware rule never fires with today's veils. Drop the note, or keep it until the veils are final. Effort: 5 min.

5. **Occasion / recipient links** are not checked against public terms at render; categories are. A retired occasion gives a shop page with an unknown filter. This is accepted in plan review finding 7. Fix it if it ever bites. Effort: 30 min.

6. **`docs/architecture/data-model.md`** still shows `Offer.strip_banner` / `shop_banner` FKs, but plan-010 built image fields on Offer instead. Fix the Offer row. Effort: 5 min.
