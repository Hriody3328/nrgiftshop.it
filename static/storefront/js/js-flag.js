/* Loaded in <head> without `defer`, so `html.js` is set before the first paint.
 * Layout rules keyed on `html.js` / `html:not(.js)` (the shop filter sheet on phones, .js-only,
 * .nojs-only) then never flip after the page is drawn, which would be a large layout shift.
 * The CSP allows no inline script, so this one line lives in its own file. */
document.documentElement.classList.add("js");
