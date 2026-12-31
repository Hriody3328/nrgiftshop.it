/* Portal behaviour: sheets, show-password toggle, disable-on-submit, field error ARIA. No inline JS. */
(function () {
  "use strict";

  /* ---- sheets (More / Quick add) ---- */
  let openSheet = null;
  let opener = null;

  function setSheet(sheet, open, trigger) {
    if (!sheet) return;
    sheet.classList.toggle("open", open);
    if (open) {
      sheet.removeAttribute("inert");
      opener = trigger || null;
      openSheet = sheet;
      document.body.classList.add("noscroll");
      const first = sheet.querySelector(".p-sheet-head button, a");
      first && first.focus();
    } else {
      sheet.setAttribute("inert", "");
      document.body.classList.remove("noscroll");
      openSheet = null;
      opener && opener.focus({ preventScroll: true });
    }
  }

  document.addEventListener("click", (e) => {
    const open = e.target.closest("[data-sheet-open]");
    if (open) {
      setSheet(document.getElementById(open.dataset.sheetOpen), true, open);
      return;
    }
    if (e.target.closest("[data-sheet-close]") && openSheet) setSheet(openSheet, false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && openSheet) setSheet(openSheet, false);
  });
  // a tile in the sheet opened another page without a reload (D0011): that page comes with its sheets closed
  document.addEventListener("htmx:afterSwap", () => {
    if (openSheet && !openSheet.isConnected) {
      openSheet = null;
      opener = null;
    }
  });

  /* ---- theme buttons and the popovers (profile menu, details[data-popover] such as the orders Filters):
     a click outside or Escape closes them ---- */
  const POPOVERS = "details.p-profile[open], details[data-popover][open]";
  document.addEventListener("click", (e) => {
    const set = e.target.closest("[data-theme-set]");
    if (set && window.nrTheme) window.nrTheme.set(set.dataset.themeSet);
    if (e.target.closest("[data-theme-toggle]") && window.nrTheme) window.nrTheme.toggle();
    document.querySelectorAll(POPOVERS).forEach((d) => {
      if (!d.contains(e.target)) d.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    document.querySelectorAll(POPOVERS).forEach((d) => {
      d.removeAttribute("open");
      const s = d.querySelector("summary");
      s && s.focus();
    });
  });

  /* ---- show / hide password ---- */
  const eye = '<svg class="pi" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  // every element matching `sel` inside `root` (root itself included): new content arrives in parts
  function within(root, sel) {
    const found = root.querySelectorAll ? Array.from(root.querySelectorAll(sel)) : [];
    if (root instanceof Element && root.matches(sel)) found.unshift(root);
    return found;
  }
  function addEyes(root) {
    within(root, "input[type=password]").forEach((input) => {
      if (input.parentNode && input.parentNode.classList && input.parentNode.classList.contains("pw")) return;
      const labels = document.body.dataset;
      const wrap = document.createElement("div");
      wrap.className = "pw";
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pw-toggle";
      btn.innerHTML = eye;
      btn.setAttribute("aria-label", labels.labelShow || "Show password");
      btn.setAttribute("aria-pressed", "false");
      btn.addEventListener("click", () => {
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.setAttribute("aria-pressed", show ? "true" : "false");
        btn.setAttribute("aria-label", (show ? document.body.dataset.labelHide : document.body.dataset.labelShow) || "Password");
      });
      wrap.appendChild(btn);
    });
  }

  /* ---- errors: tell assistive tech which input is invalid ---- */
  function markErrors(root) {
    within(root, ".fld.has-error").forEach((fld) => {
      const input = fld.querySelector("input, textarea, select");
      const err = fld.querySelector(".err");
      if (!input) return;
      input.setAttribute("aria-invalid", "true");
      if (err && err.id) input.setAttribute("aria-describedby", err.id);
    });
  }

  // On the first load and on every new page or fragment (pages change without a reload, D0011).
  function enhance(root) {
    addEyes(root);
    markErrors(root);
  }
  enhance(document);
  document.addEventListener("htmx:load", (e) => enhance(e.target));
  document.addEventListener("htmx:historyRestore", () => enhance(document));

  /* ---- disable submit buttons once a form is sent (no double submit) ----
     A boosted form (hx-boost, D0011) is sent by htmx, which cancels the browser submit:
     static/shared/nav.js disables its buttons for the time of the request instead. */
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement) || e.defaultPrevented) return;
    // Deferred: the browser has already read the clicked button's name/value.
    setTimeout(() => {
      const buttons = Array.from(form.querySelectorAll("button[type=submit], button:not([type]), input[type=submit]"));
      // Save buttons that sit outside the form (top bar) point at it with form="<id>".
      if (form.id) buttons.push(...document.querySelectorAll('button[form="' + CSS.escape(form.id) + '"]'));
      buttons.forEach((b) => {
        b.disabled = true;
        b.setAttribute("aria-busy", "true");
      });
    }, 0);
  });
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    document.querySelectorAll("button[aria-busy=true]").forEach((b) => {
      b.disabled = false;
      b.removeAttribute("aria-busy");
    });
  });
})();

