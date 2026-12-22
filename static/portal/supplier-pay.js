/* Pay supplier (plan-020): the amount, the ticked purchases and the part placed on each. Loaded on every
   portal page by the base; the listeners are registered once on the document and act on the page that
   is showing now (pages change without a reload, D0011). Markup: templates/portal/suppliers/pay.html.
   Money is integer cents all the way; the server checks every value again.

   The rules (AC4, AC9) follow apps.stock.rules.spread_oldest_first:
   - typing the amount spreads it oldest first (each row gets min(its due, what is left)), unless a row
     was typed by hand: then the "Spread again" button does it;
   - with an amount typed, ticking a row fills min(its due, what is left); with nothing left it is ticked
     at 0 and the line turns red. The typed amount never changes by a tick;
   - with no amount typed, a tick fills the full due and the amount becomes the sum of the ticked parts;
   - unticking clears the row; a row amount may be typed (0 < x <= its due);
   - an amount above the placed sum is fine: the rest goes to credit;
   - "Pay all" types the sum of every listed due and spreads it again (it is hidden while nothing is due).
   Without this script the server's own spread is on the page and the form still posts. */
(function () {
  "use strict";
  if (window.__nrSupplierPay) return;
  window.__nrSupplierPay = true;

  function parseCents(text) {
    let t = String(text || "").trim().replace(/\s/g, "");
    if (!t) return null;
    if (/^\d{1,3}(\.\d{3})+,\d{1,2}$/.test(t)) t = t.replace(/\./g, "").replace(",", ".");
    else if (/^\d+,\d{1,2}$/.test(t)) t = t.replace(",", ".");
    else if (/^\d{1,3}(,\d{3}){2,}$/.test(t) || /^\d{1,3}(,\d{3})+\.\d{1,2}$/.test(t)) t = t.replace(/,/g, "");
    if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
    const [whole, frac = ""] = t.split(".");
    return Number(whole) * 100 + Number((frac + "00").slice(0, 2));
  }
  function eur(cents) {
    const abs = Math.abs(cents);
    return "€" + String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ",") + "." + String(abs % 100).padStart(2, "0");
  }
  function plain(cents) {
    return Math.floor(cents / 100) + "." + String(cents % 100).padStart(2, "0");
  }

  const roots = () => Array.from(document.querySelectorAll("[data-spay]"));
  const rootOf = (el) => (el && el.closest ? el.closest("[data-spay]") : null);
  const amountEl = (root) => root.querySelector("[data-spay-amount]");
  const rowsOf = (root) => Array.from(root.querySelectorAll("[data-spay-row]"));
  const tickOf = (row) => row.querySelector("[data-spay-tick]");
  const partOf = (row) => row.querySelector("[data-spay-part]");
  const dueOf = (row) => Number(row.dataset.due);
  // a purchase that cannot be paid yet (excl. IVA, no bill total) has a disabled tick and no amount box
  const payable = (row) => Boolean(partOf(row)) && !tickOf(row).disabled;

  function amountCents(root) {
    return parseCents(amountEl(root).value);
  }
  function partCents(row) {
    const el = partOf(row);
    return el ? parseCents(el.value) : null;
  }
  function setPart(row, cents) {
    const el = partOf(row);
    if (el) el.value = cents === null ? "" : plain(cents);
  }
  // what the ticked rows hold now (a bad or empty box counts 0)
  function placedCents(root, except) {
    let sum = 0;
    rowsOf(root).forEach((row) => {
      if (row === except || !payable(row) || !tickOf(row).checked) return;
      sum += partCents(row) || 0;
    });
    return sum;
  }

  // the sum of the dues of every purchase that can be paid now
  function allCents(root) {
    return rowsOf(root).reduce((sum, row) => (payable(row) ? sum + dueOf(row) : sum), 0);
  }

  function spread(root) {
    let left = amountCents(root) || 0;
    rowsOf(root).forEach((row) => {
      if (!payable(row)) return;
      const part = Math.min(dueOf(row), left);
      left -= part;
      tickOf(row).checked = part > 0;
      setPart(row, part > 0 ? part : null);
    });
  }
  function followAuto(root) {
    if (root.dataset.auto !== "1") return;
    const sum = placedCents(root);
    amountEl(root).value = sum > 0 ? plain(sum) : "";
  }

  function text(root, key, values) {
    let out = root.getAttribute("data-t-" + key) || "";
    Object.keys(values).forEach((k) => { out = out.replace("{" + k + "}", values[k]); });
    return out;
  }

  function refresh(root) {
    const input = amountEl(root);
    const typed = input.value.trim() !== "";
    const amount = amountCents(root);
    const amountBad = typed && amount === null;
    const amt = amount || 0;
    let placed = 0;
    let bad = false;
    rowsOf(root).forEach((row) => {
      const on = payable(row) && tickOf(row).checked;
      const cents = partCents(row);
      const text0 = partOf(row) ? partOf(row).value.trim() : "";
      const wrong = on && (cents === null || cents <= 0 || cents > dueOf(row));
      const typoRow = !on && text0 !== "" && cents === null; // junk typed in a row that is not ticked
      row.classList.toggle("is-ticked", on);
      row.classList.toggle("is-bad", wrong || typoRow);
      if (on) placed += cents || 0;
      if (wrong) bad = true;
    });
    const left = amt - placed;
    const parts = [text(root, "placed", { placed: eur(placed), amount: eur(amt) })];
    if (left > 0) parts.push(text(root, "credit", { left: eur(left) }));
    else if (left < 0) parts.push(text(root, "over", { left: eur(-left) }));
    else parts.push(text(root, "left", { left: eur(0) }));
    const line = root.querySelector("[data-spay-line]");
    if (line) {
      line.textContent = parts.join(" · ");
      line.classList.toggle("is-bad", left < 0 || bad);
      line.classList.toggle("is-credit", left > 0 && !bad);
    }
    input.closest(".fld") && input.closest(".fld").classList.toggle("has-error", amountBad);
    const save = root.querySelector("[data-spay-save]");
    if (save) save.disabled = amountBad || amt <= 0 || left < 0 || bad;
    const again = root.querySelector("[data-spay-spread]");
    if (again) again.hidden = root.dataset.edited !== "1";
    const all = root.querySelector("[data-spay-all]");
    if (all) {
      const total = allCents(root);
      all.hidden = total <= 0;
      const label = all.querySelector("[data-spay-all-text]");
      if (label) label.textContent = text(root, "all", { amount: eur(total) });
      all.classList.toggle("is-on", total > 0 && amt === total && placed === total && !bad);
    }
  }

  function init(root) {
    if (root.dataset.ready !== "1") {
      root.dataset.ready = "1";
      root.dataset.auto = amountEl(root).value.trim() === "" ? "1" : "0";
      // a page drawn again after an error keeps what was typed: a retyped amount must not undo it
      root.dataset.edited = root.hasAttribute("data-spay-keep") ? "1" : "0";
    }
    refresh(root);
  }

  document.addEventListener("htmx:load", () => roots().forEach(init));
  if (document.readyState !== "loading") roots().forEach(init);

  document.addEventListener("input", (e) => {
    const root = rootOf(e.target);
    if (!root) return;
    if (e.target.matches("[data-spay-amount]")) {
      root.dataset.auto = e.target.value.trim() === "" ? "1" : "0";
      if (root.dataset.edited !== "1") spread(root);
    } else if (e.target.matches("[data-spay-part]")) {
      const row = e.target.closest("[data-spay-row]");
      const raw = e.target.value.trim();
      const cents = parseCents(raw);
      root.dataset.edited = "1";
      if (raw === "") tickOf(row).checked = false;
      else if (cents !== null && cents > 0) tickOf(row).checked = true;
      followAuto(root);
    } else {
      return;
    }
    refresh(root);
  });

  document.addEventListener("change", (e) => {
    const root = rootOf(e.target);
    if (!root) return;
    if (e.target.matches("[data-spay-tick]")) {
      const row = e.target.closest("[data-spay-row]");
      if (!e.target.checked) {
        setPart(row, null);
      } else {
        const typed = amountEl(root).value.trim() !== "";
        if (!typed || root.dataset.auto === "1") {
          root.dataset.auto = "1";
          setPart(row, dueOf(row));
        } else {
          // the typed amount stays: this row takes what is left of it, or 0 when nothing is
          const left = (amountCents(root) || 0) - placedCents(root, row);
          setPart(row, Math.max(0, Math.min(dueOf(row), left)));
        }
      }
      followAuto(root);
    } else if (e.target.matches("[data-spay-part], [data-spay-amount]")) {
      const cents = parseCents(e.target.value); // tidy a valid value ("5,5" -> "5.50"); leave bad text to be seen
      if (cents !== null) e.target.value = plain(cents);
    } else {
      return;
    }
    refresh(root);
  });

  document.addEventListener("click", (e) => {
    const all = e.target.closest && e.target.closest("[data-spay-all]");
    const allRoot = all && rootOf(all);
    if (allRoot) {
      e.preventDefault();
      amountEl(allRoot).value = plain(allCents(allRoot));
      allRoot.dataset.auto = "0";
      allRoot.dataset.edited = "0";
      spread(allRoot);
      refresh(allRoot);
      return;
    }
    const btn = e.target.closest && e.target.closest("[data-spay-spread]");
    const root = btn && rootOf(btn);
    if (!root) return;
    e.preventDefault();
    root.dataset.edited = "0";
    spread(root);
    refresh(root);
  });

  // Enter inside a box must not post a state the Save button would refuse
  document.addEventListener("submit", (e) => {
    const root = rootOf(e.target);
    if (!root) return;
    refresh(root);
    const save = root.querySelector("[data-spay-save]");
    if (save && save.disabled) e.preventDefault();
  });
})();
