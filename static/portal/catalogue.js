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
     Dirty = a field of the editor's form changed: #product-form, or the form named by data-pe-form
     (settings and user pages, owner 2026-12-29). Panel forms for photos / options post on their own and
     do not count. The bar's Save presses the header's Save (the one submit button bound to the form). */
  const LEAVE_PE = "Leave without saving? Your changes will be lost.";
  const editor = () => document.querySelector("[data-pe]");
  const peFormId = () => { const pe = editor(); return (pe && pe.dataset.peForm) || "product-form"; };
  const peForm = () => document.getElementById(peFormId());
  const isDirty = () => { const pe = editor(); return !!pe && pe.classList.contains("is-dirty"); };
  const fieldOfForm = (el) => el instanceof Element && "form" in el && el.form && el.form.id === peFormId();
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
      const save = document.querySelector("button.pe-save[form='" + peFormId() + "']");
      if (form) { if (form.requestSubmit) form.requestSubmit(save || undefined); else if (save) save.click(); }
      return;
    }
    if (t.closest("[data-pe-discard]")) {
      const form = peForm();
      const pe = editor();
      if (!form || !pe) return;
      form.reset();  // also resets the fields bound with form="<the form>"
      document.querySelectorAll("[data-pe] [data-tabs]").forEach((g) => {
        const b = g.querySelector("[data-tab]");
        if (b) selectTab(g, b.dataset.tab);
      });
      // refresh the live card preview (it listens for change inside the editor), then mark clean
      const any = pe.querySelector("[form='" + peFormId() + "']");
      if (any) any.dispatchEvent(new Event("change", { bubbles: true }));
      pe.classList.remove("is-dirty");
      return;
    }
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
    if (d.elt && (d.elt.id === peFormId() || fieldOfForm(d.elt) || d.elt.closest("[data-pe-submit]"))) return;
    if (d.elt instanceof HTMLButtonElement && d.elt.form && d.elt.form.id === peFormId()) return;
    if (!window.confirm(LEAVE_PE)) e.preventDefault();
    else editor().classList.remove("is-dirty");
  }, true);

  /* ---- product editor dialogs (variants panel + the variant form, owner 2026-12-28) ----
     [data-pe-open="<dialog id>"] opens a dialog; [data-pe-close] or a tap on the backdrop closes it.
     A link aimed at #pe-modal-body opens #pe-modal at once (loading) and the server's form fills it;
     the server's HX-Trigger "peModalClose" closes it after a save. The variants panel re-renders its own
     dialogs: one that was open is opened again when the answer is an error,
     with the focus back in the same field. */
  function lockPage() { document.documentElement.classList.toggle("pe-lock", !!document.querySelector("dialog.pe-dlg[open]")); }
  function openDialog(dlg, focusId) {
    if (!(dlg instanceof HTMLDialogElement)) return;
    if (!dlg.open) dlg.showModal();
    lockPage();
    const want = focusId ? dlg.querySelector("#" + CSS.escape(focusId)) : dlg.querySelector(".has-error input, .has-error select");
    const fields = Array.from(dlg.querySelectorAll("input:not([type=hidden]):not([type=radio]), select, textarea"));
    const first = want || fields.find((f) => f.getClientRects().length > 0);
    if (first && window.matchMedia("(hover: hover) and (pointer: fine)").matches) first.focus({ preventScroll: true });
  }
  // [data-pe-refresh] in the dialog: money was written there, so the page behind it is loaded again
  function behindIsOld(dlg) {
    if (!dlg.dataset.peStale) return;
    delete dlg.dataset.peStale;
    window.htmx.ajax("GET", window.location.pathname + window.location.search, { target: "body", swap: "innerHTML" });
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
  document.addEventListener("close", (e) => {  // also Escape
    lockPage();
    if (!(e.target instanceof HTMLDialogElement) || e.target.id !== "pe-modal") return;
    dropModalGet();  // closed while loading: a late answer must not open it again
    behindIsOld(e.target);
  }, true);
  // one page at a time in #pe-modal: a newer link wins over an older, slower one (a POST is never dropped)
  let modalGet = null;
  function dropModalGet() {
    const xhr = modalGet;
    modalGet = null;
    if (xhr && xhr.readyState !== 4) xhr.abort();
  }
  document.addEventListener("htmx:beforeSend", (e) => {
    const d = e.detail;
    if (!d || !(d.target instanceof Element) || d.target.id !== "pe-modal-body") return;
    if (String((d.requestConfig && d.requestConfig.verb) || "get").toLowerCase() !== "get") return;
    dropModalGet();
    modalGet = d.xhr;
  });
  // no answer, or an error answer, to a request of the dialog: nav.js says so in a banner on the page,
  // which an open dialog would cover (only elements with data-nav-problem have that banner)
  ["htmx:sendError", "htmx:timeout", "htmx:responseError"].forEach((name) => document.addEventListener(name, (e) => {
    const elt = e.detail && e.detail.elt;
    if (!(elt instanceof Element) || !elt.hasAttribute("data-nav-problem")) return;
    const toModal = elt.getAttribute("hx-target") === "#pe-modal-body";
    const dlg = elt.closest("dialog.pe-dlg") || (toModal ? document.getElementById("pe-modal") : null);
    if (dlg) delete dlg.dataset.peStale;  // the banner has its own Reload button
    closeDialog(dlg);
  }));
  document.addEventListener("htmx:beforeRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (!(elt instanceof Element) || elt.closest("#pe-modal")) return;
    if (elt.getAttribute("hx-target") !== "#pe-modal-body") return;
    const body = document.getElementById("pe-modal-body");
    const dlg = document.getElementById("pe-modal");
    if (!body || !dlg) return;
    const menu = elt.closest("details[open]");
    if (menu) menu.open = false;
    if (elt.hasAttribute("data-pe-quiet")) return;  // the answer may be a page: opens only with a password step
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
    if (!(t instanceof Element) || t.id !== "pe-modal-body") return;
    const dlg = document.getElementById("pe-modal");
    if (t.querySelector("[data-pe-refresh]")) dlg.dataset.peStale = "1";
    openDialog(dlg);
  });
  document.addEventListener("htmx:afterSettle", (e) => {
    // portal.js puts the show-password button around the field, which takes the focus away
    const t = e.detail && e.detail.target;
    const dlg = document.getElementById("pe-modal");
    if (t instanceof Element && t.id === "pe-modal-body" && dlg && dlg.open && !t.contains(document.activeElement)) openDialog(dlg);
  });
  // form[data-pw-form] (a form that is a page): its Save found the password too old. After the password it
  // is sent again as it stands, with the new signed issue time (apps/portal/password_step.py)
  document.addEventListener("peGateOpen", (e) => {
    const form = document.querySelector("form[data-pw-form]");
    if (!form || !e.detail || !e.detail.issued) return;
    form.elements.issued.value = e.detail.issued;
    setTimeout(() => form.requestSubmit(), 0);  // after the password's own request has ended
  });
  document.addEventListener("peModalClose", () => closeDialog(document.getElementById("pe-modal")));
  // the photo strip stays where it was scrolled when its panel is answered (move, remove, alt text)
  let stripLeft = 0;
  document.addEventListener("htmx:beforeSwap", (e) => {
    const t = e.detail && e.detail.target;
    if (!(t instanceof Element) || t.id !== "panel-images") return;
    const strip = t.querySelector(".p-thumbs");
    stripLeft = strip ? strip.scrollLeft : 0;
  });
  document.addEventListener("htmx:afterSettle", () => {
    if (!stripLeft) return;
    const strip = document.querySelector("#panel-images .p-thumbs");
    if (strip) strip.scrollLeft = stripLeft;
    stripLeft = 0;
  });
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
    if (dlg && reopen.failed) openDialog(dlg, reopen.focus);
    reopen = null;
    lockPage();
  });

  /* ---- option dialog ([data-pv-dlg]: add and edit are the same) ----
     A tile ([data-pv-preset]) fills the names and shows its chips; a chip adds its value as a row, or takes
     the row away (not one a variant uses: it has no remove button). Enter goes to the next row; "Rosso, Blu"
     typed or pasted becomes rows. Nothing is saved before the button at the bottom: Cancel puts the rows
     back, and what was typed stays when the server refuses the form. */
  const same = (a, b) => a.trim().toLowerCase() === b.trim().toLowerCase();
  const pvRows = (dlg) => Array.from(dlg.querySelectorAll("[data-pv-rows] > li"));
  const pvCell = (row, name) => row.querySelector(`input[name="${name}"]`);
  const pvEmpty = (row) => !pvCell(row, "value_it").value.trim() && !pvCell(row, "value_en").value.trim();
  function pvAddRow(dlg, it, en, id) {
    let row = it && !id ? pvRows(dlg).find((r) => pvEmpty(r) && !pvCell(r, "value_id").value) : null;
    if (!row) {
      row = dlg.querySelector("[data-pv-blank]").content.firstElementChild.cloneNode(true);
      dlg.querySelector("[data-pv-rows]").append(row);
    }
    pvCell(row, "value_id").value = id || "";
    pvCell(row, "value_it").value = it || "";
    pvCell(row, "value_en").value = en || "";
    return row;
  }
  function pvLockNote(dlg, row) {  // why a value with a lock stays, and what to do; no row: hide it
    const note = dlg.querySelector("[data-pv-locknote]");
    if (!note) return;
    note.hidden = !row;
    if (!row) return;
    note.querySelector("[data-pv-lockname]").textContent = pvCell(row, "value_en").value || pvCell(row, "value_it").value;
    note.scrollIntoView({ block: "nearest" });
  }
  function pvDropRow(dlg, row) {
    if (!row.querySelector("[data-pv-drop]")) { pvLockNote(dlg, row); return; }  // a variant uses it
    if (pvRows(dlg).length === 1) pvAddRow(dlg);
    row.remove();
  }
  /* "Rosso=Red, Blu" → one row per value, starting with the row it was typed in */
  function pvSplit(dlg, row, text) {
    const parts = text.split(/[,;\n]/).map((v) => v.trim()).filter(Boolean);
    const [it, en] = (parts.shift() || "").split("=");
    pvCell(row, "value_it").value = it.trim();
    if (en) pvCell(row, "value_en").value = en.trim();
    let last = row;
    parts.forEach((v) => { const [a, b] = v.split("="); last = pvAddRow(dlg, a.trim(), (b || "").trim()); });
    if (/[,;\n]\s*$/.test(text)) last = pvRows(dlg).find(pvEmpty) || pvAddRow(dlg);
    pvCell(last, "value_it").focus();
  }
  function pvSync(dlg) {
    const its = pvRows(dlg).map((r) => pvCell(r, "value_it").value);
    dlg.querySelectorAll(".pv-sug").forEach((c) => c.setAttribute("aria-pressed", String(its.some((v) => same(v, c.dataset.it)))));
    const count = dlg.querySelector("[data-pv-count]");
    if (count) count.textContent = String(its.filter((v) => v.trim()).length);
    pvRows(dlg).forEach((row) => {  // the colour dot of a value whose name is a known colour
      const chip = Array.from(dlg.querySelectorAll(".pv-sug")).find((c) => c.querySelector(".pv-sw") && same(pvCell(row, "value_it").value, c.dataset.it));
      row.querySelectorAll(".pv-sw").forEach((dot) => dot.remove());
      if (chip) pvCell(row, "value_it").before(chip.querySelector(".pv-sw").cloneNode(true));
    });
    const name = pvCell(dlg, "name_it").value;
    const tiles = Array.from(dlg.querySelectorAll("[data-pv-preset]"));
    const hit = tiles.find((t) => t.dataset.it && same(t.dataset.it, name)) || (name.trim() ? tiles.find((t) => !t.dataset.it) : null);
    tiles.forEach((t) => t.setAttribute("aria-pressed", String(t === hit)));
    dlg.querySelectorAll("[data-pv-sugs]").forEach((g) => { g.hidden = !hit || g.dataset.pvSugs !== hit.dataset.pvPreset; });
  }
  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    const dlg = t && t.closest("[data-pv-dlg]");
    if (!dlg) return;
    const tile = t.closest("[data-pv-preset]");
    const chip = t.closest(".pv-sug");
    const drop = t.closest("[data-pv-drop]");
    const up = t.closest("[data-pv-up]");
    const lock = t.closest("[data-pv-lock]");
    pvLockNote(dlg, null);
    if (lock) { pvLockNote(dlg, lock.closest("li")); return; }
    if (tile) {
      pvCell(dlg, "name_it").value = tile.dataset.it;
      pvCell(dlg, "name_en").value = tile.dataset.en;
      if (!tile.dataset.it) pvCell(dlg, "name_it").focus();
    } else if (chip) {
      const row = pvRows(dlg).find((r) => same(pvCell(r, "value_it").value, chip.dataset.it));
      if (row) pvDropRow(dlg, row); else pvAddRow(dlg, chip.dataset.it, chip.dataset.en);
    } else if (drop) pvDropRow(dlg, drop.closest("li"));
    else if (up) { const li = up.closest("li"); if (li.previousElementSibling) li.previousElementSibling.before(li); up.focus(); }
    else if (t.closest("[data-pv-more]")) pvCell(pvAddRow(dlg), "value_it").focus();
    else return;
    pvSync(dlg);
  });
  document.addEventListener("input", (e) => {
    const t = e.target instanceof HTMLInputElement ? e.target : null;
    if (!t) return;
    const dlg = t.closest("[data-pv-dlg]");
    if (!dlg) return;
    const line = t.name === "value_it" && t.value.includes(",") && t.closest("[data-pv-rows] > li");
    if (line) pvSplit(dlg, line, t.value);  // a comma starts the next value
    pvSync(dlg);
  });
  document.addEventListener("keydown", (e) => {
    const t = e.target instanceof HTMLInputElement ? e.target : null;
    const row = t && t.closest("[data-pv-rows] > li");
    if (!row || e.key !== "Enter" || e.isComposing) return;
    e.preventDefault();
    if (pvEmpty(row)) return;
    const next = row.nextElementSibling || pvAddRow(row.closest("dialog"));
    pvCell(next, "value_it").focus();
  });
  document.addEventListener("paste", (e) => {
    const t = e.target instanceof HTMLInputElement ? e.target : null;
    const row = t && t.name === "value_it" && t.closest("[data-pv-rows] > li");
    const text = row && e.clipboardData ? e.clipboardData.getData("text") : "";
    if (!/[,;\n]/.test(text.trim())) return;
    e.preventDefault();
    const dlg = row.closest("dialog");
    pvSplit(dlg, row, t.value + text);
    pvSync(dlg);
  });
  // opened: the right tile and chips light up. Cancel or X: back to what the server sent.
  const pvClean = new WeakMap();
  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    const opener = t && t.closest("[data-pe-open]");
    const dlg = opener && document.getElementById(opener.dataset.peOpen);
    if (dlg && dlg.matches("[data-pv-dlg]")) {
      if (!pvClean.has(dlg)) pvClean.set(dlg, pvRows(dlg).map((r) => r.cloneNode(true)));
      pvSync(dlg);
    }
    const closing = t && t.closest("[data-pe-close]") && t.closest("[data-pv-dlg]");
    if (closing && pvClean.has(closing)) {
      closing.querySelector("form").reset();
      closing.querySelector("[data-pv-rows]").replaceChildren(...pvClean.get(closing).map((r) => r.cloneNode(true)));
    }
  });
  let pvTyped = null;  // the dialog as typed, kept while the server answers
  document.addEventListener("htmx:beforeSwap", (e) => {
    const t = e.detail && e.detail.target;
    if (!(t instanceof Element) || t.id !== "panel-variants") return;
    const dlg = t.querySelector("[data-pv-dlg][open]");
    const failed = e.detail.xhr && e.detail.xhr.status >= 400;
    pvTyped = dlg && failed ? {
      id: dlg.id, it: pvCell(dlg, "name_it").value, en: pvCell(dlg, "name_en").value,
      rows: pvRows(dlg).map((r) => ["value_it", "value_en", "value_id"].map((n) => pvCell(r, n).value)),
      known: Array.from(dlg.querySelectorAll('input[name="known"]')).map((i) => i.value),
    } : null;
  });
  document.addEventListener("htmx:afterSettle", () => {
    const typed = pvTyped;
    pvTyped = null;
    const dlg = typed && document.getElementById(typed.id);
    if (!dlg) return;
    pvClean.set(dlg, pvRows(dlg).map((r) => r.cloneNode(true)));
    pvCell(dlg, "name_it").value = typed.it;
    pvCell(dlg, "name_en").value = typed.en;
    const sent = new Map(pvRows(dlg).filter((r) => pvCell(r, "value_id").value).map((r) => [pvCell(r, "value_id").value, r]));
    dlg.querySelector("[data-pv-rows]").replaceChildren();
    typed.rows.forEach(([it, en, id]) => {
      const row = sent.get(id);  // the server's own row: it knows whether the value can go
      if (!row) { pvAddRow(dlg, it, en, id); return; }
      pvCell(row, "value_it").value = it;
      pvCell(row, "value_en").value = en;
      dlg.querySelector("[data-pv-rows]").append(row);
    });
    // a value a colleague added meanwhile: without its row the next Save would remove it
    sent.forEach((row, id) => { if (!typed.known.includes(id)) dlg.querySelector("[data-pv-rows]").append(row); });
    pvSync(dlg);
  });

  /* ---- IT | EN switch of the new-variant dialog (owner 2026-12-28) ----
     In a [data-lang-scope], a [data-lang-set] button shows the names in its language: elements and
     value chips with data-text-it / data-text-en. Only the text on screen changes; the values sent stay
     the same. */
  document.addEventListener("click", (e) => {
    const btn = e.target instanceof Element ? e.target.closest("[data-lang-set]") : null;
    const root = btn && btn.closest("[data-lang-scope]");
    if (!root) return;
    const lang = btn.dataset.langSet === "en" ? "en" : "it";
    root.querySelectorAll("[data-lang-set]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
    root.querySelectorAll("[data-text-" + lang + "]").forEach((el) => { el.textContent = el.getAttribute("data-text-" + lang); });
  });

  /* ---- settings guide ([data-help], owner 2026-12-29): EN | BN | IT shows one language panel; the
     choice is remembered on this device and used the next time a guide opens. */
  const HELP_KEY = "nr.help.lang";
  function helpShow(root, lang) {
    if (!root.querySelector('[data-help-panel="' + lang + '"]')) return;
    root.querySelectorAll("[data-help-lang]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.helpLang === lang)));
    root.querySelectorAll("[data-help-panel]").forEach((p) => { p.hidden = p.dataset.helpPanel !== lang; });
  }
  document.addEventListener("click", (e) => {
    const btn = e.target instanceof Element ? e.target.closest("[data-help-lang]") : null;
    const root = btn && btn.closest("[data-help]");
    if (!root) return;
    helpShow(root, btn.dataset.helpLang);
    try { localStorage.setItem(HELP_KEY, btn.dataset.helpLang); } catch (_) { /* private mode */ }
  });
  document.addEventListener("htmx:load", (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    let lang = null;
    try { lang = localStorage.getItem(HELP_KEY); } catch (_) { return; }
    if (!lang) return;
    const roots = el.matches("[data-help]") ? [el] : Array.from(el.querySelectorAll("[data-help]"));
    roots.forEach((r) => helpShow(r, lang));
  });

  /* ---- variant dialog ([data-vm]): a combination that has a variant already is dimmed on the chips, and
     choosing it shows a note (the server refuses it anyway). data-taken lists them as "value1-value2". */
  function vmSync(form) {
    const taken = new Set((form.dataset.taken || "").split(" ").filter(Boolean));
    const groups = ["value1", "value2"].map((n) => Array.from(form.querySelectorAll('input[name="' + n + '"]')));
    const pick = groups.map((g) => (g.find((i) => i.checked) || { value: "0" }).value);
    groups.forEach((g, at) => g.forEach((i) => {
      const combo = pick.slice();
      combo[at] = i.value;
      i.closest("label").classList.toggle("is-taken", taken.has(combo.join("-")));
    }));
    const note = form.querySelector("[data-vm-taken]");
    if (note) note.hidden = !taken.has(pick.join("-"));
  }
  document.addEventListener("change", (e) => {
    const form = e.target instanceof Element ? e.target.closest("form[data-vm]") : null;
    if (form) vmSync(form);
  });
  document.addEventListener("htmx:afterSwap", (e) => {
    const t = e.detail && e.detail.target;
    const form = t instanceof Element ? t.querySelector("form[data-vm]") : null;
    if (form) vmSync(form);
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

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initAll(document));
  else initAll(document);
})();
