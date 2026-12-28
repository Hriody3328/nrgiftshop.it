/*
 * Catalogue portal behaviour (plan-002 WP4). No inline JS; progressive: without JS every section is
 * stacked, checkboxes are always visible and the bulk bar is always shown.
 *
 * MARKUP CONTRACT (templates are built against this)
 * ---------------------------------------------------------------------------------------------
 * Select mode (product list, table and site view)
 *   [data-select-root]            wrapper of the list + bulk bar; gets class `selecting` in select mode
 *   button[data-select-toggle]    toggles select mode (aria-pressed is kept in sync); leaving it clears the selection
 *   input[type=checkbox][data-select-item]   one per product, inside `.p-sel` (label wrapper, 44 px);
 *                                 `name="ids" value="<id>"`; may use form="<bulk form id>" to submit with the bulk bar
 *   input[type=checkbox][data-select-all]    selects / clears every item inside the same root (supports indeterminate)
 *   .p-bulkbar                    inside the root; gets class `show` while >= 1 item is checked
 *   [data-select-count]           text node target: the number of checked items
 *   a[data-ids-href="<url>"]      its href becomes "<url>?ids=1,2,3" (comma list) from the selection; with no selection plain url
 *   Rows added later by htmx (Load more) are picked up (htmx:afterSwap re-syncs the state).
 *
 * Tabs (Edit | Preview, IT | EN; nestable)
 *   [data-tabs]                   tab group root
 *     .p-tabs > button[data-tab="<id>"]   tab buttons (role/aria set by JS; the first is selected unless one has aria-selected="true")
 *     [data-tab-panel="<id>"]     panels (class `p-tabpanel`); non-selected panels get the `hidden` attribute
 *   Only the direct group's buttons and panels are controlled (a nested [data-tabs] is left alone).
 *   Without JS: `.p-tabs` is hidden by CSS and all panels stay visible.
 *
 * CSS hooks (portal.css): .p-toolbar .p-seg .p-chips .p-pill(.off .warn .bad) .p-table (td.p-cell-sel .p-cell-main
 *   .p-cell-act, other td need data-label for the phone layout) .p-grid > li .p-thumb .p-bulkbar .p-tabs .p-tabpanel
 *   .p-savebar .p-edit (44 px edit link on cards) .p-section .p-edit-page .p-load .p-wide
 */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  /* ---- select mode ---- */
  function roots() { return document.querySelectorAll("[data-select-root]"); }

  function syncSelection(root) {
    const items = Array.from(root.querySelectorAll("input[data-select-item]"));
    const checked = items.filter((i) => i.checked);
    const bar = root.querySelector(".p-bulkbar");
    if (bar) bar.classList.toggle("show", checked.length > 0);
    root.querySelectorAll("[data-select-count]").forEach((el) => { el.textContent = String(checked.length); });
    root.querySelectorAll("input[data-select-all]").forEach((all) => {
      all.checked = items.length > 0 && checked.length === items.length;
      all.indeterminate = checked.length > 0 && checked.length < items.length;
    });
    const ids = checked.map((i) => i.value).join(",");
    root.querySelectorAll("a[data-ids-href]").forEach((a) => {
      const base = a.dataset.idsHref;
      a.setAttribute("href", ids ? base + (base.includes("?") ? "&" : "?") + "ids=" + ids : base);
    });
  }

  function setSelecting(root, on) {
    root.classList.toggle("selecting", on);
    root.querySelectorAll("[data-select-toggle]").forEach((b) => b.setAttribute("aria-pressed", String(on)));
    if (!on) root.querySelectorAll("input[data-select-item], input[data-select-all]").forEach((i) => { i.checked = false; });
    syncSelection(root);
  }

  document.addEventListener("click", (e) => {
    const toggle = e.target.closest("[data-select-toggle]");
    if (toggle) {
      const root = toggle.closest("[data-select-root]");
      if (root) setSelecting(root, !root.classList.contains("selecting"));
    }
  });

  document.addEventListener("change", (e) => {
    const t = e.target;
    if (!(t instanceof HTMLInputElement)) return;
    const root = t.closest("[data-select-root]");
    if (!root) return;
    if (t.matches("[data-select-all]")) {
      root.querySelectorAll("input[data-select-item]").forEach((i) => { i.checked = t.checked; });
      syncSelection(root);
    } else if (t.matches("[data-select-item]")) {
      syncSelection(root);
    }
  });

  /* ---- tabs ---- */
  function groupParts(group) {
    const own = (el) => el.closest("[data-tabs]") === group;
    return {
      buttons: Array.from(group.querySelectorAll("[data-tab]")).filter(own),
      panels: Array.from(group.querySelectorAll("[data-tab-panel]")).filter(own),
    };
  }

  function selectTab(group, id) {
    const { buttons, panels } = groupParts(group);
    buttons.forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === id)));
    panels.forEach((p) => { p.hidden = p.dataset.tabPanel !== id; });
  }

  function initTabs(scope) {
    scope.querySelectorAll("[data-tabs]").forEach((group) => {
      if (group.dataset.tabsReady) return;
      const { buttons, panels } = groupParts(group);
      if (!buttons.length) return;
      group.dataset.tabsReady = "1";
      panels.forEach((p) => p.classList.add("p-tabpanel"));
      buttons.forEach((b) => { b.setAttribute("role", "tab"); b.type = "button"; });
      const on = buttons.find((b) => b.getAttribute("aria-selected") === "true") || buttons[0];
      selectTab(group, on.dataset.tab);
    });
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tab]");
    if (!btn) return;
    const group = btn.closest("[data-tabs]");
    if (group) selectTab(group, btn.dataset.tab);
  });

  function initAll(scope) {
    initTabs(scope);
    roots().forEach(syncSelection);
    initScrollWindow();
    initFind();
  }

  /* ---- products list: "Filters" button on phones; on a wide screen the filters sit in the row and
     changing one searches at once ---- */
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-filters-toggle]");
    if (!btn) return;
    const box = document.getElementById(btn.getAttribute("aria-controls"));
    if (!box) return;
    // `open` shows the panel in the page (tablet); `is-pop` shows it as a popover under the button (phone)
    const phone = window.matchMedia("(max-width: 767px)").matches;
    const open = !box.classList.contains(phone ? "is-pop" : "open");
    box.classList.toggle("is-pop", open);
    box.classList.toggle("open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  });
  // the phone popover closes on a tap outside it or on Escape
  function closePop(focusBtn) {
    document.querySelectorAll(".p-filters.is-pop").forEach((box) => {
      box.classList.remove("is-pop", "open");
      const btn = document.querySelector('[data-filters-toggle][aria-controls="' + box.id + '"]');
      if (btn) { btn.setAttribute("aria-expanded", "false"); if (focusBtn) btn.focus(); }
    });
  }
  // capture phase: the tap that closes the popover does nothing else (it must not open a row behind it)
  document.addEventListener("click", (e) => {
    if (!document.querySelector(".p-filters.is-pop")) return;
    if (e.target.closest(".p-filters, [data-filters-toggle], .p-combo-list")) return;
    e.preventDefault();
    e.stopPropagation();
    closePop(false);
  }, true);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !e.defaultPrevented && document.querySelector(".p-filters.is-pop")) { e.preventDefault(); closePop(true); }
  });
  document.addEventListener("change", (e) => {
    const select = e.target.closest(".p-toolbar select");
    if (select && select.form && window.matchMedia("(min-width: 1024px) and (hover: hover)").matches) {
      select.form.requestSubmit();
    }
  });

  /* select[data-autosubmit]: choosing a value sends its form at once (the form's own button is the no-JS path) */
  document.addEventListener("change", (e) => {
    const select = e.target.closest("select[data-autosubmit]");
    if (select && select.form) select.form.requestSubmit();
  });

  /* Data grid: a click anywhere on a row opens the product (Ctrl / Cmd / middle click: new tab); in select mode
     it ticks the row instead. Links, buttons and inputs in the row keep their own action. The real link stays
     in the name cell for keyboard and screen reader users. */
  function rowLink(tr) { return tr.querySelector(".p-rowlink, .p-edit-link"); }
  function onRow(e) {
    const tr = e.target.closest("table.p-dg tbody tr");
    if (!tr || e.target.closest("a, button, input, label, select, textarea, summary")) return null;
    if (window.getSelection && String(window.getSelection()).length) return null; // the user is selecting text
    return tr;
  }
  document.addEventListener("click", (e) => {
    const tr = onRow(e);
    if (!tr) return;
    const root = tr.closest("[data-select-root]");
    if (root && root.classList.contains("selecting")) {
      const box = tr.querySelector("input[data-select-item]");
      if (box) { box.checked = !box.checked; box.dispatchEvent(new Event("change", { bubbles: true })); }
      return;
    }
    const link = rowLink(tr);
    if (!link) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey) window.open(link.href, "_blank", "noopener");
    else link.click();
  });
  document.addEventListener("auxclick", (e) => {
    const tr = e.button === 1 ? onRow(e) : null;
    const link = tr && rowLink(tr);
    if (link) window.open(link.href, "_blank", "noopener");
  });

  /* In-place list swap (#p-results: pager, rows per page, sort headers). The page keeps its scroll position;
     keyboard focus goes to the matching control in the new content (the current page, or the sorted header). */
  let swapFrom = null;
  document.addEventListener("htmx:beforeRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (!elt || !elt.closest || !elt.closest("#p-results")) return;
    swapFrom = elt.closest(".p-pages") ? "pages" : elt.closest("thead") ? "sort" : elt.closest(".p-perpage") ? "perpage" : null;
  });
  document.addEventListener("htmx:afterSettle", () => {
    const box = document.getElementById("p-results");
    if (!box || !swapFrom) return;
    box.classList.add("is-swapped"); // the new rows fade in once
    const sel = { pages: ".p-pages [aria-current]", sort: "th[aria-sort=ascending] a, th[aria-sort=descending] a", perpage: ".p-perpage .p-combo-input" }[swapFrom];
    swapFrom = null;
    const el = box.querySelector(sel);
    if (el) {
      if (!el.hasAttribute("tabindex") && !el.matches("a, input, button")) el.setAttribute("tabindex", "-1");
      el.focus({ preventScroll: true });
    }
  });

  /* Search while typing (the search box of the product list): leave empty filters out of the request,
     so the pushed URL stays short (?q=rose rather than ?q=rose&cat=&status=&tag=). */
  document.addEventListener("htmx:configRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (!elt || !elt.matches || !elt.matches(".p-search input[hx-get]")) return;
    const params = e.detail.parameters;
    const drop = [];
    if (params instanceof FormData) {
      params.forEach((v, k) => { if (v === "") drop.push(k); });
      drop.forEach((k) => params.delete(k));
    } else {
      Object.keys(params).forEach((k) => { if (params[k] === "") delete params[k]; });
    }
  });

  /* ---- phones: the search bar of the products list tucks into a corner button (markup: products/list.html) ----
     Scrolled past the bar, a search button shows in the top corner; tapping it brings the whole bar
     back, floating at the top (search, view switch, Filters popover as before) with a hide button that
     tucks it away again. Back at the top of the page the bar sits in its place again. */
  const PHONE = window.matchMedia("(max-width: 767px)");

  function initFind() {
    // a boosted page change (D0011) replaced the list: forget the old bar
    if (find && !find.slot.isConnected) { find.io.disconnect(); find = null; }
    const slot = document.querySelector(".p-findslot");
    const fab = document.querySelector("[data-find-open]");
    if (!slot || !fab || slot.dataset.ready || !("IntersectionObserver" in window)) return;
    slot.dataset.ready = "1";
    const bar = slot.querySelector(".p-filterbar");
    const f = { slot, fab, bar, away: false, open: false };

    function render() {
      const floating = PHONE.matches && f.away && f.open;
      if (floating && !bar.classList.contains("is-float")) slot.style.minHeight = slot.offsetHeight + "px";
      if (!floating) { slot.style.minHeight = ""; if (bar.classList.contains("is-float")) closePop(false); }
      bar.classList.toggle("is-float", floating);
      fab.hidden = !(PHONE.matches && f.away && !f.open);
      fab.setAttribute("aria-expanded", String(floating));
      const q = bar.querySelector(".p-search input");
      const btn = bar.querySelector("[data-filters-toggle]");
      const status = bar.querySelector("input[type=hidden][name=status]"); // set by the status cards
      fab.classList.toggle("is-active", Boolean((q && q.value) || status || (btn && btn.classList.contains("is-active"))));
    }
    f.show = () => {
      f.open = true;
      render();
      const q = bar.querySelector(".p-search input");
      if (q) q.focus({ preventScroll: true });
    };
    f.hide = () => {
      f.open = false;
      render();
      fab.focus({ preventScroll: true });
    };
    f.render = render;
    f.io = new IntersectionObserver(([e]) => {
      f.away = !e.isIntersecting && e.boundingClientRect.top < 0;
      if (!f.away) f.open = false; // back at the top: the bar is in its place
      render();
    });
    f.io.observe(slot);
    followViewport();
    find = f;
  }
  let find = null;
  // Registered once for the whole visit (pages change without a reload, D0011): they act on the current bar.
  PHONE.addEventListener("change", () => { if (find) find.render(); });
  // the floating bar hangs from the top of what is visible: on phones the browser bar (and on iOS the
  // keyboard) move the visible area inside the page, so its offset is followed (--vv-top in portal.css)
  const vv = window.visualViewport;
  function followViewport() {
    if (vv) document.documentElement.style.setProperty("--vv-top", Math.max(0, vv.offsetTop) + "px");
  }
  if (vv) {
    vv.addEventListener("resize", followViewport);
    vv.addEventListener("scroll", followViewport);
  }

  // searching from the floating bar: the new results start at the top of the list, so go there; the bar
  // then sits in its place again with the text and the caret kept (no scrolling up by hand)
  document.addEventListener("htmx:afterSwap", (e) => {
    const target = e.detail && e.detail.target;
    if (!find || !find.open || !find.away || !target || target.id !== "p-list") return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, left: 0, behavior: reduce ? "instant" : "smooth" });
  });

  document.addEventListener("click", (e) => {
    if (!find) return;
    if (e.target.closest("[data-find-open]")) find.show();
    else if (e.target.closest("[data-find-close]")) find.hide();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !e.defaultPrevented && find && find.open && find.away && !document.querySelector(".p-filters.is-pop")) find.hide();
  });

  /* ---- phones: scroll window of the products list (markup: products/_more.html) ----
     Scrolling near the end loads the next page; with more than data-keep products in the list, whole
     pages far above the screen are taken out, and a box above the list loads them again when the person
     scrolls back up (then pages far below are taken out). The rows on screen never move: every insert or
     removal is balanced by scrolling the same height. Nothing happens from 768 px (the boxes are hidden). */
  const NEAR = 400; // px: load when a box is this close to the screen
  let win = null;

  function initScrollWindow() {
    const more = document.querySelector("#p-more[data-scroll-window]");
    if (win && win.more === more) return;
    if (win) { win.io.disconnect(); win.less.remove(); }
    win = null;
    const list = more && document.querySelector(more.dataset.items);
    if (!list || !("IntersectionObserver" in window)) return;
    const page = Number(more.dataset.page) || 1;
    Array.from(list.children).forEach((el) => { el.dataset.chunk = String(page); });
    const less = document.createElement("div");
    less.className = "p-loadmore p-loadless";
    less.setAttribute("role", "status");
    less.hidden = true;
    less.innerHTML = '<span class="p-loadmore-spin" aria-hidden="true"></span><span class="p-loadmore-text"></span>';
    less.lastChild.textContent = more.dataset.labelBefore || "";
    const box = list.closest(".p-dg-wrap") || list;
    box.parentNode.insertBefore(less, box);
    const w = { more, less, list, top: page, bottom: page, pages: Number(more.dataset.pages) || page, busy: false };
    w.io = new IntersectionObserver(() => checkWindow(w), { rootMargin: NEAR + "px 0px" });
    w.io.observe(more);
    w.io.observe(less);
    win = w;
    renderWindow(w);
  }

  function renderWindow(w) {
    w.less.hidden = w.top <= 1;
    const end = w.bottom >= w.pages;
    if (w.more.dataset.state === String(end)) return;
    w.more.dataset.state = String(end);
    w.more.classList.toggle("is-end", end);
    w.more.textContent = "";
    if (!end) {
      const spin = document.createElement("span");
      spin.className = "p-loadmore-spin";
      spin.setAttribute("aria-hidden", "true");
      w.more.appendChild(spin);
    }
    const text = document.createElement("span");
    text.className = "p-loadmore-text";
    text.textContent = end ? w.more.dataset.labelEnd : w.more.dataset.labelLoading;
    w.more.appendChild(text);
  }

  function isNear(el) {
    if (el.hidden) return false;
    const r = el.getBoundingClientRect();
    return r.height > 0 && r.top < window.innerHeight + NEAR && r.bottom > -NEAR;
  }

  // The observer only reports a box when it crosses the line; a report that came while a page was
  // loading is dropped, so scrolling also re-checks (a box can sit near the screen with no new report).
  let checkQueued = false;
  window.addEventListener("scroll", () => {
    if (!win || checkQueued) return;
    checkQueued = true;
    requestAnimationFrame(() => { checkQueued = false; if (win) checkWindow(win); });
  }, { passive: true });

  function checkWindow(w) {
    if (w !== win || w.busy || !w.list.isConnected) return;
    if (w.bottom < w.pages && isNear(w.more)) loadPage(w, w.bottom + 1, true);
    else if (w.top > 1 && isNear(w.less)) loadPage(w, w.top - 1, false);
  }

  // the first item on screen and where it is, so a change above it can be balanced by scrolling
  function anchorOf(w) {
    for (const el of w.list.children) {
      const r = el.getBoundingClientRect();
      if (r.bottom > 0) return { el, top: r.top };
    }
    return null;
  }
  function keepAnchor(a) {
    if (!a || !a.el.isConnected) return;
    const delta = a.el.getBoundingClientRect().top - a.top;
    if (delta) window.scrollBy({ top: delta, left: 0, behavior: "instant" });
  }

  function chunk(w, n) { return w.list.querySelectorAll(':scope > [data-chunk="' + n + '"]'); }

  // take out whole pages far off screen (on the side away from where the person is going) while the
  // list holds more than data-keep items; a page with a ticked checkbox stays
  function trimWindow(w, fromTop) {
    const keep = Number(w.more.dataset.keep) || 100;
    const far = window.innerHeight + NEAR;
    while (w.list.children.length > keep && w.top < w.bottom) {
      const n = fromTop ? w.top : w.bottom;
      const els = chunk(w, n);
      if (els.length) {
        const offscreen = fromTop
          ? els[els.length - 1].getBoundingClientRect().bottom < -far
          : els[0].getBoundingClientRect().top > window.innerHeight + far;
        if (!offscreen || Array.from(els).some((el) => el.querySelector("input[data-select-item]:checked"))) return;
        const a = anchorOf(w);
        els.forEach((el) => el.remove());
        keepAnchor(a);
      }
      if (fromTop) w.top += 1;
      else w.bottom -= 1;
    }
  }

  function loadPage(w, n, after) {
    w.busy = true;
    const base = w.more.dataset.url || "?";
    const url = base + (base.endsWith("?") ? "" : "&") + "page=" + n;
    let retryIn = 0;
    fetch(url, { credentials: "same-origin", headers: { Accept: "text/html" } })
      .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.text(); })
      .then((html) => {
        if (w !== win || !w.list.isConnected) return;
        const doc = new DOMParser().parseFromString(html, "text/html");
        const got = doc.querySelector("#p-more[data-scroll-window]");
        const src = doc.querySelector(w.more.dataset.items);
        if (got) w.pages = Number(got.dataset.pages) || w.pages;
        if (!got || !src || Number(got.dataset.page) !== n) { // the list got shorter meanwhile
          if (after) w.pages = Math.min(w.pages, w.bottom);
          renderWindow(w);
          return;
        }
        const seen = new Set(Array.from(w.list.querySelectorAll("input[data-select-item]"), (i) => i.value));
        const frag = document.createDocumentFragment();
        const added = [];
        Array.from(src.children).forEach((el) => {
          const id = el.querySelector("input[data-select-item]");
          if (id && seen.has(id.value)) return; // products moved between pages since the first load
          const node = document.adoptNode(el);
          node.dataset.chunk = String(n);
          added.push(node);
          frag.appendChild(node);
        });
        const a = anchorOf(w);
        if (after) { w.list.appendChild(frag); w.bottom = n; }
        else { w.list.insertBefore(frag, w.list.firstChild); w.top = n; }
        keepAnchor(a);
        if (window.htmx) added.forEach((node) => window.htmx.process(node));
        trimWindow(w, after);
        renderWindow(w);
        roots().forEach(syncSelection);
      })
      .catch(() => { retryIn = 4000; }) // offline or a server error: try again a little later
      .finally(() => {
        setTimeout(() => { w.busy = false; checkWindow(w); }, retryIn || 50);
      });
  }

  // An outerHTML swap replaces the target, so the event target may be the detached old node: init the page.
  document.addEventListener("htmx:afterSwap", (e) => initAll(e.target && e.target.isConnected && e.target.querySelectorAll ? e.target : document));
  /* ---- a required field inside a hidden tab: open that tab, so the browser can show its message ---- */
  document.addEventListener("invalid", (e) => {
    const field = e.target;
    const panel = field instanceof Element ? field.closest("[data-tab-panel]") : null;
    if (!panel || !panel.hidden) return;
    const group = panel.closest("[data-tabs]");
    if (!group) return;
    selectTab(group, panel.dataset.tabPanel);
    setTimeout(() => { try { field.focus(); if (field.reportValidity) field.reportValidity(); } catch (_) { /* not focusable */ } }, 0);
  }, true);

  /* ---- product editor (edit.html, [data-pe]): save bar, Discard, section chips, leave guard ----
     Dirty = a field of #product-form changed (panel forms for photos / options post on their own and do
     not count). The bar's Save presses the header's Save (the one submit button bound to the form). */
  const LEAVE_PE = "Leave without saving? Your changes will be lost.";
  const editor = () => document.querySelector("[data-pe]");
  const peForm = () => document.getElementById("product-form");
  const isDirty = () => { const pe = editor(); return !!pe && pe.classList.contains("is-dirty"); };
  const fieldOfForm = (el) => el instanceof Element && "form" in el && el.form && el.form.id === "product-form";
  function markDirty(e) {
    const pe = editor();
    if (pe && fieldOfForm(e.target)) pe.classList.add("is-dirty");
  }
  document.addEventListener("input", markDirty);
  document.addEventListener("change", markDirty);
  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    if (t.closest("[data-pe-submit]")) {
      const form = peForm();
      const save = document.querySelector("button.pe-save[form='product-form']");
      if (form) { if (form.requestSubmit) form.requestSubmit(save || undefined); else if (save) save.click(); }
      return;
    }
    if (t.closest("[data-pe-discard]")) {
      const form = peForm();
      const pe = editor();
      if (!form || !pe) return;
      form.reset();  // also resets the fields bound with form="product-form"
      document.querySelectorAll("[data-pe] [data-tabs]").forEach((g) => {
        const b = g.querySelector("[data-tab]");
        if (b) selectTab(g, b.dataset.tab);
      });
      // refresh the live card preview (it listens for change inside the editor), then mark clean
      const any = pe.querySelector("[form='product-form']");
      if (any) any.dispatchEvent(new Event("change", { bubbles: true }));
      pe.classList.remove("is-dirty");
      return;
    }
    const jump = t.closest("a[data-pe-jump]");
    if (jump) {
      const target = document.querySelector(jump.getAttribute("href"));
      if (!target) return;
      e.preventDefault();  // no hash in the address, no history entry
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      // land the card just under the sticky chips (and the sticky header on a wide screen)
      // where the chips will be once they stick (at the very top of the page they are lower)
      const nav = jump.closest(".pe-nav");
      const offset = (nav ? (parseFloat(getComputedStyle(nav).top) || 0) + nav.offsetHeight : 0) + 12;
      const y = Math.max(0, target.getBoundingClientRect().top + window.scrollY - offset);
      setJump(jump.getAttribute("href").slice(1), true);
      const from = window.scrollY;
      window.scrollTo({ top: y, behavior: reduce ? "auto" : "smooth" });
      // a browser that does not animate (a background tab) is still taken there
      setTimeout(() => { if (Math.abs(window.scrollY - from) < 2 && Math.abs(from - y) > 2) window.scrollTo(0, y); }, 600);
    }
  });
  let jumpLock = 0;  // while a chip's scroll runs, the spy does not light the cards passed on the way
  function setJump(id, fromChip) {
    if (fromChip) jumpLock = Date.now() + 1000;
    document.querySelectorAll("a[data-pe-jump]").forEach((a) => {
      const on = a.getAttribute("href") === "#" + id;
      a.classList.toggle("on", on);
      if (on) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
      if (on && a.parentElement && a.parentElement.scrollWidth > a.parentElement.clientWidth) {
        // never smooth: a second smooth scroll would stop the page's own smooth scroll (Chrome)
        a.parentElement.scrollTo({ left: a.offsetLeft - 16, behavior: "auto" });
      }
    });
  }
  // the chip of the section at the top of the screen is lit while scrolling
  let peSpy = null;
  function initEditor() {
    const pe = editor();
    if (peSpy) { peSpy.disconnect(); peSpy = null; }
    if (!pe || !("IntersectionObserver" in window)) return;
    const seen = new Map();
    peSpy = new IntersectionObserver((entries) => {
      entries.forEach((en) => seen.set(en.target.id, en.isIntersecting));
      const ids = Array.from(document.querySelectorAll("a[data-pe-jump]")).map((a) => a.getAttribute("href").slice(1));
      const first = ids.find((id) => seen.get(id));
      if (first && Date.now() > jumpLock) setJump(first);
    }, { rootMargin: "-150px 0px -55% 0px" });
    pe.querySelectorAll(".pe-card[id]").forEach((c) => peSpy.observe(c));
  }
  document.addEventListener("htmx:load", (e) => {
    const t = e.target;
    if (t instanceof Element && (t.matches("[data-pe]") || t.querySelector("[data-pe]"))) initEditor();
  });
  window.addEventListener("beforeunload", (e) => {
    if (!isDirty()) return;
    e.preventDefault();
    e.returnValue = "";
  });
  // a boosted link or form away from the editor (saving the product form is not leaving)
  document.addEventListener("htmx:beforeRequest", (e) => {
    const d = e.detail;
    if (!d || !d.boosted || !isDirty()) return;
    if (d.elt && (d.elt.id === "product-form" || fieldOfForm(d.elt) || d.elt.closest("[data-pe-submit]"))) return;
    if (d.elt instanceof HTMLButtonElement && d.elt.form && d.elt.form.id === "product-form") return;
    if (!window.confirm(LEAVE_PE)) e.preventDefault();
    else editor().classList.remove("is-dirty");
  }, true);

  /* ---- product editor dialogs (variants panel + the variant form, owner 2026-12-28) ----
     [data-pe-open="<dialog id>"] opens a dialog; [data-pe-close] or a tap on the backdrop closes it.
     A link aimed at #pe-modal-body opens #pe-modal at once (loading) and the server's form fills it;
     the server's HX-Trigger "peModalClose" closes it after a save. The variants panel re-renders its own
     dialogs: one that was open is opened again when it is marked data-pe-keep or the answer is an error,
     with the focus back in the same field. */
  function lockPage() { document.documentElement.classList.toggle("pe-lock", !!document.querySelector("dialog.pe-dlg[open]")); }
  function openDialog(dlg, focusId) {
    if (!(dlg instanceof HTMLDialogElement)) return;
    if (!dlg.open) dlg.showModal();
    lockPage();
    const want = focusId ? dlg.querySelector("#" + CSS.escape(focusId)) : null;
    const fields = Array.from(dlg.querySelectorAll("input:not([type=hidden]):not([type=radio]), select, textarea"));
    const first = want || fields.find((f) => f.getClientRects().length > 0);
    if (first && window.matchMedia("(hover: hover) and (pointer: fine)").matches) first.focus({ preventScroll: true });
  }
  function closeDialog(dlg) {
    if (dlg instanceof HTMLDialogElement && dlg.open) dlg.close();
    lockPage();
  }
  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    const opener = t.closest("[data-pe-open]");
    if (opener) { openDialog(document.getElementById(opener.dataset.peOpen)); return; }
    const closer = t.closest("[data-pe-close]");
    if (closer) { closeDialog(closer.closest("dialog")); return; }
    if (t instanceof HTMLDialogElement && t.classList.contains("pe-dlg")) {
      const r = t.getBoundingClientRect();  // a click on the backdrop lands on the dialog itself
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeDialog(t);
    }
  });
  document.addEventListener("close", lockPage, true);  // Escape
  document.addEventListener("htmx:beforeRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (!(elt instanceof Element) || elt.closest("#pe-modal")) return;
    if (elt.getAttribute("hx-target") !== "#pe-modal-body") return;
    const body = document.getElementById("pe-modal-body");
    const dlg = document.getElementById("pe-modal");
    if (!body || !dlg) return;
    body.replaceChildren();
    const p = document.createElement("p");
    p.className = "pe-dlg-loading";
    p.setAttribute("role", "status");
    p.textContent = "Loading…";
    body.append(p);
    openDialog(dlg);
  });
  document.addEventListener("htmx:afterSwap", (e) => {
    const t = e.detail && e.detail.target;
    if (t instanceof Element && t.id === "pe-modal-body") openDialog(document.getElementById("pe-modal"));
  });
  document.addEventListener("peModalClose", () => closeDialog(document.getElementById("pe-modal")));
  let reopen = null;  // { id, focus, failed } of the variants panel's open dialog
  document.addEventListener("htmx:beforeSwap", (e) => {
    const t = e.detail && e.detail.target;
    if (!(t instanceof Element) || t.id !== "panel-variants") return;
    const open = t.querySelector("dialog[open]");
    const active = document.activeElement;
    reopen = open ? { id: open.id, focus: active && open.contains(active) ? active.id : "", failed: e.detail.xhr && e.detail.xhr.status >= 400 } : null;
  });
  document.addEventListener("htmx:afterSettle", () => {
    if (!reopen) { lockPage(); return; }
    const dlg = document.getElementById(reopen.id);
    const again = dlg && (dlg.hasAttribute("data-pe-keep") || reopen.failed);
    if (again) openDialog(dlg, reopen.focus);
    reopen = null;
    lockPage();
  });

  /* ---- IT | EN switch of the new-variant dialog (owner 2026-12-28) ----
     In a [data-lang-scope], a [data-lang-set] button shows the names in its language: elements and
     select choices with data-text-it / data-text-en, and the labels of selects with data-label-it /
     data-label-en. Only the text on screen changes; the values sent stay the same. */
  document.addEventListener("click", (e) => {
    const btn = e.target instanceof Element ? e.target.closest("[data-lang-set]") : null;
    const root = btn && btn.closest("[data-lang-scope]");
    if (!root) return;
    const lang = btn.dataset.langSet === "en" ? "en" : "it";
    root.querySelectorAll("[data-lang-set]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
    root.querySelectorAll("[data-text-" + lang + "]").forEach((el) => { el.textContent = el.getAttribute("data-text-" + lang); });
    root.querySelectorAll("select[data-label-" + lang + "]").forEach((sel) => {
      const label = sel.id ? root.querySelector('label[for="' + CSS.escape(sel.id) + '"]') : null;
      if (label) label.textContent = sel.getAttribute("data-label-" + lang);
    });
  });

  /* ---- image box: show the chosen picture before saving ---- */
  document.addEventListener("change", (e) => {
    const input = e.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "file") return;
    const box = input.closest("[data-imgbox]");
    const img = box && box.querySelector("[data-imgprev]");
    const file = input.files && input.files[0];
    if (!img || !file || !file.type.startsWith("image/")) return;
    const reader = new FileReader();  /* data: URL, because the CSP allows data: but not blob: images */
    reader.onload = () => { img.src = String(reader.result); img.hidden = false; };
    reader.readAsDataURL(file);
  });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => { initAll(document); initEditor(); });
  else { initAll(document); initEditor(); }
})();
