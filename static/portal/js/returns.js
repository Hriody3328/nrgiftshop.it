/* Returns (plan-012): the quantity steppers of New return (0 .. still returnable; a tap on the
   product or Everything fills them, the count and the exception field follow) and of Receive
   (back to stock + damaged never above what was asked, with "Not received: n"), and the live sums of
   the refund page. Events are delegated, so it works after a boosted change and on a direct load (the
   refund page is never boosted). CSP-safe, no inline code. */
(function () {
  "use strict";

  const whole = (value) => {
    const n = Number.parseInt(value, 10);
    return Number.isFinite(n) && n > 0 ? n : 0;
  };
  const boxes = (line) => Array.from(line.querySelectorAll("input[data-r-qty]"));

  // `changed` is the box the user touched: it wins, the other one gives way on Receive
  function sync(line, changed, rewrite) {
    const inputs = boxes(line);
    const asked = line.dataset.rAsked === undefined ? null : whole(line.dataset.rAsked);
    if (changed && rewrite) {
      changed.value = String(Math.min(whole(changed.value), whole(changed.max)));
    }
    if (asked !== null && changed) {
      const room = Math.max(asked - whole(changed.value), 0);
      inputs.filter((i) => i !== changed && whole(i.value) > room)
        .forEach((i) => { i.value = String(room); });
    }
    if (asked !== null) {
      const sum = inputs.reduce((total, i) => total + whole(i.value), 0);
      const left = line.querySelector("[data-r-left]");
      if (left) left.textContent = String(Math.max(asked - sum, 0));
    }
    inputs.forEach((input) => {
      input.parentElement.querySelectorAll("[data-r-step]").forEach((button) => {
        const up = Number(button.dataset.rStep) > 0;
        button.disabled = input.disabled ||
          (up ? whole(input.value) >= whole(input.max) : whole(input.value) <= 0);
      });
      const count = input.closest(".r-count");
      if (count) count.classList.toggle("has-n", whole(input.value) > 0);
    });
    if (asked === null) line.classList.toggle("is-picked", inputs.some((i) => whole(i.value) > 0));
    picked(line.closest("form[data-r-new]"));
  }

  // New return: how many pieces are chosen, and the exception's reason only when a chosen product needs it
  function picked(form) {
    if (!form) return;
    let total = 0;
    let special = false;
    form.querySelectorAll("[data-r-line]").forEach((line) => {
      const n = boxes(line).reduce((sum, i) => sum + whole(i.value), 0);
      total += n;
      if (n && line.hasAttribute("data-r-exc")) special = true;
    });
    const out = form.querySelector("[data-r-picked]");
    if (out) {
      out.hidden = !total;
      out.querySelector("[data-r-count]").textContent = String(total);
    }
    const why = form.querySelector("[data-r-exception]");
    if (why) why.hidden = !special && !why.hasAttribute("data-r-always");
  }

  // Everything (New return) / All to stock, All damaged (Receive): fill every open line at once
  function fill(form, kind) {
    form.querySelectorAll("[data-r-line]").forEach((line) => {
      boxes(line).forEach((input) => {
        if (input.disabled) return;
        input.value = !kind || input.name.startsWith(`${kind}_`) ? input.max : "0";
      });
      sync(line, null, false);
    });
  }

  // --- the refund page: live sums only; the server checks every number again ---
  const euro = new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" });
  // cents of what was typed ("49.90", "49,90", "1.240,50"); null when it is no amount
  const cents = (text) => {
    let value = String(text).replace(/[\s€]/g, "");
    if (value.lastIndexOf(",") > value.lastIndexOf(".")) value = value.replace(/\./g, "").replace(",", ".");
    else value = value.replace(/,/g, "");
    return /^\d+(\.\d{1,2})?$/.test(value) ? Math.round(Number(value) * 100) : null;
  };

  // `toggled`: the shipping checkbox just changed, so the fee goes into or out of the total
  function refundSync(form, toggled) {
    const total = form.querySelector("[data-r-total]");
    const ship = form.querySelector("[data-r-ship]");
    const goods = cents(form.dataset.rGoods);
    const fee = cents(form.dataset.rFee);
    let value = cents(total.value);
    if (toggled && ship) {
      const max = cents(form.dataset.rMax);
      const before = Math.min(goods + (ship.checked ? 0 : fee), max);
      // an untouched total follows the suggestion; a typed one moves by the fee
      if (value === before) value = Math.min(goods + (ship.checked ? fee : 0), max);
      else if (value !== null) value = Math.max(value + (ship.checked ? fee : -fee), 0);
      if (value !== null) total.value = (value / 100).toFixed(2);
    }
    // the same rule as the server: goods and fee, capped at what is still due
    const suggested = Math.min(goods + (ship && ship.checked ? fee : 0), cents(form.dataset.rMax));
    const changed = value !== null && value !== suggested;
    form.querySelector("[data-r-reason]").required = changed;
    form.querySelector("[data-r-required]").hidden = !changed;
    const why = form.querySelector("[data-r-whybox]"); // nothing to explain while the total is the suggested one
    if (why) why.hidden = !changed && !form.querySelector("[data-r-reason]").value.trim() && !why.classList.contains("has-error");
    const give = value === null ? 0 : value - Math.min(value, cents(form.dataset.rUnpaid));
    const allocated = Array.from(form.querySelectorAll("[data-r-alloc]"))
      .reduce((sum, input) => sum + (cents(input.value) || 0), 0);
    const line = form.querySelector("[data-r-sum]");
    line.querySelector("[data-r-allocated]").textContent = euro.format(allocated / 100);
    line.querySelector("[data-r-give]").textContent = euro.format(give / 100);
    line.classList.toggle("r-warn", allocated !== give);
  }

  const refundTyped = (event) => {
    const el = event.target instanceof Element ? event.target : null;
    const form = el && el.closest("form[data-r-refund]");
    if (!form || !el.matches("[data-r-total], [data-r-alloc], [data-r-ship]")) return;
    const ship = el.matches("[data-r-ship]");
    if (ship && event.type !== "change") return; // a checkbox fires both: move the fee once
    refundSync(form, ship);
  };
  document.addEventListener("input", refundTyped);
  document.addEventListener("change", refundTyped);

  function init(root) {
    if (!root || !root.querySelectorAll) return;
    const lines = root.matches && root.matches("[data-r-line]") ? [root] : root.querySelectorAll("[data-r-line]");
    lines.forEach((line) => sync(line, null, false));
    root.querySelectorAll("[data-r-all], [data-r-quick]").forEach((el) => { el.hidden = false; });
    root.querySelectorAll("form[data-r-refund]").forEach((form) => refundSync(form, false));
  }

  document.addEventListener("click", (event) => {
    const el = event.target instanceof Element ? event.target : null;
    const all = el && el.closest("[data-r-all], [data-r-fill]");
    if (all) {
      fill(all.closest("form"), all.dataset.rFill || "");
      return;
    }
    const tap = el && el.closest("[data-r-tap]");
    if (tap) { // the photo or the name of a product: the first piece (the + button does the same)
      const box = tap.closest("[data-r-line]").querySelector("input[data-r-qty]");
      if (box && !box.disabled && !whole(box.value)) {
        box.value = "1";
        sync(tap.closest("[data-r-line]"), box, true);
      }
      return;
    }
    const button = el && el.closest("[data-r-step]");
    if (!button) return;
    const input = button.parentElement.querySelector("input[data-r-qty]");
    const line = button.closest("[data-r-line]");
    if (!input || !line || input.disabled) return;
    input.value = String(Math.max(whole(input.value) + Number(button.dataset.rStep), 0));
    sync(line, input, true);
  });
  const typed = (rewrite) => (event) => {
    const input = event.target instanceof Element ? event.target.closest("input[data-r-qty]") : null;
    const line = input && input.closest("[data-r-line]");
    if (line) sync(line, input, rewrite);
  };
  document.addEventListener("input", typed(false));
  document.addEventListener("change", typed(true));

  document.addEventListener("htmx:load", (event) => init(event.detail.elt));
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => init(document));
  } else {
    init(document);
  }
})();
