/* Print buttons. CSP-safe: no inline handler. [data-print] prints the page; with data-print-frame it
   prints the report in the frame of its viewer or report modal (plan-025). */
(function () {
  "use strict";
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("[data-print]") : null;
    if (!target) return;
    if (!target.hasAttribute("data-print-frame")) {
      window.print();
      return;
    }
    // the frame of the report the button belongs to: the viewer's or the report modal's
    const box = target.closest("[data-report], [data-report-modal-box]");
    const frame = (box || document).querySelector("iframe[data-report-frame]");
    if (!frame || !frame.contentWindow) return;
    frame.contentWindow.focus();
    frame.contentWindow.print();
    target.focus(); // back from the report, so Esc and Tab work on the page again
  });
})();
