/* Checkout: re-quote on delivery / postcode / option change, hide the address for pickup, block a
 * double submit, focus the first invalid field. No inline scripts (CSP); delegated listeners. */
(function () {
  "use strict";

  const form = () => document.getElementById("co-form");

  function syncAddress() {
    const f = form();
    const box = document.getElementById("co-address");
    if (!f || !box) return;
    const picked = f.querySelector("input[name=delivery_method]:checked");
    box.hidden = !!picked && picked.value === "pickup";
    const mark = document.getElementById("phone-req");
    if (mark) mark.hidden = box.hidden; // no phone needed to collect in the shop
    syncManual();
  }

  // A saved address card is selected: the typed-address fields are not needed, so hide them
  // (they stay in the page for no-JS and are ignored by the server when a card is chosen).
  function syncManual() {
    const f = form();
    const manual = document.getElementById("co-manual");
    if (!f || !manual) return;
    const pick = f.querySelector("input[name=saved_address]:checked");
    manual.hidden = !!pick && pick.value !== "";
    // a hidden field must not block the submit (pattern / maxlength): disable it while hidden;
    // without JS nothing is disabled and the server ignores what it does not need
    const box = document.getElementById("co-address");
    const off = manual.hidden || (!!box && box.hidden);
    manual.querySelectorAll("input, select, textarea").forEach((el) => { el.disabled = off; });
  }

  let timer = 0;
  function requote(delay) {
    const q = document.getElementById("co-quote");
    if (!q || !window.htmx) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => window.htmx.trigger(q, "co-quote"), delay);
  }

  document.addEventListener("change", (e) => {
    const t = e.target;
    if (!(t instanceof Element) || !t.closest("#co-form")) return;
    if (t.matches("input[name=delivery_method]")) syncAddress();
    if (t.matches("input[name=saved_address]")) syncManual();
    if (t.matches("[data-quote]")) requote(0);
  });

  document.addEventListener("input", (e) => {
    const t = e.target;
    if (t instanceof Element && t.matches("#id_cap") && t.value.length === 5) requote(300);
  });

  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (!(f instanceof HTMLFormElement) || f.id !== "co-form") return;
    const btn = document.getElementById("co-submit");
    if (btn.disabled) { e.preventDefault(); return; }
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
  });

  function init() {
    syncAddress();
    const btn = document.getElementById("co-submit");
    if (btn) { btn.disabled = false; btn.removeAttribute("aria-busy"); }
    const bad = document.querySelector("#co-form [aria-invalid=true]");
    if (bad && !bad.closest("[hidden]")) bad.focus({ preventScroll: false });
  }
  window.addEventListener("pageshow", init);
  if (document.readyState !== "loading") init();
  else document.addEventListener("DOMContentLoaded", init);
})();
