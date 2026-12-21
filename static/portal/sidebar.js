/* Sidebar state. Loaded (blocking) right after the <aside>, so the scroll position is restored before
   the first paint: opening another page leaves the menu exactly where it was. Pages change without a
   reload (D0011): the new sidebar comes with the new body, so the state is applied again right after
   that swap (htmx:afterSwap runs before the next paint). Clicks are delegated, so they work for every
   copy of the sidebar. The hide / show choice itself is applied from theme.js in <head>
   (html[data-side]). No inline JS (CSP). */
(function () {
  "use strict";
  if (window.__nrSide) { window.__nrSide(); return; }
  var SCROLL_KEY = "nr-side-scroll";
  var SIDE_KEY = "nr-side";
  var GROUPS_KEY = "nr-side-groups";
  var root = document.documentElement;

  function sideNav() { return document.getElementById("p-side-nav"); }
  function groupsOf(nav) { return Array.prototype.slice.call(nav.querySelectorAll(".p-group")); }
  function setOpen(g, open) {
    g.classList.toggle("is-open", open);
    var head = g.querySelector(".p-ghead");
    if (head) head.setAttribute("aria-expanded", open ? "true" : "false");
  }
  // Groups: open / closed state is remembered for the session; the group with the current page is always open.
  function saveGroups(nav) {
    var keys = groupsOf(nav).filter(function (g) { return g.classList.contains("is-open"); })
      .map(function (g) { return g.getAttribute("data-group"); });
    try { sessionStorage.setItem(GROUPS_KEY, JSON.stringify(keys)); } catch (e) {}
  }
  function saveScroll() {
    var nav = sideNav();
    if (nav && nav.__nrReady) {
      try { sessionStorage.setItem(SCROLL_KEY, String(nav.scrollTop)); } catch (e) {}
    }
  }

  function initNav() {
    var nav = sideNav();
    if (!nav || nav.__nrReady) return;
    nav.__nrReady = true;
    var openKeys = null;
    try { openKeys = JSON.parse(sessionStorage.getItem(GROUPS_KEY) || "null"); } catch (e) {}
    if (Array.isArray(openKeys)) {
      groupsOf(nav).forEach(function (g) {
        setOpen(g, g.classList.contains("has-on") || openKeys.indexOf(g.getAttribute("data-group")) !== -1);
      });
    }
    saveGroups(nav);
    try {
      var saved = sessionStorage.getItem(SCROLL_KEY);
      if (saved !== null) nav.scrollTop = parseInt(saved, 10) || 0;
    } catch (e) {}
    // The current page's link must be visible even when the saved position hides it.
    var on = nav.querySelector(".p-link.on");
    if (on) {
      var n = nav.getBoundingClientRect();
      var r = on.getBoundingClientRect();
      if (n.height > 0 && (r.top < n.top || r.bottom > n.bottom)) on.scrollIntoView({ block: "center" });
    }
    var ticking = false;
    nav.addEventListener("scroll", function () {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(function () {
        ticking = false;
        saveScroll();
      });
    }, { passive: true });
  }

  function syncToggle() {
    var button = document.querySelector("[data-side-toggle]");
    if (!button) return;
    var collapsed = root.getAttribute("data-side") === "collapsed";
    button.setAttribute("aria-expanded", collapsed ? "false" : "true");
    var label = collapsed ? button.dataset.labelShow : button.dataset.labelHide;
    if (label) {
      button.setAttribute("aria-label", label);
      button.setAttribute("title", label);
    }
  }

  function init() {
    initNav();
    syncToggle();
  }
  window.__nrSide = init;

  document.addEventListener("click", function (e) {
    var t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    var head = t.closest("#p-side-nav .p-ghead");
    if (head) {
      var g = head.closest(".p-group");
      var opening = !g.classList.contains("is-open");
      setOpen(g, opening);
      // Animate only a click-open, never the groups already open when a page loads.
      g.classList.toggle("is-anim", opening);
      saveGroups(sideNav());
      return;
    }
    if (t.closest("[data-side-toggle]")) {
      var collapsed = root.getAttribute("data-side") === "collapsed";
      if (collapsed) root.removeAttribute("data-side"); else root.setAttribute("data-side", "collapsed");
      try {
        if (collapsed) localStorage.removeItem(SIDE_KEY); else localStorage.setItem(SIDE_KEY, "collapsed");
      } catch (err) {}
      syncToggle();
    }
  });
  document.addEventListener("animationend", function (e) {
    var g = e.target instanceof Element ? e.target.closest("#p-side-nav .p-group") : null;
    if (g) g.classList.remove("is-anim");
  });
  // Keep the position the menu had when a link in it was clicked (the scroll save waits for a frame).
  document.addEventListener("htmx:beforeSwap", saveScroll);
  document.addEventListener("htmx:afterSwap", init);
  document.addEventListener("htmx:historyRestore", init);
  window.addEventListener("pagehide", saveScroll);
  init();
})();
