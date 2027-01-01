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
   The purchase RETURN form (plan-021) runs the same code in return mode (`data-return` on the form): a line is
   one purchase lot (`data-lot`), the rate is read-only, the stepper is capped by the lot and by the free
   units of the product, the credit total shows the sum as its hint and warns above 1.25 x the sum.
   No inline JS, no eval; HTMX loads the line and find fragments. Markup: templates/portal/purchases/ and
   templates/portal/purchase_returns/. */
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

  /* ---- return mode: the most a line may take = the smaller of the lot's units and the product's free
     units minus what the other lines of the same product take (never below 1: the server has the last say) ---- */
  const isReturn = () => Boolean(form && form.hasAttribute("data-return"));
  function qtyOf(li) {
    const v = li.querySelector("[data-qty]").value;
    return /^\d{1,5}$/.test(v) ? Number(v) : 0;
  }
  function maxFor(li) {
    if (!isReturn()) return MAX_QTY;
    let cap = Number(li.dataset.lotMax);
    if (!Number.isFinite(cap)) cap = MAX_QTY;
    const free = Number(li.dataset.variantFree);
    if (Number.isFinite(free)) {
      let others = 0;
      activeLines().forEach((o) => {
        if (o !== li && o.dataset.variant === li.dataset.variant) others += qtyOf(o);
      });
      cap = Math.min(cap, free - others);
    }
    return Math.max(1, Math.min(MAX_QTY, cap));
  }
  function clampQty(li) {
    const input = li.querySelector("[data-qty]");
    if (!/^\d{1,5}$/.test(input.value)) return;
    const max = maxFor(li);
    if (Number(input.value) > max) input.value = String(max);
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
    if (isReturn()) refreshCreditTotal(sum);
  }

  /* ---- return form: the credit total's hint is the sum; a typed total far above it is flagged ---- */
  function refreshCreditTotal(sum) {
    const input = form.querySelector("[data-credit-total]");
    if (input) input.placeholder = (sum / 100).toFixed(2);
    const excl = form.querySelector("[data-credit-excl]");
    if (excl) excl.hidden = !activeLines().some((li) => li.hasAttribute("data-excl-vat"));
    const warn = form.querySelector("[data-credit-warn]");
    if (warn) {
      const typed = input ? parseCents(input.value) : null;
      warn.hidden = !(typed !== null && sum > 0 && typed * 100 > 125 * sum);
    }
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
      const li = step.closest("[data-line]");
      const input = li.querySelector("[data-qty]");
      const now = /^\d{1,5}$/.test(input.value) ? Number(input.value) : 0;
      input.value = String(Math.min(maxFor(li), Math.max(1, now + Number(step.dataset.step))));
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
    if (el.matches("[data-qty]") && isReturn()) {
      e.preventDefault(); // the rate is read-only: Enter goes straight to the sheet for the next lot
      clampQty(el.closest("[data-line]"));
      refreshTotals();
      openFind(el);
    } else if (el.matches("[data-qty]")) {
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
    if (t && t.matches("[data-qty], [data-rate], [data-credit-total]") && t.closest("[data-purchase-form]")) refreshTotals();
  });
  // return mode: a typed quantity above the cap is brought back when the field is left
  document.addEventListener("change", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (!t || !t.matches("[data-qty]") || !current() || !isReturn()) return;
    clampQty(t.closest("[data-line]"));
    refreshTotals();
  });

  /* ---- a picked product: no second line for the same variant ---- */
  document.addEventListener("htmx:beforeRequest", (e) => {
    const elt = e.detail && e.detail.elt;
    if (!elt || !elt.matches || !elt.matches("[data-pfind-pick]") || !current()) return;
    // a purchase form has one line per product, a return form one per purchase lot
    const same = isReturn()
      ? activeLines().find((li) => li.dataset.lot === elt.dataset.lot)
      : activeLines().find((li) => li.dataset.variant === elt.dataset.variant);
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
      if (added && isReturn()) clampQty(added);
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
      // the supplier was added: the reply replaced the field, so focus the new dropdown (combo.js has
      // already built it on htmx:afterSwap; the select itself is hidden inside it)
      const select = document.getElementById("supplier-select");
      const box = select && select.closest(".p-combo");
      const target = (box && box.querySelector(".p-combo-input")) || select;
      if (target) target.focus({ preventScroll: true });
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
    if (!(e.target instanceof Element) || e.target.id !== "supplier-select" || !current()) return;
    refreshCredit();
    if (isReturn()) {
      // another supplier's stock: the lines go, the sheet lists the new supplier's lots
      lines.innerHTML = "";
      refreshTotals();
      const search = sheet && sheet.querySelector("[data-pfind-input]");
      if (search && window.htmx) window.htmx.trigger(search, "search");
    }
  });

  // a new purchase page (first load, or opened without a reload): show its totals
  refreshTotals();
  document.addEventListener("htmx:load", (e) => {
    if (e.target instanceof Element && e.target.querySelector("[data-purchase-form]")) refreshTotals();
  });
})();

