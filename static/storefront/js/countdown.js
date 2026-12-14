/* Offer countdown beside the home hero: ticks every second to data-countdown (ISO time).
 * When the time is up the offer card is removed and the hero goes back to one column.
 * Re-applied after an htmx history restore (the whole <body> is swapped). No inline JS (CSP). */
(function () {
  "use strict";
  let timer = null;
  const pad = (n) => String(n).padStart(2, "0");

  function tick() {
    const boxes = document.querySelectorAll("[data-countdown]");
    if (!boxes.length) { clearInterval(timer); timer = null; return; }
    boxes.forEach((box) => {
      const end = Date.parse(box.dataset.countdown);
      if (Number.isNaN(end)) return;
      let left = Math.max(0, Math.floor((end - Date.now()) / 1000));
      if (left === 0) {
        const card = box.closest("[data-offer]");
        const hero = card && card.parentElement;
        if (card) card.remove();
        if (hero) hero.classList.remove("has-offer");
        return;
      }
      const parts = { d: Math.floor(left / 86400), h: Math.floor(left / 3600) % 24, m: Math.floor(left / 60) % 60, s: left % 60 };
      Object.keys(parts).forEach((k) => {
        const el = box.querySelector(`[data-cd="${k}"]`);
        const text = pad(parts[k]);
        if (el && el.textContent !== text) el.textContent = text;
      });
    });
  }

  function start() {
    if (timer === null && document.querySelector("[data-countdown]")) timer = setInterval(tick, 1000);
    tick();
  }
  document.addEventListener("htmx:historyRestore", start);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
