/* Print button of the packing slip and the receipt. CSP-safe: no inline handler. */
(function () {
  "use strict";
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("[data-print]") : null;
    if (target) window.print();
  });
})();
