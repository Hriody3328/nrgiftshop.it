/* Boosted navigation (D0011): pages change without a browser reload.
 *
 * htmx `hx-boost` on <body> turns links and forms into AJAX requests that swap the body and push
 * the URL. This file adds what a real page load would do and htmx does not:
 *  - a thin progress bar at the top while a page is loading (also on back / forward);
 *  - shell guard: an answer from another page shell (login, account, money step, the shop, the
 *    error pages), a non-HTML answer, a deploy with new scripts, or a network failure on a GET
 *    makes the browser load the URL normally instead;
 *  - a POST is never sent again on its own: when its outcome is unknown (an error page outside the
 *    portal, a proxy error, a lost connection) the buttons stay off and a banner asks to reload
 *    and check first;
 *  - while a POST is on its way the page is inert, so no other click can replace its answer;
 *  - head merge: the new page's stylesheets are added before the swap (#main stays hidden until
 *    they load, max 4 s) and the old page's extra ones are removed after it; the referrer and
 *    csrf-token metas are copied; htmx itself updates <title>;
 *  - <body> class / data-* are copied from the new page;
 *  - error pages (4xx / 5xx) of the same shell are shown as the whole page, as a normal load would;
 *  - after the swap: scroll to the top or to the #anchor (also one from a redirect), then focus
 *    #main for screen readers;
 *  - the submit buttons of a boosted form are disabled while it is sent (no double submit).
 *  - a page that a dialog or the server moves to (HX-Location, htmx.ajax into <body>) gets the same
 *    head merge; the scroll and the focus stay when it is the page that was already shown.
 * CSP-safe: no inline code, no eval; the bar and the banner are styled by classes in nav.css.
 */
