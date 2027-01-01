/* Cart drawer: open / close, focus, header badge. htmx does the requests (the header link, the
 * Add forms and the drawer forms all hx-post / hx-get into #drawer-inner); without JS the same
 * links and forms work against the cart page. No inline script (CSP): everything is delegated on
 * `document` and keyed on data attributes. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let opener = null;
  let lastAction = null;
  let lastLabel = null;

  function isOpen() {
    const d = $("drawer");
    return !!d && d.classList.contains("open");
  }

  function setDrawer(open) {
    const drawer = $("drawer");
    const veil = $("veil");
    if (!drawer) return;
    if (open === isOpen()) return;
    if (open && !opener) opener = document.activeElement;
    drawer.classList.toggle("open", open);
    if (veil) veil.classList.toggle("open", open);
    drawer.setAttribute("aria-hidden", open ? "false" : "true");
    document.body.classList.toggle("noscroll", open);
    // the page behind is inert while the modal is open (like the mobile menu)
    document.querySelectorAll("#main, .header, .topbar, .footer").forEach((el) => {
      if (open) el.setAttribute("inert", ""); else el.removeAttribute("inert");
    });
    if (open) {
      drawer.removeAttribute("inert");
      const title = $("drawer-title");
      if (title) title.focus({ preventScroll: true });
    } else {
      drawer.setAttribute("inert", "");
      const flash = $("cart-flash");
      if (flash) flash.hidden = true;
      const back = opener && document.contains(opener) ? opener : $("cart-link");
      if (back && back.focus) back.focus({ preventScroll: true });
      opener = null;
    }
  }

  function setCount(n) {
    document.querySelectorAll("[data-cart-count]").forEach((el) => {
      el.textContent = n > 0 ? String(n) : "";
      el.classList.toggle("has", n > 0);
    });
  }

  function flash(message) {
    const el = $("cart-flash");
    if (!el || !message) return;
    el.textContent = message;
    el.hidden = false;
  }

  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-drawer-close]")) setDrawer(false);
  });
  const FOCUSABLE = "a[href], button, input, select, textarea, [tabindex]";

  function focusables(root) {
    return Array.from(root.querySelectorAll(FOCUSABLE)).filter(
      (el) => !el.disabled && el.tabIndex >= 0 && !el.closest("[hidden]") && el.getClientRects().length > 0
    );
  }

  document.addEventListener("keydown", (e) => {
    if (!isOpen()) return;
    if (e.key === "Escape") { e.preventDefault(); setDrawer(false); return; }
    if (e.key !== "Tab") return;
    // focus trap: Tab / Shift+Tab wrap inside the open drawer
    const drawer = $("drawer");
    const list = focusables(drawer);
    if (!list.length) { e.preventDefault(); return; }
    const first = list[0];
    const last = list[list.length - 1];
    const active = document.activeElement;
    if (!drawer.contains(active) || active === drawer || active === $("drawer-title")) {
      // the title is focusable by script only: Tab goes to the first control, Shift+Tab to the last
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    } else if (e.shiftKey && active === first) {
      e.preventDefault(); last.focus();
    } else if (!e.shiftKey && active === last) {
      e.preventDefault(); first.focus();
    }
  });

  // remember what the visitor pressed, so focus can return to it after the swap
  document.addEventListener("htmx:beforeRequest", (e) => {
    const target = e.detail && e.detail.target;
    if (!target || target.id !== "drawer-inner") return;
    const elt = e.detail.elt;
    const active = document.activeElement;
    if (!isOpen()) {
      // what opened the drawer: the pressed control (focus may already be lost: the button is disabled in flight)
      const pressed = active && active !== document.body ? active : elt;
      opener = pressed && pressed.matches && pressed.matches("form")
        ? pressed.querySelector("button") : pressed;
    }
    lastAction = elt && elt.getAttribute ? elt.getAttribute("action") : null;
    lastLabel = active && active.getAttribute ? active.getAttribute("aria-label") : null;
    const el = $("cart-flash");
    if (el) el.hidden = true;
  });

  document.addEventListener("htmx:afterSwap", (e) => {
    const target = e.target;
    if (!target || target.id !== "drawer-inner") return;
    const wasOpen = isOpen();
    setDrawer(true);
    if (!wasOpen) return;
    // already open: put focus back on the same control, else on the title
    let next = null;
    if (lastAction) {
      const form = Array.from(target.querySelectorAll("form")).find(
        (f) => f.getAttribute("action") === lastAction
      );
      if (form && lastLabel) {
        next = Array.from(form.querySelectorAll("button")).find(
          (b) => b.getAttribute("aria-label") === lastLabel && !b.disabled
        );
      }
    }
    const fallback = $("drawer-title");
    const focusEl = next || fallback;
    if (focusEl) focusEl.focus({ preventScroll: true });
  });

  // HX-Trigger {"cart:count": n}
  document.addEventListener("cart:count", (e) => {
    const n = e.detail && typeof e.detail.value === "number" ? e.detail.value : parseInt(e.detail && e.detail.value, 10);
    if (!isNaN(n)) setCount(n);
  });

  // errors are not swapped by htmx (429, a stale page after a login, no connection): say it in the drawer
  function failed(e) {
    const target = e.detail && e.detail.target;
    const el = $("cart-flash");
    if (!target || target.id !== "drawer-inner" || !el) return;
    setDrawer(true);
    flash(e.detail.xhr && e.detail.xhr.status === 429 ? el.dataset.msgLimit : el.dataset.msgError);
  }
  document.addEventListener("htmx:responseError", failed);
  document.addEventListener("htmx:sendError", failed);
})();