/* Toasts (owner 2026-12-20): the messages of a save show at the bottom right (templates/portal/base.html)
   and close by themselves after a few seconds; errors stay until closed. Hover or focus keeps a toast
   open. Pages change in place (D0011), so every htmx:load arms the toasts it brought; a page kept in
   the history is saved without its toasts, so Back never shows an old message again. */
(function () {
  "use strict";
  if (window.__nrToasts) return;
  window.__nrToasts = true;

  const LIFE = { success: 5000, info: 6000, warning: 9000 }; // ms; errors: until closed
  const armed = new WeakSet();

  function close(li) {
    if (!li || li.hidden || li.classList.contains("is-out")) return;
    li.classList.add("is-out");
    const done = () => { li.hidden = true; };
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { done(); return; }
    li.addEventListener("transitionend", done, { once: true });
    window.setTimeout(done, 400);
  }

  function arm(li) {
    if (armed.has(li)) return;
    armed.add(li);
    if (li.classList.contains("error")) return;
    const kind = Object.keys(LIFE).find((k) => li.classList.contains(k));
    let left = LIFE[kind || "success"];
    let started = Date.now();
    let timer = window.setTimeout(() => close(li), left);
    const pause = () => { window.clearTimeout(timer); left -= Date.now() - started; };
    const resume = () => {
      started = Date.now();
      window.clearTimeout(timer);
      timer = window.setTimeout(() => close(li), Math.max(left, 1500));
    };
    li.addEventListener("mouseenter", pause);
    li.addEventListener("mouseleave", resume);
    li.addEventListener("focusin", pause);
    li.addEventListener("focusout", resume);
  }

  function setUp() { document.querySelectorAll("[data-toast]").forEach(arm); }

  document.addEventListener("click", (e) => {
    const btn = e.target instanceof Element ? e.target.closest("[data-toast-close]") : null;
    if (btn) close(btn.closest("[data-toast]"));
  });
  document.addEventListener("keydown", (e) => {
    // Escape closes the toast that holds the focus
    if (e.key !== "Escape" || !(document.activeElement instanceof Element)) return;
    const li = document.activeElement.closest("[data-toast]");
    if (li) close(li);
  });
  document.addEventListener("htmx:beforeHistorySave", () => {
    document.querySelectorAll("[data-toast]").forEach((li) => { li.hidden = true; });
  });
  document.addEventListener("htmx:load", setUp);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setUp);
  else setUp();

  /* the note on the "Counter sale" pill ([data-o-tip]): shown until it is closed once in this browser;
     the pill opens and closes it afterwards */
  const TIP_KEY = "nr-counter-note-closed";
  function setTip(open) {
    const btn = document.querySelector("[data-o-tip]");
    const tip = btn && document.getElementById(btn.getAttribute("aria-controls"));
    if (!tip) return;
    tip.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
  }
  function firstTip() {
    let closed = false;
    try { closed = localStorage.getItem(TIP_KEY) === "1"; } catch (_) { /* storage off: show it */ }
    if (!closed) setTip(true);
  }
  function closeTip() {
    setTip(false);
    try { localStorage.setItem(TIP_KEY, "1"); } catch (_) { /* storage off */ }
  }
  document.addEventListener("click", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    const btn = t.closest("[data-o-tip]");
    if (t.closest("[data-o-tip-close]")) { closeTip(); const b = document.querySelector("[data-o-tip]"); if (b) b.focus(); }
    else if (btn) { if (btn.getAttribute("aria-expanded") === "true") closeTip(); else setTip(true); }
  });
  document.addEventListener("htmx:afterSettle", (e) => { if (e.detail && e.detail.target === document.body) firstTip(); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", firstTip); else firstTip();
})();

