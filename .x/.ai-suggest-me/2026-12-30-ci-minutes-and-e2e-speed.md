# GitHub Actions minutes: nightly e2e ~30 min, CI ~10 min per push

**What:** private repo free tier is 2000 min/month. Nightly (~30-35 min/day = ~1000 min/month)
plus CI (3 jobs, ~20 runner-min per push) can pass the limit with several pushes a day.
Options: run the nightly e2e on 2 shards (pytest-xdist is not safe for e2e: shared DB, seeds),
or only the widths 390 + 1280 at night and the full matrix weekly; cancel-in-progress is already on.

**Why:** a stopped CI at the end of the month blocks a release check.

**Effort:** 30-60 min (workflow only). Check usage in GitHub Settings -> Billing first.
