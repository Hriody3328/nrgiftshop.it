/* The back arrow goes back to the page the person came from (owner 2026-12-22).
 *
 * Portal pages change in place (D0011) and the browser's own back button already works, but the
 * ← arrow in a page header (a.p-back) was a fixed link to the page's parent: supplier → a purchase
 * → ← opened the purchase list, not the supplier. This file keeps, per browser tab
 * (sessionStorage), the trail of portal pages that led to the page shown now, and points every back
 * arrow (and every link marked data-back, like a form's Cancel) at the last one. The link the
 * server wrote stays the fallback: a page opened directly, in a new tab or after a login goes to its
 * parent as before.
 *
 * Rules:
 *  - a link, a menu item or a form's answer that shows another page puts the page left on the trail;
 *  - a page left by sending its form (new purchase, pay, refund, edit ...) is done: it is never a
 *    place to go back to, and when the answer is the page that opened the form, that is a step back;
 *  - the same page with other filters (?q=, ?show=) is one place: only its address is updated;
 *  - the arrow, or the browser's back button, to a page on the trail cuts the trail there and brings
 *    back the scroll position that page had; the browser's forward button is like a link;
 *  - a link marked data-back-step (a confirm page's Back to the form that opened it) keeps its own
 *    address; the page left does not go on the trail, and when the trail ends with the page it
 *    opens, that entry is taken off (a step back, with its scroll position);
 *  - a page outside /portal/ (the login page) clears the trail.
 * Addresses are read from `location` only (never from the page) and must start with /portal/.
 * Loaded once by the portal base; works with nav.js (`nav:done` = the new page is in and styled).
 */