/* Owner screens (plan-004 Build B): the product picker sheet and the adjustment mode panes.
   Markup: templates/portal/{adjustments,damaged,stock}/. */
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

/* In-page dialogs (plan-019 Confirm purchase): a link `a[data-dialog="<id>"]` opens the sheet with
   that id (`[data-dialog-box]`, markup like the purchase form's sheets) instead of its own page.
   Without JS, or when the sheet is not on the page, the link opens its page as before. The link
   carries hx-boost="false" so htmx never loads that page first. */
(function () {
  "use strict";
  if (window.__nrStockDialog) return;
  window.__nrStockDialog = true;

  let opener = null;
  const openBox = () => document.querySelector("[data-dialog-box]:not([hidden])");

  function show(box, trigger) {
    opener = trigger;
    box.hidden = false;
    nrSheetNoScroll(true);
    const first = box.querySelector("[data-dialog-focus]") || box.querySelector("button");
    if (first) first.focus();
  }
  function hide(box, giveFocusBack) {
    box.hidden = true;
    nrSheetNoScroll(false);
    if (giveFocusBack && opener && document.contains(opener)) opener.focus({ preventScroll: true });
    opener = null;
  }

  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    const trigger = t.closest("a[data-dialog]");
    if (trigger) {
      const box = document.getElementById(trigger.dataset.dialog);
      // a new tab / window keeps the link's own page
      if (!box || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      show(box, trigger);
      return;
    }
    const close = t.closest("[data-dialog-close]");
    const box = close && close.closest("[data-dialog-box]");
    if (box) { e.preventDefault(); hide(box, true); }
  });

  document.addEventListener("keydown", (e) => {
    const box = openBox();
    if (!box) return;
    if (e.key === "Escape") { e.preventDefault(); hide(box, true); return; }
    if (e.key !== "Tab") return;
    // focus stays inside the open dialog (aria-modal)
    const items = Array.from(box.querySelectorAll("a[href], button, input:not([type=hidden]), select, textarea"))
      .filter((el) => !el.disabled && el.offsetParent !== null);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (!box.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });

  // a page change never keeps an open dialog in the saved history copy, nor the scroll lock
  document.addEventListener("htmx:beforeHistorySave", () => {
    const box = openBox();
    if (box) hide(box, false);
  });
  document.addEventListener("htmx:afterSettle", () => {
    if (!document.querySelector(".s-sheet:not([hidden])") && document.body.classList.contains("s-noscroll")) {
      nrSheetNoScroll(false);
    }
  });
})();

/* New supplier (the dialog on the supplier list, templates/portal/suppliers/_new_dialog.html, and the page
   templates/portal/suppliers/form.html): the round badge of a [data-sup-new] form shows the initials of the
   name while it is typed, the same rule as the list (apps/portal/stock/views_suppliers.py _initials); a box
   with an error drops it once it is typed in. */
(function () {
  if (window.__nrSupInitials) return;
  window.__nrSupInitials = true;
  function initials(name) {
    const words = String(name || "").replace(/-/g, " ").split(/\s+/).filter((w) => /^[\p{L}\p{N}]/u.test(w));
    if (!words.length) return "";
    if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
    return (words[0][0] + words[1][0]).toUpperCase();
  }
  function paint(form) {
    const badge = form.querySelector("[data-sup-initials]");
    const input = form.querySelector("[name='name']");
    if (!badge || !input) return;
    const text = initials(input.value);
    const letters = badge.querySelector("[data-sup-letters]");
    if (letters) letters.textContent = text;
    badge.classList.toggle("has-letters", text !== "");
  }
  const paintAll = () => document.querySelectorAll("[data-sup-new]").forEach(paint);
  document.addEventListener("input", (e) => {
    const form = e.target.closest ? e.target.closest("[data-sup-new]") : null;
    if (!form) return;
    if (e.target.matches("[name='name']")) paint(form);
    // a box being fixed drops its old error (the server checks it again on save)
    const fld = e.target.closest(".fld.has-error");
    if (fld) {
      fld.classList.remove("has-error");
      fld.querySelectorAll(".err").forEach((el) => el.remove());
    }
  });
  document.addEventListener("htmx:load", paintAll);
  if (document.readyState !== "loading") paintAll();
  else document.addEventListener("DOMContentLoaded", paintAll);
})();