/* ---- copy a code (coupon list menu, coupon detail): <button data-copy="CODE" data-copied="Copied">.
   The label says "Copied" for two seconds and a hidden status line tells screen readers; an open
   "..." menu closes. Clipboard API first (https and localhost), a selected textarea when it is missing. */
(function () {
  "use strict";
  function fallback(text) {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "sr-only";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    area.remove();
    return ok ? Promise.resolve() : Promise.reject(new Error("copy"));
  }
  function announce(text) {
    let live = document.getElementById("p-copy-live");
    if (!live) {
      live = document.createElement("p");
      live.id = "p-copy-live";
      live.className = "sr-only";
      live.setAttribute("role", "status");
      document.body.appendChild(live);
    }
    live.textContent = "";
    window.setTimeout(() => { live.textContent = text; }, 30);
  }
  document.addEventListener("click", (e) => {
    const btn = e.target instanceof Element ? e.target.closest("[data-copy]") : null;
    if (!btn) return;
    e.preventDefault();
    const text = btn.getAttribute("data-copy") || "";
    const done = btn.getAttribute("data-copied") || "Copied";
    const copy = navigator.clipboard && window.isSecureContext
      ? navigator.clipboard.writeText(text).catch(() => fallback(text))
      : fallback(text);
    copy.then(() => {
      const label = btn.querySelector("span");
      if (label && !btn.dataset.label) btn.dataset.label = label.textContent;
      if (label) label.textContent = done;
      btn.classList.add("is-copied");
      announce(done + ": " + text);
      window.clearTimeout(Number(btn.dataset.timer || 0));
      btn.dataset.timer = String(window.setTimeout(() => {
        btn.classList.remove("is-copied");
        if (label && btn.dataset.label) label.textContent = btn.dataset.label;
        const menu = btn.closest("details[open]");
        if (menu) menu.removeAttribute("open");
      }, 1400));
    }, () => { btn.classList.add("is-failed"); });
  });

  /* the phone strip of status cards scrolls sideways: bring the chosen card into view */
  function showChosen(root) {
    const scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll(".cp-stats .s-stat.on").forEach((card) => {
      const strip = card.parentElement;
      if (!strip || strip.scrollWidth <= strip.clientWidth) return;
      const box = strip.getBoundingClientRect();
      const r = card.getBoundingClientRect();
      if (r.right > box.right) strip.scrollLeft += r.right - box.right + 16;  /* only when it is cut */
    });
  }
  document.addEventListener("htmx:load", (e) => showChosen(e.target));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => showChosen(document));
  else showChosen(document);
})();

/* ---- a link that opens #pe-modal on any page (the account menu's Change password,
   <a href="full page" hx-boost="false" data-pe-ensure="dialog url">). On the htmx portal shell it becomes a
   dialog link here; on a plain page (data-shell="portal-plain": gated money forms carry no hx-*) it stays
   a normal link to the full page. A page without its own dialog gets the copy from
   <template id="pe-modal-tpl"> (base.html) before htmx sends the request (capture phase: this runs before
   htmx's own click handler). The profile menu closes. */
(function () {
  "use strict";
  function arm(root) {
    if (!window.htmx || document.body.dataset.shell !== "portal") return;
    const scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll("a[data-pe-ensure]:not([hx-get])").forEach((link) => {
      const url = link.getAttribute("data-pe-ensure");
      if (!url) return;
      link.setAttribute("hx-get", url + (url.indexOf("?") < 0 ? "?" : "&") + "modal=1");
      link.setAttribute("hx-target", "#pe-modal-body");
      link.setAttribute("hx-swap", "innerHTML");
      link.setAttribute("hx-push-url", "false");
      link.setAttribute("data-nav-problem", "");
      window.htmx.process(link);
    });
  }
  document.addEventListener("htmx:load", (e) => arm(e.target));
  document.addEventListener("click", (e) => {
    const link = e.target instanceof Element ? e.target.closest("[data-pe-ensure][hx-get]") : null;
    if (!link) return;  /* not armed (plain page): a normal link to the full page */
    if (!document.getElementById("pe-modal")) {
      const tpl = document.getElementById("pe-modal-tpl");
      if (tpl && tpl.content) document.body.appendChild(tpl.content.cloneNode(true));
    }
    const menu = link.closest("details[open]");
    if (menu) menu.removeAttribute("open");
  }, true);
})();
