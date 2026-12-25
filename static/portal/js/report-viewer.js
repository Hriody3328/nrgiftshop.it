/* The report viewer (plan-025): sizes the report's frame to its content, so the page scrolls once,
 * and sets data-state (loading, ready, error) on the viewer. The frame is same-origin and runs no
 * script, so everything happens from here. Starts on htmx:load (pages change in place, D0011);
 * CSP-safe: the height is set through the CSSOM.
 */
(function () {
  "use strict";
  if (window.__reportViewer) return;
  window.__reportViewer = true;

  const TIMEOUT_MS = 20000;
  const RECHECK_MS = [250, 1000, 3000]; // fonts and the logo can still change the height
  const started = new WeakSet();

  // null: the frame shows a page we may not read (a refused frame: login, 403, 404, 500)
  function docOf(frame) {
    try {
      return frame.contentDocument;
    } catch (e) {
      return null;
    }
  }

  function setState(box, state) {
    box.setAttribute("data-state", state);
    box.querySelectorAll("[data-print-frame]").forEach((b) => { b.disabled = state !== "ready"; });
  }

  // the wrapper's height, not the document's: scrollHeight never gets smaller than the frame
  function measure(frame) {
    const doc = docOf(frame);
    const wrap = doc && doc.querySelector(".r-doc");
    if (!wrap) return;
    const height = Math.ceil(wrap.getBoundingClientRect().height);
    if (height > 0 && frame.style.height !== height + "px") frame.style.height = height + "px";
  }

  function check(box, frame) {
    const doc = docOf(frame);
    if (doc && doc.URL === "about:blank") return; // not there yet
    if (!doc || !doc.querySelector('meta[name="report-doc"]')) {
      setState(box, "error");
      return;
    }
    setState(box, "ready");
    measure(frame);
    RECHECK_MS.forEach((ms) => window.setTimeout(() => measure(frame), ms));
    if (doc.fonts) doc.fonts.ready.then(() => measure(frame));
  }

  function init(box) {
    const frame = box.querySelector("iframe[data-report-frame]");
    if (!frame || started.has(frame)) return;
    started.add(frame);
    frame.addEventListener("load", () => check(box, frame));
    if (window.ResizeObserver) {
      // a new width (rotation, sidebar) changes the height of the content
      const observer = new ResizeObserver(() => {
        if (!frame.isConnected) observer.disconnect();
        else if (box.getAttribute("data-state") === "ready") measure(frame);
      });
      observer.observe(frame);
    }
    window.setTimeout(() => {
      if (box.getAttribute("data-state") === "loading") setState(box, "error");
    }, TIMEOUT_MS);
    // the frame may have finished before this script ran
    const doc = docOf(frame);
    if (!doc || doc.readyState === "complete") check(box, frame);
  }

  function scan() {
    document.querySelectorAll("[data-report]").forEach(init);
  }
  scan();
  document.addEventListener("htmx:load", scan);
  document.addEventListener("htmx:historyRestore", scan);
})();
