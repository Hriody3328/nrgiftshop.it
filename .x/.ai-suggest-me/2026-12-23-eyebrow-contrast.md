# Gold eyebrow text fails colour contrast (storefront)

**What:** the `.eyebrow` labels use `color: var(--gold)` (#b8913a) on white. They appear on home ("Our shop", "Welcome to Florence"), the product page (category · origin) and about. The contrast is 2.93:1, and 12 px text needs 4.5:1. Lighthouse marks this as a failure: accessibility is 95 on `/it/` and on product pages.

**Why:** WCAG AA. It is the only accessibility failure left on those pages.

**Fix:** use a darker gold for text only, such as about #8a6a22 (about 4.9:1 on white), and keep `--gold` for lines and icons. Alternatively, make the eyebrow bolder and bigger. This is a brand colour, so the owner should choose.

**Effort:** 10 minutes, plus one Lighthouse run.
