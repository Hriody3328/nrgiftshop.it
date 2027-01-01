/* Wishlist: product ids in localStorage ("nr-wish", oldest first, new ones pushed at the end).
   Logged-in customers (<body data-wish-sync data-wish-items data-wish-owner data-csrf>) also
   mirror it to their account; the server lists ids newest first, so we reverse both ways.
   - Hearts: any [data-wish="<product id>"] button toggles aria-pressed.
   - Header count: [data-wish-count] gets the number (class "has" when > 0).
   - Wishlist page: a [data-wishlist][data-src] container is filled from `<src>?ids=1,2,3`
     (server HTML, same origin). [data-wishlist-empty] is shown when the list is empty.
   No inline scripts (CSP). */
(function () {
  "use strict";

  const KEY = "nr-wish";
  const MAX = 100;
  const OWNER_KEY = "nr-wish-owner";
  const SESSION_KEY = "nr-wish-synced";
  const body = document.body;
  const OWNER = body.dataset.wishOwner || "";
  const CSRF = body.dataset.csrf || "";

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

  function localOwner() {
    try { return localStorage.getItem(OWNER_KEY) || ""; } catch (_) { return ""; }
  }

  function setOwner(owner) {
    try {
      if (owner) localStorage.setItem(OWNER_KEY, owner);
      else localStorage.removeItem(OWNER_KEY);
    } catch (_) { /* blocked */ }
  }

  // POST JSON to the account endpoints; resolves {status, data}, never throws.
  function send(url, payload) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF },
      body: JSON.stringify(payload),
    }).then((r) => r.json().catch(() => ({})).then((data) => ({ status: r.status, data })))
      .catch(() => ({ status: 0, data: {} }));
  }

  function fetchState() {
    return fetch(body.dataset.wishSync, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : r.text().then(() => null))) // read it, or the request stays open
      .catch(() => null);
  }

  // The server list replaces the local one (server order is newest first).
  function mirror(data) {
    if (!data || !Array.isArray(data.ids)) return;
    write(data.ids.slice().reverse());
    setOwner(OWNER);
    paint();
  }

  let syncing = null;
  function sync(force) {
    if (!OWNER) return Promise.resolve();
    if (syncing) return syncing;
    const fresh = localOwner() === OWNER;
    let done = false;
    try { done = sessionStorage.getItem(SESSION_KEY) === OWNER; } catch (_) { /* blocked */ }
    if (fresh && done && !force) return Promise.resolve();
    let first;
    if (localOwner() === "") {
      // First login on this browser: merge the guest list (newest first), then mirror.
      const guest = read().reverse();
      first = guest.length && body.dataset.wishSync
        ? send(body.dataset.wishSync, { ids: guest }).then((r) => (r.status === 200 ? r.data : null))
        : fetchState();
    } else {
      first = fetchState();
    }
    syncing = first.then((data) => {
      if (data) {
        mirror(data);
        try { sessionStorage.setItem(SESSION_KEY, OWNER); } catch (_) { /* blocked */ }
      }
    }).finally(() => { syncing = null; });
    return syncing;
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

  // Tell the account about a toggle; undo the local change when the server refuses it for good.
  function remote(id, on) {
    if (!OWNER || localOwner() !== OWNER) return;
    send(body.dataset.wishItems, { product_id: id, on: on }).then((r) => {
      if (r.status === 200) return;
      if (r.status === 404 || r.status === 409) {
        const ids = read().filter((n) => n !== id);
        if (!on) ids.push(id);
        write(ids);
        paint();
        if (document.querySelector("[data-wishlist][data-src]")) fill();
      }
    });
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
      .then((r) => r.text().then((html) => (r.ok ? html : "")))
      .then((html) => {
        box.innerHTML = html;
        if (window.htmx) window.htmx.process(box); // the Add buttons of the new cards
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
    remote(id, added);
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

  // A different owner than the one stored (logout, or another account on a shared device):
  // the old list is not theirs.
  if (localOwner() !== OWNER && localOwner() !== "") {
    write([]);
    setOwner("");
    try { sessionStorage.removeItem(SESSION_KEY); } catch (_) { /* blocked */ }
    paint();
  }

  if (!OWNER) { fill(); return; }
  // Logged in: one sync per tab session (after load), always on the wishlist page.
  const onPage = !!document.querySelector("[data-wishlist][data-src]");
  const start = () => sync(onPage).then(() => { if (onPage) fill(); });
  if (onPage || document.readyState === "complete") start();
  else window.addEventListener("load", start, { once: true });
})();
