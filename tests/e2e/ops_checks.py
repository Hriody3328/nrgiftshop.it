"""Shared layout check of the plan-008 order detail: the sticky action bar must not overlap the
portal bottom bar, and must not hide the last content block (phones and tablets)."""

from playwright.sync_api import Page

BARS_JS = """() => {
  const sticky = document.querySelector('.o-sticky');
  if (!sticky) return null;
  window.scrollTo(0, document.documentElement.scrollHeight);
  const rect = (e) => { if (!e) return null; const r = e.getBoundingClientRect();
    return {top: r.top, bottom: r.bottom, height: r.height}; };
  const secs = [...document.querySelectorAll('.o-sec, .o-banner, .o-card-head')]
    .filter((e) => e.getBoundingClientRect().height > 0);
  return {sticky: rect(sticky), bottom: rect(document.querySelector('.p-bottom')),
          content: Math.max(...secs.map((e) => e.getBoundingClientRect().bottom)),
          stickyPos: getComputedStyle(sticky).position};
}"""


def sticky_problems(page: Page) -> list[str]:
    b = page.evaluate(BARS_JS)
    if b is None:  # no sticky bar on this order (nothing to do)
        return []
    out: list[str] = []
    if b["stickyPos"] not in ("fixed", "sticky"):
        return out  # desktop: the bar is part of the flow
    bottom = b["bottom"]
    if bottom and bottom["height"] > 30 and b["sticky"]["bottom"] > bottom["top"] + 0.5:
        out.append(f"sticky bar overlaps the portal bottom bar: {b}")
    if b["content"] > b["sticky"]["top"] + 0.5:
        out.append(f"sticky bar covers the last content block: {b}")
    return out
