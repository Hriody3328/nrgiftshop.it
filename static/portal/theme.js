/* Runs in <head> before first paint so there is no light flash. Sets html[data-theme] to
   "light" or "dark"; the choice (light | dark | auto) is kept in localStorage. */
(function () {
  "use strict";
  var KEY = "nr-theme";
  var root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function pref() {
    try { var v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : "auto"; } catch (e) { return "auto"; }
  }
  function apply() {
    var p = pref();
    var dark = p === "dark" || (p === "auto" && mq && mq.matches);
    root.setAttribute("data-theme", dark ? "dark" : "light");
    root.setAttribute("data-theme-pref", p);
    syncButtons(p);
  }
  function syncButtons(p) {
    var buttons = document.querySelectorAll("[data-theme-set]");
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].setAttribute("aria-pressed", buttons[i].getAttribute("data-theme-set") === p ? "true" : "false");
    }
  }
  window.nrTheme = {
    set: function (value) {
      try { if (value === "auto") localStorage.removeItem(KEY); else localStorage.setItem(KEY, value); } catch (e) {}
      apply();
    },
    toggle: function () { this.set(root.getAttribute("data-theme") === "dark" ? "light" : "dark"); }
  };
  try { if (localStorage.getItem("nr-side") === "collapsed") root.setAttribute("data-side", "collapsed"); } catch (e) {}
  apply();
  function resync() { syncButtons(pref()); }
  document.addEventListener("DOMContentLoaded", resync);
  // pages change without a reload (D0011): the new page's buttons get the pressed state too
  document.addEventListener("htmx:afterSwap", resync);
  document.addEventListener("htmx:historyRestore", resync);
  if (mq && mq.addEventListener) mq.addEventListener("change", apply);
})();
