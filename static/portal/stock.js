/* Loaded on every portal page (static/portal/base.html). Pages change without a reload (D0011), so the
   document listeners below are registered once and act on the page that is showing now; elements are
   looked up when they are used, never kept from an earlier page. */

/* Lock the page under an open sheet without a sideways jump: the body is padded by the width of the
   scrollbar that overflow:hidden removes (stock.css body.s-noscroll). */
function nrSheetNoScroll(on) {
  const body = document.body;
  if (on && !body.classList.contains("s-noscroll")) {
    const sbw = window.innerWidth - document.documentElement.clientWidth;
    document.documentElement.style.setProperty("--s-sbw", `${Math.max(0, sbw)}px`);
  }
  body.classList.toggle("s-noscroll", on);
}

/* Purchase form behaviour (plan-004): find sheet, quantity steppers, add / remove lines, Enter key flow,
   quick-supplier sheet, and the display-only totals (owner only: the form has data-totals).
   No inline JS, no eval; HTMX loads the line and find fragments. Markup: templates/portal/purchases/. */
(function () {
  "use strict";
  if (window.__nrStockPurchase) return;
  window.__nrStockPurchase = true;

  // the purchase page: the form with its line list (the find sheet sits outside the form)
  let form = null;
  let sheet = null;
  let lines = null;
  function current() {
    form = document.querySelector("[data-purchase-form]");
    lines = document.getElementById("pl-lines");
    sheet = document.getElementById("pfind");
    return Boolean(form && lines);
  }
  // the quick-add reply swaps this element out of band, so it is looked up each time
  const quickSheet = () => document.getElementById("supplier-quick");

  const MAX_QTY = 99999;
  let opener = null;

  function lockScroll() {
    const q = quickSheet();
    nrSheetNoScroll(Boolean((sheet && !sheet.hidden) || (q && !q.hidden)));
  }

  function setOpen(box, open, focusSel) {
    if (!box) return;
    box.hidden = !open;
    lockScroll();
    if (open) {
      const el = focusSel && box.querySelector(focusSel);
      if (el) el.focus();
    } else if (opener && document.contains(opener)) {
      opener.focus({ preventScroll: true });
    }
  }

  /* ---- find sheet ---- */
  function openFind(trigger) {
    opener = trigger || null;
    setOpen(sheet, true, "[data-pfind-input]");
  }
  function closeFind() { setOpen(sheet, false); }

  function activeLines() {
    return Array.from(lines.querySelectorAll("[data-line]")).filter((li) => !li.classList.contains("is-removed"));
  }

  /* ---- money display (owner only), integer cents, never floats for the sum ---- */
  function parseCents(text) {
    let t = String(text || "").trim().replace(/\s/g, "");
    if (!t) return null;
    if (/^\d{1,3}(\.\d{3})+,\d{1,2}$/.test(t)) t = t.replace(/\./g, "").replace(",", ".");
    else if (/^\d+,\d{1,2}$/.test(t)) t = t.replace(",", ".");
    // "1,240" alone is ambiguous (1240 or 1.24): the server refuses it, so no preview either
    else if (/^\d{1,3}(,\d{3}){2,}$/.test(t) || /^\d{1,3}(,\d{3})+\.\d{1,2}$/.test(t)) t = t.replace(/,/g, "");
    if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
    const [whole, frac = ""] = t.split(".");
    return Number(whole) * 100 + Number((frac + "00").slice(0, 2));
  }
  function eur(cents) {
    const neg = cents < 0 ? "-" : "";
    const abs = Math.abs(cents);
    const whole = String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return neg + "€" + whole + "." + String(abs % 100).padStart(2, "0");
  }
  function refreshTotals() {
    if (!current()) return;
    // how many products the purchase has (every viewer); the money below is the owner's only
    const count = document.querySelector("[data-line-count]");
    if (count) count.textContent = String(activeLines().length);
    if (!form.hasAttribute("data-totals")) return;
    let sum = 0;
    lines.querySelectorAll("[data-line]").forEach((li) => {
      const out = li.querySelector("[data-line-total]");
      const qty = Number(li.querySelector("[data-qty]").value);
      const cents = parseCents(li.querySelector("[data-rate]").value);
      const ok = Number.isInteger(qty) && qty > 0 && cents !== null;
      if (out) out.textContent = ok ? eur(qty * cents) : "—";
      if (ok && !li.classList.contains("is-removed")) sum += qty * cents;
    });
    // the card's total and the copy in the sticky header (outside the form)
    document.querySelectorAll("[data-grand-total], [data-head-total]").forEach((el) => {
      el.textContent = eur(sum);
    });
  }

  /* ---- focus trap: Tab stays inside an open sheet (aria-modal) ---- */
  function openSheet() {
    const q = quickSheet();
    if (q && !q.hidden) return q;
    return sheet && !sheet.hidden ? sheet : null;
  }
  function trapTab(e) {
    const box = openSheet();
    if (!box || e.key !== "Tab") return;
    const items = Array.from(
      box.querySelectorAll("a[href], button, input, select, textarea, [tabindex]:not([tabindex='-1'])")
    ).filter((el) => !el.disabled && !el.hidden && el.offsetParent !== null);
    if (!items.length) { e.preventDefault(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (!box.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  /* ---- clicks ---- */
  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (!t || !current()) return;
    const open = t.closest("[data-pfind-open]");
    if (open) { openFind(open); return; }
    if (t.closest("[data-pfind-close]")) { closeFind(); return; }
    const qopen = t.closest("[data-quick-open]");
    if (qopen) { opener = qopen; setOpen(quickSheet(), true, "input[name=name]"); return; }
    if (t.closest("[data-quick-close]")) { setOpen(quickSheet(), false); return; }
    const step = t.closest("[data-step]");
    if (step && lines.contains(step)) {
      const input = step.closest("[data-line]").querySelector("[data-qty]");
      const now = /^\d{1,5}$/.test(input.value) ? Number(input.value) : 0;
      input.value = String(Math.min(MAX_QTY, Math.max(1, now + Number(step.dataset.step))));
      refreshTotals();
      return;
    }
    const rm = t.closest("[data-line-remove]");
    if (rm && lines.contains(rm)) {
      const li = rm.closest("[data-line]");
      const flag = li.querySelector("[data-remove-flag]");
      if (li.hasAttribute("data-existing") && flag) {
        const on = flag.value !== "1";
        flag.value = on ? "1" : "0";
        li.classList.toggle("is-removed", on);
      } else {
        li.remove();
      }
      refreshTotals();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (!current()) return;
    trapTab(e);
    if (e.key === "Escape") {
      const q = quickSheet();
      // preventDefault: a search box would otherwise also clear its text, and the stale results stay
      if (q && !q.hidden) { e.preventDefault(); setOpen(q, false); }
      else if (sheet && !sheet.hidden) { e.preventDefault(); closeFind(); }
      return;
    }
    if (e.key !== "Enter") return;
    const el = e.target;
    if (!(el instanceof HTMLInputElement) || !form.contains(el)) return;
    if (el.matches("[data-qty]")) {
      e.preventDefault(); // the rate may be typed in already (the owner's last rate): typing replaces it
      const rate = el.closest("[data-line]").querySelector("[data-rate]");
      rate.focus();
      rate.select();
    } else if (el.matches("[data-rate]") && el.closest("[data-line]").querySelector("[data-sale]")) {
      e.preventDefault(); // the owner's line: rate -> selling price
      const sale = el.closest("[data-line]").querySelector("[data-sale]");
      sale.focus();
      sale.select();
    } else if (el.matches("[data-rate], [data-sale]")) {
      e.preventDefault(); // never submits: it opens the sheet for the next product
      openFind(el);
    }
  });

  document.addEventListener("input", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (t && t.matches("[data-qty], [data-rate]") && t.closest("[data-purchase-form]")) refreshTotals();
  });

  /* ---- a picked product: no second line for the same variant ---- */
  document.addEventListener("htmx:beforeRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (!elt || !elt.matches || !elt.matches("[data-pfind-pick]") || !current()) return;
    const same = activeLines().find((li) => li.dataset.variant === elt.dataset.variant);
    if (!same) return;
    e.preventDefault();
    elt.disabled = false;
    closeFind();
    same.querySelector("[data-qty]").focus();
  });

  document.addEventListener("htmx:afterSwap", (e) => {
    const target = e.detail && e.detail.target;
    if (target && target.id === "pl-lines" && current()) {
      closeFind();
      const added = lines.lastElementChild;
      const qty = added && added.querySelector("[data-qty]");
      if (qty) { qty.focus(); qty.select(); }
      refreshTotals();
    }
  });

  /* ---- the quick-supplier reply replaces #supplier-field; close the sheet unless it came back open ---- */
  let quickPending = false;
  document.addEventListener("htmx:beforeRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (elt && elt.closest && elt.closest("#supplier-quick")) quickPending = true;
  });
  document.addEventListener("htmx:afterSettle", () => {
    if (!current()) { quickPending = false; return; }
    lockScroll();
    const q = quickSheet();
    if (q && !q.hidden) {
      const input = q.querySelector("input[name=name]");
      if (input && q.querySelector(".err")) input.focus();
    } else if (quickPending) {
      // the supplier was added: the reply replaced the select, so focus the new one
      const select = document.getElementById("supplier-select");
      if (select) select.focus({ preventScroll: true });
      refreshCredit();
    }
    quickPending = false;
  });

  /* ---- owner: the "supplier credit will be used" hint follows the chosen supplier (htmx fragment) ---- */
  function refreshCredit() {
    const box = document.getElementById("supplier-credit");
    if (box && window.htmx) window.htmx.trigger(box, "supplier-changed");
  }
  document.addEventListener("change", (e) => {
    if (e.target instanceof Element && e.target.id === "supplier-select" && current()) refreshCredit();
  });

  // a new purchase page (first load, or opened without a reload): show its totals
  refreshTotals();
  document.addEventListener("htmx:load", (e) => {
    if (e.target instanceof Element && e.target.querySelector("[data-purchase-form]")) refreshTotals();
  });
})();

