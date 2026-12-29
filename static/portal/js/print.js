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

  /* The 80 mm till ticket: the language picked under "Sale done" ([data-tk-lang],
     templates/portal/counter/_ticket_print.html) goes into every ticket link ([data-tk-link], a report
     modal link: its page, frame and PDF) and is remembered for the next sale and the order pages. */
  const TICKET_KEY = "nr.ticket.lang";
  const TICKET_LANGS = ["it", "en"];
  function ticketLang(root, lang) {
    if (TICKET_LANGS.indexOf(lang) < 0) return;
    const q = "?lang=" + lang;
    root.querySelectorAll('[data-tk-lang][value="' + lang + '"]').forEach((i) => { i.checked = true; });
    root.querySelectorAll("[data-tk-link]").forEach((link) => {
      const base = link.dataset.tkBase;
      link.setAttribute("href", base + q);
      link.setAttribute("data-doc", base + "doc/" + q);
      link.setAttribute("data-pdf", base + "pdf/" + q);
    });
  }
  document.addEventListener("change", (event) => {
    const input = event.target instanceof Element ? event.target.closest("[data-tk-lang]") : null;
    if (!input) return;
    ticketLang(document, input.value);
    try { localStorage.setItem(TICKET_KEY, input.value); } catch (_) { /* private mode */ }
  });
  document.addEventListener("htmx:load", (event) => {
    const el = event.target instanceof Element ? event.target : null;
    if (!el) return;
    let lang = null;
    try { lang = localStorage.getItem(TICKET_KEY); } catch (_) { return; }
    if (lang) ticketLang(el.parentNode || el, lang);
  });
})();
