/* Shop page: filter sheet (phones), 5 / 6 cards per row (desktop), price fields, busy state.
   Filtering itself is htmx (see templates/storefront/shop/page.html); the page also works as a
   plain GET form. Listeners sit on `document` so they survive an htmx history restore, which
   replaces the whole body. No inline scripts (CSP). */
(function () {
  "use strict";

  document.documentElement.classList.add("js");

  const COLS_KEY = "nr-shop-cols";
  const phone = window.matchMedia ? window.matchMedia("(max-width: 959px)") : null;
  let moreFrom = null; // number of cards before a "Show more" request

  const q = (sel) => document.querySelector(sel);

  function sheetOpen() {
    const side = q("#shop-side");
    return !!side && side.classList.contains("open");
  }

  function setSheet(open) {
    const side = q("#shop-side");
    const toggle = q("[data-open-filters]");
    if (!side) return;
    side.classList.toggle("open", open);
    document.body.classList.toggle("noscroll", open && !!(phone && phone.matches));
    if (toggle) toggle.setAttribute("aria-expanded", open ? "true" : "false");
    syncInert();
    if (open) {
      const close = side.querySelector("[data-close-filters]");
      close && close.focus();
    } else if (toggle && phone && phone.matches) {
      toggle.focus({ preventScroll: true });
    }
  }

  // A closed sheet sits off screen on phones: keep it out of the tab order.
  function syncInert() {
    const side = q("#shop-side");
    if (!side) return;
    const hidden = !!(phone && phone.matches) && !side.classList.contains("open");
    if (hidden) side.setAttribute("inert", ""); else side.removeAttribute("inert");
  }

  function setCols(cols, save) {
    const shop = q("#shop-filters");
    if (!shop) return;
    shop.dataset.cols = cols;
    document.querySelectorAll("[data-density] [data-cols]").forEach((b) => {
      b.setAttribute("aria-pressed", b.dataset.cols === cols ? "true" : "false");
      b.classList.toggle("on", b.dataset.cols === cols);
    });
    if (save) { try { localStorage.setItem(COLS_KEY, cols); } catch (_) { /* storage blocked */ } }
  }

  function init() {
    let saved = "5";
    try { saved = localStorage.getItem(COLS_KEY) === "6" ? "6" : "5"; } catch (_) { /* blocked */ }
    setCols(saved, false);
    syncInert();
  }

  document.addEventListener("click", (e) => {
    const t = e.target;
    if (!(t instanceof Element)) return;
    if (t.closest("[data-open-filters]")) { setSheet(true); return; }
    if (t.closest("[data-close-filters]")) { setSheet(false); return; }
    const cols = t.closest("[data-density] [data-cols]");
    if (cols) { setCols(cols.dataset.cols, true); return; }
    // "Show more": remember where the new cards start so the focus can move there
    if (t.closest("a[data-more]")) {
      moreFrom = document.querySelectorAll("#shop-grid .pc").length;
    }
    // "Show N products" closes the sheet; htmx has already refreshed the results
    const apply = t.closest("#show-btn");
    if (apply && phone && phone.matches && sheetOpen()) {
      e.preventDefault();
      setSheet(false);
    }
  });

  // A removable tag or a category picture changes the filter form in place; both are also links.
  function untick(tag) {
    const form = q("#shop-filters");
    const name = tag.dataset.untick;
    const fields = form ? Array.from(form.querySelectorAll(`input[name="${name}"]`)) : [];
    if (!fields.length || name === "q") return false;
    fields.forEach((f) => {
      if (f.type === "radio") f.checked = f.value === "";
      else if (!tag.dataset.value || f.value === tag.dataset.value) f.checked = false;
    });
    if (name === "price") form.querySelectorAll("input[name=min], input[name=max]").forEach((f) => { f.value = ""; });
    return true;
  }
  function syncCats() {
    const on = new Set(Array.from(document.querySelectorAll("#shop-filters input[name=cat]:checked")).map((i) => i.value));
    document.querySelectorAll(".shop-cat").forEach((a) => {
      const slug = a.dataset.cat;
      if (slug ? on.has(slug) : !on.size) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
    });
  }
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (!(t instanceof Element) || e.ctrlKey || e.metaKey || e.shiftKey || !window.htmx) return;
    const form = q("#shop-filters");
    const tag = t.closest("a[data-untick]");
    const cat = t.closest("a.shop-cat");
    if (!form || (!tag && !cat)) return;
    if (tag && !untick(tag)) return;
    if (cat) form.querySelectorAll("input[name=cat]").forEach((i) => { i.checked = i.value === cat.dataset.cat; });
    e.preventDefault();
    form.dispatchEvent(new Event("change", { bubbles: true }));
  });
  document.addEventListener("htmx:afterSettle", syncCats);

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && sheetOpen() && phone && phone.matches) setSheet(false);
  });

  // The custom price replaces the bucket (the server does the same); a bucket clears it.
  document.addEventListener("input", (e) => {
    const t = e.target;
    if (!(t instanceof HTMLInputElement)) return;
    if (t.name === "min" || t.name === "max") {
      document.querySelectorAll("#shop-filters input[name=price]").forEach((r) => {
        r.checked = r.value === "" && t.value !== "";
      });
    }
  });
  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t instanceof HTMLInputElement && t.name === "price" && t.checked) {
      document.querySelectorAll("#shop-filters input[name=min], #shop-filters input[name=max]")
        .forEach((i) => { i.value = ""; });
    }
  });

  // Enter in a price field submits the form (htmx catches the submit event); the sheet stays open.

  // Busy state for assistive tech while htmx loads results
  document.addEventListener("htmx:beforeRequest", (e) => {
    const res = q("#shop-results");
    if (res && e.detail.elt && e.detail.elt.id === "shop-filters") res.setAttribute("aria-busy", "true");
  });
  document.addEventListener("htmx:afterRequest", (e) => {
    const res = q("#shop-results");
    if (res && e.detail.elt && e.detail.elt.id === "shop-filters") res.removeAttribute("aria-busy");
  });
  document.addEventListener("htmx:afterSwap", () => {
    if (moreFrom === null) return;
    const links = document.querySelectorAll("#shop-grid .pc a.pc-link");
    const first = links[moreFrom];
    moreFrom = null;
    first && first.focus({ preventScroll: false });
  });

  if (phone && phone.addEventListener) phone.addEventListener("change", () => { setSheet(false); });
  document.addEventListener("htmx:historyRestore", init);
  init();
})();