/* Owner screens (plan-004 Build B): the product picker sheet, the adjustment mode panes and the
   credit prefill of "To supplier". Markup: templates/portal/{adjustments,damaged,stock}/. */
(function () {
  "use strict";
  if (window.__nrStockOwner) return;
  window.__nrStockOwner = true;

  /* ---- product picker sheet (pages with data-pick-page) ---- */
  let opener = null;
  function pickSheet() {
    return document.querySelector("[data-pick-page]") ? document.getElementById("pfind") : null;
  }
  const setOpen = (sheet, open) => {
    sheet.hidden = !open;
    nrSheetNoScroll(open);
    if (open) {
      const input = sheet.querySelector("[data-pfind-input]");
      if (input) input.focus();
    } else if (opener && document.contains(opener)) {
      opener.focus({ preventScroll: true });
    }
  };

  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    const sheet = t && pickSheet();
    if (!sheet) return;
    const open = t.closest("[data-pfind-open]");
    if (open) { opener = open; setOpen(sheet, true); return; }
    if (t.closest("[data-pfind-close]")) setOpen(sheet, false);
  });

  document.addEventListener("keydown", (e) => {
    const sheet = pickSheet();
    if (!sheet || sheet.hidden) return;
    if (e.key === "Escape") { e.preventDefault(); setOpen(sheet, false); return; }
    if (e.key !== "Tab") return;
    const items = Array.from(
      sheet.querySelectorAll("a[href], button, input, select, textarea, [tabindex]:not([tabindex='-1'])")
    ).filter((el) => !el.disabled && !el.hidden && el.offsetParent !== null);
    if (!items.length) { e.preventDefault(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (!sheet.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });

  /* ---- adjustment modes: show the panes of the chosen mode ---- */
  function applyMode(modeForm) {
    const picked = modeForm.querySelector("input[name=mode]:checked");
    const mode = picked ? picked.value : "count";
    modeForm.querySelectorAll("[data-modes]").forEach((pane) => {
      pane.hidden = !pane.dataset.modes.split(" ").includes(mode);
    });
  }
  document.addEventListener("change", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    const modeForm = t && t.matches("input[name=mode]") ? t.closest("[data-mode-form]") : null;
    if (modeForm) applyMode(modeForm);
  });

  /* ---- "To supplier": the hint shows units x unit cost; the field itself stays empty ---- */
  document.addEventListener("input", (e) => {
    const qty = e.target instanceof HTMLInputElement && e.target.name === "qty" ? e.target : null;
    const creditForm = qty && qty.closest("[data-credit-form]");
    if (!creditForm) return;
    const hint = creditForm.querySelector("[data-credit-amount]");
    const unit = /^(\d+)(?:\.(\d{1,2}))?$/.exec(creditForm.dataset.unitCost || "");
    if (!hint || !unit) return;
    const unitCents = Number(unit[1]) * 100 + Number(((unit[2] || "") + "00").slice(0, 2));
    const n = /^\d{1,5}$/.test(qty.value) ? Number(qty.value) : null;
    if (n === null) return;
    const cents = n * unitCents;
    hint.textContent = "€" + Math.floor(cents / 100).toLocaleString("en-US") + "." + String(cents % 100).padStart(2, "0");
  });

  // first load and every new page or fragment: the panes of the checked mode
  function initModes(root) {
    const forms = root.querySelectorAll ? Array.from(root.querySelectorAll("[data-mode-form]")) : [];
    if (root instanceof Element && root.matches("[data-mode-form]")) forms.push(root);
    forms.forEach(applyMode);
  }
  initModes(document);
  document.addEventListener("htmx:load", (e) => initModes(e.target));
})();

(function () {
  "use strict";
  /* after a refused save the message is read out and brought into view (once per message) */
  function showAlert() {
    const alertBox = document.querySelector("#s-rates-alert");
    if (!alertBox || alertBox.dataset.shown) return;
    alertBox.dataset.shown = "1";
    alertBox.setAttribute("tabindex", "-1");
    alertBox.scrollIntoView({ block: "center" });
    alertBox.focus({ preventScroll: true });
  }
  if (window.__nrStockAlert) return;
  window.__nrStockAlert = true;
  showAlert();
  document.addEventListener("htmx:load", showAlert);
})();
