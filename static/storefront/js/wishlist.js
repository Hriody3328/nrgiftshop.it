/* Wishlist: product ids in localStorage ("nr-wish"), nothing on the server.
   - Hearts: any [data-wish="<product id>"] button toggles aria-pressed.
   - Header count: [data-wish-count] gets the number (class "has" when > 0).
   - Wishlist page: a [data-wishlist][data-src] container is filled from `<src>?ids=1,2,3`
     (server HTML, same origin). [data-wishlist-empty] is shown when the list is empty.
   No inline scripts (CSP). */
(function () {
  "use strict";

  const KEY = "nr-wish";
  const MAX = 100;

  function read() {
    let raw = null;
    try { raw = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (_) { return []; }
    if (!Array.isArray(raw)) return [];
    const seen = new Set();
    const ids = [];
    for (const v of raw) {
      const n = parseInt(v, 10);
      if (Number.isInteger(n) && n > 0 && !seen.has(n)) { seen.add(n); ids.push(n); }
    }
    return ids.slice(0, MAX);
  }

  function write(ids) {
    try { localStorage.setItem(KEY, JSON.stringify(ids.slice(0, MAX))); } catch (_) { /* blocked */ }
  }

  function paint() {
    const ids = new Set(read());
    document.querySelectorAll("[data-wish]").forEach((b) => {
      const on = ids.has(parseInt(b.dataset.wish, 10));
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("on", on);
    });
    document.querySelectorAll("[data-wish-count]").forEach((c) => {
      c.textContent = ids.size ? String(ids.size) : "";
      c.classList.toggle("has", ids.size > 0);
    });
  }

  function toggle(id) {
    const ids = read();
    const at = ids.indexOf(id);
    if (at >= 0) ids.splice(at, 1);
    else if (ids.length < MAX) ids.push(id);
    write(ids);
    paint();
    return at < 0;
  }

  function toggleEmpty(box, empty) {
    document.querySelectorAll("[data-wishlist-empty]").forEach((e) => { e.hidden = !empty; });
    box.hidden = empty;
  }

  function fill() {
    const box = document.querySelector("[data-wishlist][data-src]");
    if (!box) return;
    const ids = read();
    if (!ids.length) { box.textContent = ""; toggleEmpty(box, true); return; }
    box.setAttribute("aria-busy", "true");
    fetch(box.dataset.src + "?ids=" + ids.join(","), { headers: { "X-Requested-With": "fetch" } })
      .then((r) => (r.ok ? r.text() : ""))
      .then((html) => {
        box.innerHTML = html;
        toggleEmpty(box, !box.querySelector(".pc"));
        paint();
      })
      .catch(() => { toggleEmpty(box, true); })
      .finally(() => box.removeAttribute("aria-busy"));
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-wish]");
    if (!btn) return;
    e.preventDefault();
    const id = parseInt(btn.dataset.wish, 10);
    if (!Number.isInteger(id) || id <= 0) return;
    const added = toggle(id);
    const box = btn.closest("[data-wishlist]");
    if (box && !added) {
      const card = btn.closest(".pc");
      card && card.remove();
      if (!box.querySelector(".pc")) toggleEmpty(box, true);
    }
  });

  window.addEventListener("storage", (e) => { if (e.key === KEY) paint(); });
  window.addEventListener("pageshow", paint);
  document.addEventListener("htmx:afterSettle", paint);
  document.addEventListener("htmx:historyRestore", paint); // the restored body has unpainted hearts
  paint();
  fill();
})();