(function () {
  "use strict";
  if (window.__navBack) return;
  window.__navBack = true;

  const KEY = "nr.back";
  const MAX = 30; // trail length kept
  const SENT_MS = 120000; // a form send older than this is forgotten (its answer never came)
  const LEFT_MS = 15000; // a normal page load this soon after a portal page was left continues its trail
  const LINKS = "a.p-back[aria-label], a[data-back]";

  function here() {
    return location.pathname + location.search;
  }
  function pathOf(url) {
    const i = url.indexOf("?");
    return i === -1 ? url : url.slice(0, i);
  }
  function inPortal(url) {
    return typeof url === "string" && url.indexOf("/portal/") === 0;
  }

  /* ---------- storage (one trail per tab) ---------- */
  function fresh() {
    return { stack: [], cur: null, arrow: null, step: null, restore: null };
  }
  function load() {
    try {
      const s = JSON.parse(sessionStorage.getItem(KEY) || "null");
      if (s && Array.isArray(s.stack)) {
        s.stack = s.stack.filter((e) => e && inPortal(e.u));
        if (s.cur && !inPortal(s.cur.u)) s.cur = null;
        return s;
      }
    } catch (e) {
      /* storage blocked or old data: start a new trail */
    }
    return fresh();
  }
  function save(s) {
    try {
      sessionStorage.setItem(KEY, JSON.stringify(s));
    } catch (e) {
      /* storage full or blocked: the server's links stay */
    }
  }

  // the page's scroll position, kept while it is shown (read when it is left)
  let lastY = window.scrollY;
  window.addEventListener("scroll", () => { lastY = window.scrollY; }, { passive: true });

  function lastIndexOf(stack, path) {
    for (let i = stack.length - 1; i >= 0; i -= 1) if (pathOf(stack[i].u) === path) return i;
    return -1;
  }

  // the page left (prev) goes on the trail, unless it was a form that was sent
  function add(s, prev, path) {
    if (prev.sent && Date.now() - prev.sent < SENT_MS) {
      const top = s.stack[s.stack.length - 1];
      if (top && pathOf(top.u) === path) s.stack.pop(); // the form answered with its opener
      return;
    }
    s.stack.push({ u: prev.u, y: typeof prev.y === "number" ? prev.y : lastY });
    if (s.stack.length > MAX) s.stack.splice(0, s.stack.length - MAX);
  }

  /* kind: "push" (a link, a menu item, a form's answer, a page load) or "pop" (browser back /
     forward). Called once the address of the new page is in `location`. */
  function record(kind) {
    const url = here();
    if (!inPortal(url)) return;
    const s = load();
    const prev = s.cur;
    const arrow = s.arrow;
    const step = s.step;
    s.arrow = null;
    s.step = null;
    s.restore = null;
    if (prev && prev.u === url) {
      // the same address again: a reload, or a form shown again with its errors
      delete prev.sent;
      delete prev.y;
    } else if (prev && pathOf(prev.u) === pathOf(url)) {
      s.cur = { u: url }; // the same page with other filters
    } else {
      const path = pathOf(url);
      if (prev && kind !== "pop" && step && pathOf(step) === path) {
        // a confirm page's Back: the confirm page is not kept; the opener on top is a step back
        const top = s.stack[s.stack.length - 1];
        if (top && pathOf(top.u) === path) {
          s.restore = { u: url, y: top.y || 0 };
          s.stack.pop();
        }
      } else if (prev && (kind === "pop" || (arrow && pathOf(arrow) === path))) {
        const i = lastIndexOf(s.stack, path);
        if (i !== -1) {
          s.restore = { u: url, y: s.stack[i].y || 0 };
          s.stack = s.stack.slice(0, i);
        } else if (kind === "pop") {
          add(s, prev, path); // forward: like a link
        }
        // the arrow's own fallback link (nothing on the trail): the trail stays as it is
      } else if (prev) {
        add(s, prev, path);
      }
      s.cur = { u: url };
    }
    save(s);
    refresh();
  }

  /* ---------- the links: the last page of the trail, else the server's link ---------- */
  function refresh() {
    const s = load();
    const path = pathOf(here());
    let target = null;
    for (let i = s.stack.length - 1; i >= 0; i -= 1) {
      if (pathOf(s.stack[i].u) !== path) {
        target = s.stack[i].u;
        break;
      }
    }
    const label = (document.body && document.body.getAttribute("data-label-back")) || "Back";
    document.querySelectorAll(LINKS).forEach((a) => {
      if (!a.hasAttribute("data-back-href")) a.setAttribute("data-back-href", a.getAttribute("href") || "");
      const fallback = a.getAttribute("data-back-href");
      const to = target || fallback;
      if (to && a.getAttribute("href") !== to) a.setAttribute("href", to);
      if (!a.classList.contains("p-back")) return;
      // "Back to products" is only true for the server's link: another page is just "Back"
      if (!a.hasAttribute("data-back-label")) a.setAttribute("data-back-label", a.getAttribute("aria-label") || "");
      const named = a.getAttribute("data-back-label");
      const want = target && pathOf(target) !== pathOf(fallback) ? label : named;
      if (want && a.getAttribute("aria-label") !== want) a.setAttribute("aria-label", want);
    });
  }

  /* ---------- page changes ---------- */
  // The address shown already (a form saved on its own page, a link to this page): the browser
  // keeps one entry, as a normal page load would, so its back button leaves the page at once.
  document.addEventListener("htmx:beforeHistoryUpdate", (e) => {
    const h = e.detail && e.detail.history;
    if (!h || h.type !== "push" || typeof h.path !== "string") return;
    const to = new URL(h.path, location.href);
    if (to.origin === location.origin && to.pathname + to.search === here() && !to.hash) h.type = "replace";
  });
  // htmx pushes the new address before it swaps the page in (the old page is still shown)
  document.addEventListener("htmx:pushedIntoHistory", () => record("push"));
  document.addEventListener("htmx:replacedInHistory", () => {
    const s = load();
    if (s.cur && inPortal(here()) && pathOf(s.cur.u) === pathOf(here())) {
      s.cur.u = here();
      save(s);
    } else {
      record("push");
    }
  });
  // back / forward: the address is already the new one, the old page is still shown
  window.addEventListener("popstate", () => record("pop"));
  // back to a page kept by the browser (nav.js loads it again): a step back
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) record("pop");
  });
  // a normal page load is coming: keep the scroll position of the page left
  window.addEventListener("pagehide", () => {
    const s = load();
    if (s.cur && s.cur.u === here()) s.cur.y = lastY;
    s.left = Date.now();
    save(s);
  });

  // the new page is in and styled: point its arrows, then bring back the scroll position
  document.addEventListener("nav:done", () => {
    refresh();
    const s = load();
    if (!s.restore) return;
    const r = s.restore;
    s.restore = null;
    save(s);
    if (r.u === here() && !location.hash && r.y > 0) window.scrollTo(0, r.y);
  });
  // right after the swap (htmx:load comes only after the settle delay), and for any new content
  document.addEventListener("htmx:afterSwap", () => refresh());
  document.addEventListener("htmx:historyRestore", () => refresh());
  document.addEventListener("htmx:load", () => refresh());

  /* ---------- a form sent: its page is done once the answer is another page ---------- */
  function markSent() {
    const s = load();
    if (s.cur && s.cur.u === here()) {
      s.cur.sent = Date.now();
      save(s);
    }
  }
  document.addEventListener("htmx:beforeSend", (e) => {
    const d = e.detail;
    const verb = String((d && d.requestConfig && d.requestConfig.verb) || "get").toLowerCase();
    if (d && d.boosted && verb !== "get") {
      markSent();
      if (d.xhr) d.xhr.__navSent = true; // only this request's answer may undo the mark
    }
  });
  // the answer kept the page (a form shown again, an error): it was not left. A redirected answer
  // is a page change: swapped in, record() has already moved on; loaded normally by nav.js (a new
  // deploy, another shell), the page that loads next still has to see the form as sent.
  // Only the sending request counts: another request that ends meanwhile on the same page (a
  // total or a credit refreshed while the save is on its way) must not undo the mark, or the sent
  // form would go on the trail (seen on the nightly e2e: the purchase's arrow led to its form).
  document.addEventListener("htmx:afterRequest", (e) => {
    const d = e.detail || {};
    const xhr = d.xhr;
    if (!xhr || !xhr.__navSent) return;
    const info = d.pathInfo || {};
    const asked = new URL(info.finalRequestPath || info.requestPath || location.href, location.href).href;
    if (xhr.responseURL && xhr.responseURL !== asked) return;
    const s = load();
    if (s.cur && s.cur.sent && s.cur.u === here()) {
      delete s.cur.sent;
      save(s);
    }
  });
  // a form posted by the browser itself (not by htmx): a normal page load follows
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (e.defaultPrevented || !(form instanceof HTMLFormElement)) return;
    if (String(form.getAttribute("method") || "get").toLowerCase() === "post") markSent();
  });

  /* ---------- the arrow (or a Cancel marked data-back, or a data-back-step link) is used ---------- */
  document.addEventListener(
    "click",
    (e) => {
      const a = e.target instanceof Element ? e.target.closest(LINKS + ", a[data-back-step]") : null;
      if (!a || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const to = a.getAttribute("href") || "";
      if (!inPortal(to)) return;
      const s = load();
      if (a.matches(LINKS)) s.arrow = to;
      else s.step = to;
      save(s);
    },
    true
  );

  /* ---------- this page, loaded by the browser ---------- */
  if (!inPortal(here())) {
    // the login page and the other account pages: whoever signs in next starts a new trail
    try {
      sessionStorage.removeItem(KEY);
    } catch (e) {
      /* nothing kept */
    }
    return;
  }
  const entry = performance.getEntriesByType ? performance.getEntriesByType("navigation")[0] : null;
  const type = entry ? entry.type : "navigate";
  if (type === "navigate") {
    // a link or form that left a portal page just now continues the trail; a bookmark, a typed
    // address or a link from the shop (the portal left a while ago) starts a new one
    const old = load();
    if (!old.left || Date.now() - old.left > LEFT_MS) save(fresh());
  }
  record(type === "back_forward" ? "pop" : "push");
  // a normal load: the browser brings back the scroll position itself
  const s = load();
  delete s.left;
  s.restore = null;
  save(s);
})();
