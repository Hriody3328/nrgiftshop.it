/* HTMX glue (CSP-safe): CSRF header on every request, disable-on-request. No hx-on, no eval. */
(function () {
  "use strict";

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  document.addEventListener("htmx:configRequest", (event) => {
    event.detail.headers["X-CSRFToken"] = csrfToken();
    // The product edit page tells the server which version it was loaded from (see PageStateMiddleware).
    const loaded = document.getElementById("id_loaded_at");
    if (loaded && loaded.value) event.detail.headers["X-Loaded-At"] = loaded.value;
  });

  // While a request is in flight the triggering button is disabled (no double submit).
  document.addEventListener("htmx:beforeRequest", (event) => {
    const el = event.detail.elt;
    if (el && el.matches && el.matches("button, input[type=submit]")) el.disabled = true;
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    const el = event.detail.elt;
    if (el && el.matches && el.matches("button, input[type=submit]")) el.disabled = false;
  });
})();
