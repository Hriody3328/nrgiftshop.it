/* Storefront behaviour: mobile menu and cookie bar. No inline scripts (CSP). */
(function () {
  "use strict";

  const menu = document.getElementById("mmenu");
  const burger = document.getElementById("burger");
  const closeBtn = document.getElementById("closeMenu");

  function setMenu(open) {
    if (!menu) return;
    menu.classList.toggle("open", open);
    menu.setAttribute("aria-hidden", open ? "false" : "true");
    if (open) {
      menu.removeAttribute("inert");
      document.body.classList.add("noscroll");
      closeBtn && closeBtn.focus();
    } else {
      menu.setAttribute("inert", "");
      document.body.classList.remove("noscroll");
      burger && burger.focus({ preventScroll: true });
    }
    burger && burger.setAttribute("aria-expanded", open ? "true" : "false");
  }

  if (menu) menu.setAttribute("inert", ""); // closed menu is not focusable
  burger && burger.addEventListener("click", () => setMenu(true));
  closeBtn && closeBtn.addEventListener("click", () => setMenu(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && menu && menu.classList.contains("open")) setMenu(false);
  });

  // Cookie bar: choice kept in localStorage (technical, no tracking before consent).
  const KEY = "nr-cookie";
  const bar = document.getElementById("cookie");
  if (bar) {
    let seen = null;
    try { seen = localStorage.getItem(KEY); } catch (_) { /* storage blocked */ }
    if (seen === null) bar.classList.add("show");
    bar.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ck]");
      if (!b) return;
      try { localStorage.setItem(KEY, b.dataset.ck); } catch (_) { /* ignore */ }
      bar.classList.remove("show");
    });
  }
})();
