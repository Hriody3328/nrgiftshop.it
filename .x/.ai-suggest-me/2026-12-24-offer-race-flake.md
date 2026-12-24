# Flaky under xdist: marketing offer race test (found 2026-12-24, office PC)

`apps/marketing/tests/test_offer_races.py::test_two_creates_for_the_same_variant_and_window_only_one_wins`
fails sometimes in the full parallel run (`pytest apps -n 6`) and passes alone (3/3 runs, 8 passed).
Timing-dependent two-thread test (plan-010). Suggest: a barrier / explicit lock wait in the test instead of
sleep timing, or mark it to run in its own xdist group. Not caused by plan-022.
