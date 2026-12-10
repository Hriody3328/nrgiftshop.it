/* Sidebar state. Loaded (blocking) right after the <aside>, so the scroll position is restored before
   the first paint: opening another page leaves the menu exactly where it was. The hide / show choice
   itself is applied from theme.js in <head> (html[data-side]). No inline JS (CSP). */
(function () {
  "use strict";
  var SCROLL_KEY = "nr-side-scroll";
  var SIDE_KEY = "nr-side";
  var nav = document.getElementById("p-side-nav");
  if (nav) {
    // Groups: open / closed state is remembered for the session; the group with the current page is always open.
    var GROUPS_KEY = "nr-side-groups";
    var groups = Array.prototype.slice.call(nav.querySelectorAll(".p-group"));
    var openKeys = null;
    try { openKeys = JSON.parse(sessionStorage.getItem(GROUPS_KEY) || "null"); } catch (e) {}
    function setOpen(g, open) {
      g.classList.toggle("is-open", open);
      g.querySelector(".p-ghead").setAttribute("aria-expanded", open ? "true" : "false");
    }
    function saveGroups() {
      var keys = groups.filter(function (g) { return g.classList.contains("is-open"); })
        .map(function (g) { return g.getAttribute("data-group"); });
      try { sessionStorage.setItem(GROUPS_KEY, JSON.stringify(keys)); } catch (e) {}
    }
    if (Array.isArray(openKeys)) {
      groups.forEach(function (g) {
        setOpen(g, g.classList.contains("has-on") || openKeys.indexOf(g.getAttribute("data-group")) !== -1);
      });
    }
    groups.forEach(function (g) {
      g.querySelector(".p-ghead").addEventListener("click", function () {
        var opening = !g.classList.contains("is-open");
        setOpen(g, opening);
        // Animate only a click-open, never the groups already open when a page loads.
        g.classList.toggle("is-anim", opening);
        saveGroups();
      });
      g.addEventListener("animationend", function () { g.classList.remove("is-anim"); });
    });
    saveGroups();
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
        try { sessionStorage.setItem(SCROLL_KEY, String(nav.scrollTop)); } catch (e) {}
      });
    }, { passive: true });
    window.addEventListener("pagehide", function () {
      try { sessionStorage.setItem(SCROLL_KEY, String(nav.scrollTop)); } catch (e) {}
    });
  }

  var button = document.querySelector("[data-side-toggle]");
  if (!button) return;
  var root = document.documentElement;
  function sync() {
    var collapsed = root.getAttribute("data-side") === "collapsed";
    button.setAttribute("aria-expanded", collapsed ? "false" : "true");
    var label = collapsed ? button.dataset.labelShow : button.dataset.labelHide;
    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);
  }
  button.addEventListener("click", function () {
    var collapsed = root.getAttribute("data-side") === "collapsed";
    if (collapsed) root.removeAttribute("data-side"); else root.setAttribute("data-side", "collapsed");
    try {
      if (collapsed) localStorage.removeItem(SIDE_KEY); else localStorage.setItem(SIDE_KEY, "collapsed");
    } catch (e) {}
    sync();
  });
  sync();
})();
