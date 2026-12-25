/* The report modal (plan-025 change 1). A link with data-report-modal (portal/reports/_modal_link.html)
 * opens its report in the portal's <dialog id="report-modal"> (portal/reports/_modal.html) instead of
 * going to the viewer page: the page and its URL stay. The frame is the report's own scriptless,
 * sandboxed document; it is made on open and removed on close, so nothing loads in the background.
 * A modified click (new tab) or no JS still goes to the viewer page (the link's href).
 *
 * Motion is CSS (reports.css .rm-*): this file only toggles classes and waits for the close
 * animation. CSP-safe: no inline style, no inline handler. Every listener is on the document, so it
 * keeps working after a boosted page change replaces the dialog (D0011).
 */
(function () {
  "use strict";
  if (window.__reportModal) return;
  window.__reportModal = true;

  const TIMEOUT_MS = 20000;
  const CLOSE_MS = 320; // longer than the close animation, in case animationend never comes
  const LOCK = "rm-lock"; // on <html>: the page under the modal does not scroll
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let timer = 0;
  let opener = null;

  function dialog() {
    return document.getElementById("report-modal");
  }

  function boxOf(d) {
    return d.querySelector("[data-report-modal-box]");
  }

  function setState(d, state) {
    boxOf(d).setAttribute("data-state", state);
    d.querySelectorAll("[data-print-frame]").forEach((b) => { b.disabled = state !== "ready"; });
  }

  // null: the frame shows a page we may not read (a refused frame: login, 403, 404, 500)
  function docOf(frame) {
    try {
      return frame.contentDocument;
    } catch (e) {
      return null;
    }
  }

  function check(d, frame) {
    const doc = docOf(frame);
    if (doc && doc.URL === "about:blank") return; // not there yet
    window.clearTimeout(timer);
    const ready = Boolean(doc && doc.querySelector('meta[name="report-doc"]'));
    setState(d, ready ? "ready" : "error");
    // Esc with the focus inside the report (a tap on it, Print): the frame runs no script, so the
    // key is heard from here (same origin).
    if (ready) {
      doc.addEventListener("keydown", (event) => {
        if (event.key === "Escape") close(d);
      });
    }
  }

  function removeFrame(d) {
    d.querySelectorAll("iframe[data-report-frame]").forEach((frame) => frame.remove());
  }

  function makeFrame(d, link) {
    const frame = document.createElement("iframe");
    frame.id = "rm-frame";
    frame.className = "rm-frame";
    frame.setAttribute("data-report-frame", "");
    frame.setAttribute("sandbox", "allow-same-origin allow-modals");
    frame.setAttribute("referrerpolicy", "same-origin");
    frame.title = d.querySelector("#rm-title").textContent.replace(/\s+/g, " ").trim();
    frame.addEventListener("load", () => check(d, frame));
    frame.src = link.getAttribute("data-doc"); // before it is in the page: no about:blank load
    d.querySelector("[data-rm-stage]").appendChild(frame);
  }

  function open(link) {
    const d = dialog();
    if (!d || typeof d.showModal !== "function" || d.open) return false;
    d.querySelector("[data-rm-kind]").textContent = link.getAttribute("data-kind") || "";
    d.querySelector("[data-rm-ref]").textContent = link.getAttribute("data-ref") || "";
    d.querySelector("[data-rm-pdf]").setAttribute("href", link.getAttribute("data-pdf"));
    d.querySelector("[data-rm-xlsx]").setAttribute("href", link.getAttribute("data-xlsx"));
    d.querySelector("[data-rm-page]").setAttribute("href", link.getAttribute("href"));
    removeFrame(d);
    setState(d, "loading");
    makeFrame(d, link);
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      if (boxOf(d).getAttribute("data-state") === "loading") setState(d, "error");
    }, TIMEOUT_MS);
    opener = link;
    d.classList.remove("rm-closing");
    document.documentElement.classList.add(LOCK);
    d.showModal();
    return true;
  }

  function close(d, now) {
    if (!d || !d.open) return;
    window.clearTimeout(timer);
    if (now || reduced.matches) {
      d.classList.remove("rm-closing");
      d.close();
      return;
    }
    if (d.classList.contains("rm-closing")) return;
    d.classList.add("rm-closing");
    let done = false;
    const finish = (event) => {
      if (done || (event && event.target !== d)) return;
      done = true;
      d.removeEventListener("animationend", finish);
      d.classList.remove("rm-closing");
      if (d.open) d.close();
    };
    d.addEventListener("animationend", finish);
    window.setTimeout(finish, CLOSE_MS);
  }

  // Open: before htmx sees the click (capture), so the page does not change.
  document.addEventListener(
    "click",
    (event) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target instanceof Element ? event.target.closest("a[data-report-modal]") : null;
      if (!link || !open(link)) return;
      event.preventDefault();
      event.stopPropagation();
    },
    true,
  );

  // Close: the ✕ button, or a tap on the backdrop (a click on the dialog itself, outside its box).
  document.addEventListener("click", (event) => {
    const d = dialog();
    if (!d || !d.open) return;
    const target = event.target;
    if (target === d || (target instanceof Element && target.closest("[data-rm-close]"))) close(d);
  });

  // Esc: animate the close instead of the browser's instant one.
  document.addEventListener(
    "cancel",
    (event) => {
      const d = dialog();
      if (event.target !== d) return;
      event.preventDefault();
      close(d);
    },
    true,
  );

  // After any close: drop the frame, let the page scroll, give the focus back to the link.
  document.addEventListener(
    "close",
    (event) => {
      const d = dialog();
      if (event.target !== d) return;
      window.clearTimeout(timer);
      removeFrame(d);
      document.documentElement.classList.remove(LOCK);
      if (opener && opener.isConnected) opener.focus({ preventScroll: true });
      opener = null;
    },
    true,
  );

  // A page change in place (Back, a restore) never keeps the modal or the scroll lock.
  function closeNow() {
    close(dialog(), true);
    document.documentElement.classList.remove(LOCK);
  }
  document.addEventListener("htmx:beforeHistorySave", closeNow);
  document.addEventListener("htmx:historyRestore", closeNow);
})();