/* The supplier page opens in view mode (owner 2026-12-22): Edit turns the Details card into the form
   in place (the page's is-editing class shows the boxes and Save, hides the values and Edit); Cancel
   puts the saved values back and shows them again. No request: the form is already in the page. A
   form sent back with errors comes open, and its Cancel is a link that loads the saved values. */
(function () {
  if (window.__nrSupEdit) return;
  window.__nrSupEdit = true;
  const fine = window.matchMedia("(pointer: fine)");
  document.addEventListener("click", (e) => {
    const el = e.target instanceof Element ? e.target : null;
    const edit = el && el.closest("[data-sup-edit]");
    const cancel = el && el.closest("[data-sup-cancel]");
    const page = (edit || cancel) && (edit || cancel).closest("[data-sup-page]");
    if (!page) return;
    const card = page.querySelector("[data-sup-details]");
    if (edit) {
      page.classList.add("is-editing");
      // a mouse goes to the name box; on a phone the keyboard waits until a box is tapped
      const name = page.querySelector("#supplier-form [name='name']");
      if (fine.matches && name) {
        name.focus({ preventScroll: true });
        name.setSelectionRange(name.value.length, name.value.length);
      } else if (card) {
        card.focus({ preventScroll: true });
      }
      if (card) card.scrollIntoView({ block: "nearest" });
      return;
    }
    const form = page.querySelector("#supplier-form");
    if (form) form.reset();
    page.querySelectorAll("#supplier-form .fld.has-error").forEach((fld) => {
      fld.classList.remove("has-error");
      fld.querySelectorAll(".err").forEach((n) => n.remove());
    });
    page.classList.remove("is-editing");
    const again = page.querySelector("[data-sup-edit]");
    if (again) again.focus({ preventScroll: true });
  });
  // the edit form: a box being fixed drops its old error, as on the new supplier form
  document.addEventListener("input", (e) => {
    const el = e.target instanceof Element ? e.target : null;
    const fld = el && el.closest("[data-sup-page] #supplier-form .fld.has-error");
    if (!fld) return;
    fld.classList.remove("has-error");
    fld.querySelectorAll(".err").forEach((n) => n.remove());
  });
})();

/* Write off / repair of damaged stock (dialog and full page): the stepper stays between 1 and the units
   left, "All" fills it, the value follows, and a ready reason writes the note. */
(function () {
  "use strict";
  const euro = new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" });

  function refresh(box) {
    const input = box.querySelector("input[name=qty]");
    const max = Number(box.dataset.daMax);
    const n = /^\d{1,5}$/.test(input.value) ? Number(input.value) : 0;
    box.querySelector("[data-da-sum]").textContent = euro.format((n * Number(box.dataset.daCents)) / 100);
    box.querySelector("[data-da-step='-1']").disabled = n <= 1;
    box.querySelector("[data-da-step='1']").disabled = n >= max;
    const all = box.querySelector("[data-da-all]");
    if (all) all.disabled = n === max;
  }
  function chips(form) {
    const note = form.querySelector("textarea[name=note]");
    form.querySelectorAll("[data-da-note]").forEach((chip) => {
      chip.setAttribute("aria-pressed", String(chip.dataset.daNote === note.value.trim()));
    });
  }

  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    const step = t && t.closest("[data-da-step], [data-da-all]");
    if (step) {
      const box = step.closest("[data-da]");
      const input = box.querySelector("input[name=qty]");
      const max = Number(box.dataset.daMax);
      const now = /^\d{1,5}$/.test(input.value) ? Number(input.value) : 0;
      const next = step.hasAttribute("data-da-all") ? max : now + Number(step.dataset.daStep);
      input.value = String(Math.min(max, Math.max(1, next)));
      refresh(box);
      return;
    }
    const chip = t && t.closest("[data-da-note]");
    if (!chip) return;
    chip.form.querySelector("textarea[name=note]").value = chip.dataset.daNote;
    chips(chip.form);
  });
  document.addEventListener("input", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    const box = t && t.closest("[data-da]");
    if (box) refresh(box);
    else if (t && t.form && t.form.querySelector("[data-da]")) chips(t.form);
  });
  document.addEventListener("htmx:load", (e) => {
    if (!(e.target instanceof Element)) return;
    e.target.querySelectorAll("[data-da]").forEach((box) => {
      refresh(box);
      chips(box.closest("form"));
    });
  });
})();
