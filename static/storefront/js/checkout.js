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
