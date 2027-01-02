/* Storefront shell: mobile menu, Negozio dropdown, search popover, footer groups.
 * No inline scripts (CSP). Every listener is delegated on `document`, so the shell keeps working after an
 * htmx history restore (historyCacheSize is 0, so going back swaps the whole <body>); initShell() re-applies
 * the few states that live on the elements themselves. */
(function () {
  "use strict";
  document.documentElement.classList.add("js"); // CSS: .js-only / .nojs-only

  const $ = (id) => document.getElementById(id);

  /* ---- mobile menu ---- */
  function setMenu(open) {
    const menu = $("mmenu");
    const burger = $("burger");
    if (!menu) return;
    menu.classList.toggle("open", open);
    menu.setAttribute("aria-hidden", open ? "false" : "true");
    if (open) {
      menu.removeAttribute("inert");
      document.body.classList.add("noscroll");
      const closeBtn = $("closeMenu");
      if (closeBtn) closeBtn.focus();
    } else {
      menu.setAttribute("inert", "");
      document.body.classList.remove("noscroll");
      if (burger) burger.focus({ preventScroll: true });
    }
    if (burger) burger.setAttribute("aria-expanded", open ? "true" : "false");
  }

  /* ---- Negozio dropdown (hover and focus work in CSS; this adds click toggle, Esc, click-away) ---- */
  function setDropdown(wrap, open) {
    wrap.classList.toggle("open", open);
    const btn = wrap.querySelector(".dd-btn");
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
  }

  /* ---- search popover: htmx fills [data-suggest] ---- */
  function suggestParts(el) {
    const form = el && el.closest ? el.closest("form") : null;
    const box = form ? form.querySelector("[data-suggest]") : null;
    const input = form ? form.querySelector("input[name=q]") : null;
    return box && input ? { form, box, input } : null;
  }
  function setSuggest(p, open) {
    p.box.classList.toggle("open", open);
    p.input.setAttribute("aria-expanded", open ? "true" : "false");
  }

  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t.closest("#burger")) { setMenu(true); return; }
    if (t.closest("#closeMenu")) { setMenu(false); return; }

    const ddBtn = t.closest("[data-dd] .dd-btn");
    document.querySelectorAll("[data-dd]").forEach((wrap) => {
      if (ddBtn && wrap.contains(ddBtn)) setDropdown(wrap, !wrap.classList.contains("open"));
      else if (!wrap.contains(t)) setDropdown(wrap, false);
    });

    document.querySelectorAll("[data-suggest].open").forEach((box) => {
      const p = suggestParts(box);
      if (p && !p.form.contains(t)) setSuggest(p, false);
    });
  });

  document.addEventListener("keydown", (e) => {
    const menu = $("mmenu");
    if (e.key === "Escape" && menu && menu.classList.contains("open")) { setMenu(false); return; }

    const wrap = e.target.closest && e.target.closest("[data-dd]");
    if (wrap && e.key === "Escape") {
      setDropdown(wrap, false);
      const btn = wrap.querySelector(".dd-btn");
      if (btn) btn.focus();
      return;
    }

    const p = suggestParts(e.target);
    if (!p) return;
    const list = Array.from(p.box.querySelectorAll("a[href]"));
    const at = list.indexOf(document.activeElement);
    if (e.key === "Escape") { setSuggest(p, false); p.input.focus(); }
    else if (e.key === "ArrowDown" && list.length) { e.preventDefault(); (list[at + 1] || list[0]).focus(); }
    else if (e.key === "ArrowUp" && list.length) { e.preventDefault(); if (at <= 0) p.input.focus(); else list[at - 1].focus(); }
  });

  document.addEventListener("input", (e) => {
    const p = e.target.matches && e.target.matches("input[name=q]") ? suggestParts(e.target) : null;
    if (p && p.input.value.trim().length < 2) { p.box.textContent = ""; setSuggest(p, false); }
  });
  document.addEventListener("focusin", (e) => {
    const p = e.target.matches && e.target.matches("input[name=q]") ? suggestParts(e.target) : null;
    if (p && p.box.querySelector("a[href]")) setSuggest(p, true);
  });
  document.addEventListener("htmx:afterSwap", (e) => {
    const box = e.target && e.target.matches && e.target.matches("[data-suggest]") ? e.target : null;
    const p = box && suggestParts(box);
    if (p) setSuggest(p, box.textContent.trim() !== "");
  });

  /* ---- language switch: the shop filters change the address in place, so read it on submit ---- */
  document.addEventListener("submit", (e) => {
    const next = e.target.querySelector ? e.target.querySelector("input[data-lang-here]") : null;
    if (next) next.value = window.location.pathname + window.location.search;
  }, true);

  /* ---- home: the chosen Novità tab stays in view after the swap (the row slides on phones) ---- */
  document.addEventListener("htmx:afterSettle", () => {
    const on = document.querySelector("#new-block .new-tabs .chip.on");
    if (!on) return;
    const row = on.parentElement;
    row.scrollLeft = on.offsetLeft - row.offsetLeft - (row.clientWidth - on.offsetWidth) / 2;
  });

  /* ---- footer link groups: accordions on phones (closed), always open from 641 px up ---- */
  const phone = window.matchMedia ? window.matchMedia("(max-width: 640px)") : null;
  function syncFooter() {
    if (!phone) return;
    document.querySelectorAll(".fg").forEach((g) => { g.open = !phone.matches; });
  }
  if (phone) phone.addEventListener("change", syncFooter);

  /* ---- states that live on elements: applied on load and after a history restore ---- */
  function initShell() {
    const menu = $("mmenu");
    if (menu && !menu.classList.contains("open")) menu.setAttribute("inert", ""); // closed menu is not focusable
    document.body.classList.remove("noscroll");
    syncFooter();
    // phones: the account menu is a sliding row, start it at the current page
    const here = document.querySelector(".acct-nav [aria-current]");
    const row = here && here.closest(".acct-menu");
    if (row && row.scrollWidth > row.clientWidth) row.scrollLeft = here.offsetLeft - row.offsetLeft - 20;
  }
  document.addEventListener("htmx:historyRestore", initShell);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initShell);
  else initShell();
})();