(function () {
  "use strict";
  if (window.__navBoost) return;
  window.__navBoost = true;

  const root = document.documentElement;
  const CSS_WAIT_MS = 4000;
  const COPY_META = ["referrer", "csrf-token"];
  const ANCHOR_COOKIE = "nav-anchor"; // set by apps.core.middleware.HtmxBoostMiddleware

  /* ---------- progress bar ---------- */
  const bar = document.createElement("div");
  bar.className = "nav-bar";
  bar.setAttribute("aria-hidden", "true");
  root.appendChild(bar);
  const live = new Set(); // in-flight request keys (xhr or a history path)
  let cssWait = Promise.resolve();
  let endTimer = 0;
  let watchdog = 0;

  function barStart(key) {
    const first = live.size === 0;
    live.add(key);
    if (!first) return;
    clearTimeout(endTimer);
    bar.classList.remove("is-end");
    void bar.offsetWidth; // restart the run animation
    bar.classList.add("is-on");
    root.classList.add("nav-busy");
    clearTimeout(watchdog);
    watchdog = setTimeout(barReset, 30000);
  }
  function barStop(key) {
    if (!live.delete(key) || live.size) return;
    cssWait.then(() => {
      if (live.size) return;
      clearTimeout(watchdog);
      root.classList.remove("nav-busy");
      bar.classList.remove("is-on");
      bar.classList.add("is-end");
      endTimer = setTimeout(() => bar.classList.remove("is-end"), 500);
    });
  }
  function barReset() {
    live.clear();
    root.classList.remove("nav-busy", "nav-wait");
    bar.classList.remove("is-on", "is-end");
    unlockPage();
  }

  /* ---------- helpers ---------- */
  function shellOf(doc) {
    return doc && doc.body ? doc.body.getAttribute("data-shell") || "" : "";
  }
  function metaOf(doc, name) {
    const all = doc && doc.head ? doc.head.querySelectorAll('meta[name="' + name + '"]') : [];
    return all.length ? all[all.length - 1].getAttribute("content") || "" : null;
  }
  function parse(html) {
    return new DOMParser().parseFromString(String(html || ""), "text/html");
  }
  function isPageSwap(detail) {
    return !!(detail && detail.target === document.body && (detail.boosted || (detail.xhr && detail.xhr.__navPage)));
  }
  function isNav(detail) {
    if (!detail) return false;
    if (detail.boosted) return true;
    const elt = detail.elt;
    return !!(elt && elt.closest && elt.closest("[data-nav-progress]"));
  }
  function verbOf(detail) {
    return String((detail.requestConfig && detail.requestConfig.verb) || "get").toLowerCase();
  }
  function requestPath(detail) {
    const p = detail.pathInfo || {};
    return p.finalRequestPath || p.requestPath || (detail.requestConfig && detail.requestConfig.path) || location.href;
  }
  function absolute(path) {
    return new URL(path, location.href).href;
  }
  function readCookie(name) {
    const m = document.cookie.match(new RegExp("(?:^|;\\s*)" + name + "=([^;]*)"));
    return m ? decodeURIComponent(m[1]) : "";
  }
  function dropCookie(name) {
    document.cookie = name + "=; Max-Age=0; Path=/; SameSite=Lax";
  }

  /* ---------- leaving: a normal page load has started; nothing else may be sent ---------- */
  let leaving = false;
  function hardLoad(url) {
    leaving = true;
    barReset();
    dropCookie(ANCHOR_COOKIE);
    location.assign(url);
  }

  /* ---------- the "outcome unknown" banner (a POST is never repeated on its own) ---------- */
  function showProblem(kind, status) {
    const labels = document.body ? document.body.dataset : {};
    const text = kind === "offline"
      ? labels.navOffline || "Connection lost. The action may have been saved: reload the page and check before you try again."
      : (labels.navError || "The server answered with an error ({status}). The action may or may not have been saved: reload the page and check before you try again.")
          .replace("{status}", String(status || "?"));
    let box = root.querySelector(":scope > .nav-alert");
    if (!box) {
      box = document.createElement("div");
      box.className = "nav-alert";
      box.setAttribute("role", "alert");
      const p = document.createElement("p");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nav-alert-btn";
      btn.addEventListener("click", () => {
        leaving = true;
        location.assign(location.href); // always a GET of the page the form was on
      });
      box.append(p, btn);
      root.appendChild(box);
    }
    box.querySelector("p").textContent = text;
    box.querySelector("button").textContent = labels.navReload || "Reload page";
    box.querySelector("button").focus();
  }

  /* ---------- a POST on its way: the page waits (its answer must not replace another page) ---------- */
  let postInFlight = null;
  function lockPage(xhr) {
    postInFlight = xhr;
    if (document.body) document.body.setAttribute("inert", "");
  }
  function unlockPage() {
    postInFlight = null;
    if (document.body) document.body.removeAttribute("inert");
  }
  let lastGet = null;

  /* ---------- head merge ---------- */
  let pendingDrops = [];
  let pendingBody = null;
  let wantedNow = new Set();

  function stylesheets(head) {
    return Array.from(head.querySelectorAll('link[rel="stylesheet"][href]'));
  }
  function mergeHead(doc) {
    const want = stylesheets(doc.head);
    const have = new Map(stylesheets(document.head).map((l) => [l.href, l]));
    const wanted = new Set();
    const added = [];
    let prev = null;
    want.forEach((w) => {
      const href = absolute(w.getAttribute("href"));
      wanted.add(href);
      let el = have.get(href);
      if (!el) {
        el = document.createElement("link");
        el.rel = "stylesheet";
        el.href = href;
        if (w.media) el.media = w.media;
        // keep the page's order: right after the previous wanted sheet
        if (prev && prev.parentNode === document.head) prev.after(el);
        else document.head.appendChild(el);
        added.push(el);
      }
      prev = el;
    });
    wantedNow = wanted;
    pendingDrops = Array.from(have.values()).filter((l) => !wanted.has(l.href));

    // page metas that matter after a swap: the referrer policy and the CSRF token used by htmx
    COPY_META.forEach((name) => {
      const value = metaOf(doc, name);
      if (value === null) return;
      const current = document.head.querySelectorAll('meta[name="' + name + '"]');
      if (current.length) current.forEach((m) => m.setAttribute("content", value));
      else {
        const m = document.createElement("meta");
        m.name = name;
        m.content = value;
        document.head.appendChild(m);
      }
    });

    if (added.length) {
      root.classList.add("nav-wait");
      const loads = added.map(
        (l) =>
          new Promise((done) => {
            l.addEventListener("load", done, { once: true });
            l.addEventListener("error", done, { once: true });
          })
      );
      const cap = new Promise((done) => setTimeout(done, CSS_WAIT_MS));
      cssWait = Promise.race([Promise.all(loads), cap]).then(() => root.classList.remove("nav-wait"));
    } else {
      cssWait = Promise.resolve();
    }
    pendingBody = doc.body;
  }
  function afterPageSwap(anchor, stay) {
    const src = pendingBody;
    pendingBody = null;
    if (src) {
      const body = document.body;
      const keep = Array.from(body.classList).filter((c) => c.indexOf("htmx-") === 0);
      Array.from(body.attributes).forEach((a) => {
        if (!src.hasAttribute(a.name)) body.removeAttribute(a.name);
      });
      Array.from(src.attributes).forEach((a) => {
        if (body.getAttribute(a.name) !== a.value) body.setAttribute(a.name, a.value);
      });
      keep.forEach((c) => body.classList.add(c));
    }
    const drops = pendingDrops;
    pendingDrops = [];
    // a quick next page may need a sheet again: only drop what the page shown now does not use
    cssWait.then(() => drops.forEach((l) => { if (!wantedNow.has(l.href)) l.remove(); }));

    // the #anchor of the link, or of the redirect that answered a form (the XHR loses it)
    const fromRedirect = readCookie(ANCHOR_COOKIE);
    if (fromRedirect) dropCookie(ANCHOR_COOKIE);
    const name = anchor || fromRedirect;
    const target = name ? document.getElementById(name) : null;
    if (target) {
      if (!anchor && !location.hash) history.replaceState(history.state, "", location.pathname + location.search + "#" + name);
      if (target instanceof HTMLDetailsElement) target.open = true;
      cssWait.then(() => target.scrollIntoView());
    } else if (!stay) {
      window.scrollTo(0, 0);
    }
  }
  function focusMain() {
    // after the page's CSS is in: a hidden #main cannot take the focus
    cssWait.then(() => {
      const main = document.getElementById("main");
      if (main && !main.contains(document.activeElement)) main.focus({ preventScroll: true });
      pageDone();
    });
  }
  // The new page is in, styled and focused: `nav:done` on document, and html[data-nav-seq] counts
  // up (browser tests wait for it instead of a page load).
  let seq = 0;
  function pageDone() {
    seq += 1;
    delete root.dataset.navPending;
    root.dataset.navSeq = String(seq);
    document.dispatchEvent(new CustomEvent("nav:done"));
  }

  /* ---------- double submit ---------- */
  const busyButtons = new WeakMap();
  function formButtons(form) {
    const list = Array.from(form.querySelectorAll("button[type=submit], button:not([type]), input[type=submit]"));
    if (form.id) list.push(...document.querySelectorAll('button[form="' + CSS.escape(form.id) + '"]'));
    return list.filter((b) => !b.disabled);
  }

  /* ---------- request lifecycle ---------- */
  document.addEventListener("htmx:beforeRequest", (e) => {
    const d = e.detail;
    if (!d || !d.boosted) return;
    // a normal load has started, or a POST is on its way: nothing else is sent
    if (leaving || postInFlight) e.preventDefault();
  });

  // The clicked button's name / value: htmx only knows it from click / focus tracking.
  document.addEventListener("htmx:configRequest", (e) => {
    const d = e.detail;
    const ev = d && d.triggeringEvent;
    const btn = ev && ev.submitter;
    const params = d && d.parameters;
    if (!d || !d.boosted || !btn || !btn.name || !params || typeof params.has !== "function") return;
    if (!params.has(btn.name)) params.append(btn.name, btn.value || "");
  });

  // beforeSend, not beforeRequest: another listener may still cancel a request in beforeRequest,
  // and a cancelled request never sends afterRequest (the bar would stay on)
  document.addEventListener("htmx:beforeSend", (e) => {
    const d = e.detail;
    if (!isNav(d)) return;
    barStart(d.xhr || d);
    if (!d.boosted) return;
    if (verbOf(d) === "get") {
      // a newer page wins: the older GET is dropped (a POST is never dropped)
      if (lastGet && lastGet !== d.xhr && lastGet.readyState !== 4) lastGet.abort();
      lastGet = d.xhr;
    } else {
      lockPage(d.xhr);
    }
    const elt = d.elt;
    if (elt instanceof HTMLFormElement) {
      const buttons = formButtons(elt);
      buttons.forEach((b) => {
        b.disabled = true;
        b.setAttribute("aria-busy", "true");
      });
      busyButtons.set(elt, buttons);
    }
  });

  // No isNav() here: after a body swap htmx sends this event from <body> (the clicked element is
  // gone), and barStop() ignores requests it never started.
  document.addEventListener("htmx:afterRequest", (e) => {
    const d = e.detail;
    if (!d) return;
    const xhr = d.xhr;
    if (xhr && xhr === postInFlight) unlockPage();
    if (xhr && xhr === lastGet) lastGet = null;
    const form = d.requestConfig && d.requestConfig.elt;
    const buttons = form && busyButtons.get(form);
    // outcome unknown (no answer to a POST, or an answer that could not be shown): the buttons
    // stay off until the page is reloaded and checked
    const unknown = d.boosted && verbOf(d) !== "get" && xhr && (xhr.status === 0 || xhr.__navUnknown);
    if (buttons && !leaving && !unknown) {
      busyButtons.delete(form);
      buttons.forEach((b) => {
        if (!b.isConnected) return;
        b.disabled = false;
        b.removeAttribute("aria-busy");
      });
    }
    barStop(xhr || d);
  });

  // A whole page swapped into <body> without a boosted link: HX-Location or htmx.ajax.
  function unboostedPage(d) {
    if (d.target !== document.body || !d.shouldSwap || d.xhr.status >= 400) return;
    const doc = parse(d.serverResponse);
    if (!shellOf(doc)) return; // a fragment, not a page
    const finalUrl = d.xhr.responseURL || absolute(requestPath(d));
    if (shellOf(doc) !== shellOf(document)) { // logged out meanwhile: the login page
      d.shouldSwap = false;
      hardLoad(finalUrl);
      return;
    }
    d.xhr.__navPage = finalUrl.split("#")[0] === location.href.split("#")[0] ? "same" : "new";
    mergeHead(doc);
  }
  document.addEventListener("htmx:beforeSwap", (e) => {
    const d = e.detail;
    if (!d || !d.xhr) return;
    if (!d.boosted) { unboostedPage(d); return; }
    const xhr = d.xhr;
    // the server aimed its answer at a part of the page (the password step in the portal's dialog)
    if (xhr.status < 400 && xhr.getResponseHeader("HX-Retarget") && d.target !== document.body) return;
    const type = xhr.getResponseHeader("Content-Type") || "";
    const finalUrl = xhr.responseURL || absolute(requestPath(d));
    const isGet = verbOf(d) === "get";
    const redirected = finalUrl !== absolute(requestPath(d));
    const doc = type.indexOf("text/html") === -1 ? null : parse(d.serverResponse);
    if (!doc || shellOf(doc) !== shellOf(document)) {
      d.shouldSwap = false;
      if (isGet || redirected) hardLoad(finalUrl); // a GET is safe to load again
      else {
        xhr.__navUnknown = true; // never re-send a POST: say so and let the person check
        showProblem("error", xhr.status);
      }
      return;
    }
    // new scripts after a deploy: load the page normally (a POST answer is still shown once)
    const version = metaOf(doc, "asset-version");
    if (version !== null && version !== metaOf(document, "asset-version") && (isGet || redirected)) {
      d.shouldSwap = false;
      hardLoad(finalUrl);
      return;
    }
    if (xhr.status >= 400) {
      // an error page of the same shell: show it as the whole page, as a normal page load would
      // (also when the click only meant to swap a part of the page, like a pager)
      d.shouldSwap = true;
      d.isError = false;
      if (d.target !== document.body) {
        d.target = document.body;
        d.selectOverride = "unset";
        d.swapOverride = "innerHTML";
      }
    }
    if (d.shouldSwap && isPageSwap(d)) mergeHead(doc);
  });

  document.addEventListener("htmx:afterSwap", (e) => {
    const d = e.detail;
    // swapped, not yet settled and styled: html[data-nav-pending] until `nav:done`
    if (d && (d.boosted || isPageSwap(d))) root.dataset.navPending = "1";
    if (!isPageSwap(d)) return;
    afterPageSwap(d.pathInfo && d.pathInfo.anchor, d.xhr && d.xhr.__navPage === "same");
  });

  document.addEventListener("htmx:afterSettle", (e) => {
    const d = e.detail;
    if (isPageSwap(d) && !(d.xhr && d.xhr.__navPage === "same")) focusMain();
    else if (isPageSwap(d)) cssWait.then(pageDone);
    else if (e.detail && e.detail.boosted) cssWait.then(pageDone); // a pager / sort swap
  });

  document.addEventListener("htmx:sendError", (e) => onNoAnswer(e.detail));
  document.addEventListener("htmx:timeout", (e) => onNoAnswer(e.detail));
  // hx-post buttons that are not boosted opt in with data-nav-problem (never a poll): a tap that
  // gets no answer, or an error answer, shows the same banner
  function asksForBanner(d) {
    return !!(d && !d.boosted && d.elt && d.elt.hasAttribute && d.elt.hasAttribute("data-nav-problem"));
  }
  document.addEventListener("htmx:responseError", (e) => {
    if (asksForBanner(e.detail) && !leaving) showProblem("error", e.detail.xhr && e.detail.xhr.status);
  });
  function onNoAnswer(d) {
    if (asksForBanner(d) && !leaving) showProblem("offline");
    if (!d || !d.boosted || leaving) return;
    if (verbOf(d) === "get") hardLoad(absolute(requestPath(d)));
    else showProblem("offline"); // it may have been saved: never sent again on its own
  }

  /* ---------- back / forward (history restore from the server) ---------- */
  let restoredFrom = "";
  document.addEventListener("htmx:historyCacheMiss", (e) => {
    const d = e.detail;
    barStart("history:" + d.path);
    // htmx only listens for a successful load: a lost connection would leave the old page up
    const fail = () => { if (!leaving) hardLoad(absolute(d.path)); };
    if (d.xhr) {
      d.xhr.addEventListener("error", fail);
      d.xhr.addEventListener("timeout", fail);
    }
  });
  document.addEventListener("htmx:historyCacheMissLoad", (e) => {
    const d = e.detail;
    const doc = parse(d.response);
    const version = metaOf(doc, "asset-version");
    if (shellOf(doc) !== shellOf(document) || (version !== null && version !== metaOf(document, "asset-version"))) {
      d.response = ""; // htmx swaps it right after this event: nothing of the other shell shows
      leaving = true;
      barReset();
      location.reload();
      return;
    }
    mergeHead(doc);
    const finalUrl = d.xhr && d.xhr.responseURL;
    restoredFrom = finalUrl && finalUrl !== absolute(d.path) ? finalUrl : "";
  });
  document.addEventListener("htmx:historyRestore", (e) => {
    const d = e.detail;
    if (!d || !d.cacheMiss || leaving) return;
    // the old address now redirects elsewhere: show where the page really is
    if (restoredFrom) history.replaceState(history.state, "", restoredFrom);
    restoredFrom = "";
    afterPageSwap(null);
    focusMain();
    barStop("history:" + d.path);
  });
  document.addEventListener("htmx:historyCacheMissLoadError", () => {
    if (leaving) return;
    leaving = true;
    barReset();
    location.reload();
  });

  // Back to a page kept in the browser's back-forward cache: what it shows may be old, or belong
  // to someone who has logged out since (a shared counter PC), so a portal page loads again.
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    barReset();
    if (shellOf(document).indexOf("portal") === 0) {
      leaving = true;
      location.reload();
    }
  });
})();
