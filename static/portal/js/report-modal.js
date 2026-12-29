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
    const xlsx = d.querySelector("[data-rm-xlsx]");
    xlsx.setAttribute("href", link.getAttribute("data-xlsx") || "");
    xlsx.hidden = !link.getAttribute("data-xlsx"); // a report without an Excel file (the ticket)
    resetShare(d);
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

  // Share: the PDF as a file through the system share sheet (WhatsApp, imo, Gmail...). Shown only
  // where the browser can share files (phones; it needs https or localhost). The PDF is fetched on
  // the tap; if the fetch took long enough for the browser to drop the tap, the file is kept and the
  // button asks for a second tap, which shares at once.
  let shareFile = null; // {href, file}

  function canShareFiles() {
    if (!window.isSecureContext || typeof navigator.share !== "function" || typeof navigator.canShare !== "function") return false;
    try {
      return navigator.canShare({ files: [new File(["x"], "x.pdf", { type: "application/pdf" })] });
    } catch (e) {
      return false;
    }
  }

  function resetShare(d) {
    const btn = d.querySelector("[data-rm-share]");
    if (!btn) return;
    btn.hidden = !canShareFiles();
    btn.classList.remove("is-busy");
    setShareName(btn, false);
  }

  // The button is an icon: its name (aria-label, title, the hidden label) says "tap again" when the
  // tap ran out, and .is-again makes it pulse.
  function setShareName(btn, again) {
    if (!btn.dataset.label) btn.dataset.label = btn.getAttribute("aria-label") || "";
    const name = again ? btn.getAttribute("data-again") || btn.dataset.label : btn.dataset.label;
    btn.setAttribute("aria-label", name);
    btn.title = name;
    const label = btn.querySelector("[data-rm-share-label]");
    if (label) label.textContent = name;
    btn.classList.toggle("is-again", again);
  }

  function fileName(response, fallback) {
    const cd = response.headers.get("Content-Disposition") || "";
    const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    if (star) {
      try {
        return decodeURIComponent(star[1]);
      } catch (e) { /* fall through */ }
    }
    const plain = /filename="?([^";]+)"?/i.exec(cd);
    return plain ? plain[1] : fallback;
  }

  async function share(d, btn) {
    const href = d.querySelector("[data-rm-pdf]").getAttribute("href");
    const title = d.querySelector("#rm-title").textContent.replace(/\s+/g, " ").trim();
    try {
      if (!shareFile || shareFile.href !== href) {
        btn.classList.add("is-busy");
        const response = await fetch(href, { credentials: "same-origin" });
        const type = response.headers.get("Content-Type") || "";
        if (!response.ok || !type.includes("pdf")) throw new Error("no pdf");
        const blob = await response.blob();
        shareFile = { href, file: new File([blob], fileName(response, "report.pdf"), { type: "application/pdf" }) };
        btn.classList.remove("is-busy");
      }
      await navigator.share({ files: [shareFile.file], title });
      setShareName(btn, false);
    } catch (e) {
      btn.classList.remove("is-busy");
      if (e && e.name === "AbortError") return; // the user closed the share sheet
      if (e && e.name === "NotAllowedError" && shareFile && shareFile.href === href) {
        setShareName(btn, true); // the tap ran out
        return;
      }
      window.location.href = href; // anything else: the plain download
    }
  }

  document.addEventListener("click", (event) => {
    const btn = event.target instanceof Element ? event.target.closest("[data-rm-share]") : null;
    const d = dialog();
    if (!btn || !d || !d.open) return;
    event.preventDefault();
    share(d, btn);
  });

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
