/*
 * Portal date picker: a calendar for every <input type="date"> inside the portal. No inline JS; set up on
 * htmx:load (D0011), so it works after a boosted click and on a direct load.
 *
 * The native date input stays in the form (visually hidden) and is the submitted value (YYYY-MM-DD). A
 * read-only text box shows the date ("21 Dec 2026"); tapping it opens the calendar: a bottom sheet on phones,
 * a popover under the field from 768 px. Picking a day sets input.value and fires bubbling `input` + `change`.
 * `data-datepicker="off"` keeps the native control. The input's min / max are respected.
 *
 * Keys in the calendar: arrows move a day / a week, PageUp / PageDown a month (with Shift: a year),
 * Home / End the start / end of the week, Enter / Space pick, Escape closes, Tab stays inside the calendar.
 */
(function () {
  "use strict";
  if (window.__nrDatePicker) return;
  window.__nrDatePicker = true;

  const WIDE = window.matchMedia("(min-width: 768px)");
  const fmtField = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
  const fmtTitle = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric" });
  const fmtMonth = new Intl.DateTimeFormat("en-GB", { month: "short" });
  const fmtMonthLong = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric" });
  const fmtDay = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
  const SVG = "http://www.w3.org/2000/svg";
  const ICONS = {
    cal: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    prev: '<path d="m15 6-6 6 6 6"/>',
    next: '<path d="m9 6 6 6-6 6"/>',
    down: '<path d="m7 10 5 5 5-5"/>',
  };
  let seq = 0;
  let cur = null; // the open calendar: { native, shown, panel, scrim, sel, min, max, cursor, view }

  const pad = (n) => String(n).padStart(2, "0");
  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const day0 = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const today = () => day0(new Date());
  const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  const same = (a, b) => !!a && !!b && a.getTime() === b.getTime();

  function parse(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || "");
    if (!m) return null;
    const d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.getMonth() === +m[2] - 1 ? d : null;
  }

  function addMonths(d, n) {
    const t = new Date(d.getFullYear(), d.getMonth() + n, 1);
    t.setDate(Math.min(d.getDate(), new Date(t.getFullYear(), t.getMonth() + 1, 0).getDate()));
    return t;
  }

  function icon(name, cls) {
    const s = document.createElementNS(SVG, "svg");
    s.setAttribute("class", "pi " + cls);
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("aria-hidden", "true");
    s.innerHTML = ICONS[name];
    return s;
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function button(cls, text, label) {
    const b = el("button", cls, text);
    b.type = "button";
    if (label) b.setAttribute("aria-label", label);
    return b;
  }

  /* ---- the field ---- */

  function wants(input) {
    return !input.dataset.dpReady && input.dataset.datepicker !== "off" && !input.closest(".p-date");
  }

  function build(native) {
    native.dataset.dpReady = "1";
    const id = native.id || "dp-" + ++seq;
    const wrap = el("div", "p-date");
    native.parentNode.insertBefore(wrap, native);

    const shown = el("input", "p-date-input");
    shown.type = "text";
    shown.readOnly = true;
    shown.id = id + "-shown";
    shown.placeholder = "Pick a date";
    shown.autocomplete = "off";
    // a combobox may carry aria-expanded and open a dialog; a plain text input may not (axe aria-allowed-attr)
    shown.setAttribute("role", "combobox");
    shown.setAttribute("aria-haspopup", "dialog");
    shown.setAttribute("aria-expanded", "false");
    ["aria-describedby", "aria-invalid"].forEach((a) => {
      if (native.hasAttribute(a)) shown.setAttribute(a, native.getAttribute(a));
    });
    shown.disabled = native.disabled;
    if (native.id) {
      document.querySelectorAll('label[for="' + CSS.escape(native.id) + '"]').forEach((l) => { l.htmlFor = shown.id; });
    }
    // a hidden required control blocks submit with no visible message; the server validates the date
    native.dataset.dpRequired = native.required ? "1" : "";
    native.required = false;
    native.tabIndex = -1;
    native.setAttribute("aria-hidden", "true");
    native._dpShown = shown;
    wrap.append(shown, icon("cal", "p-date-ico"), native);

    const sync = () => {
      const d = parse(native.value);
      shown.value = d ? fmtField.format(d) : "";
    };
    sync();
    native.addEventListener("input", sync);
    native.addEventListener("change", sync);
    shown.addEventListener("click", () => (cur && cur.native === native ? close(false) : openFor(native)));
    shown.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " " || e.key === "ArrowDown") {
        e.preventDefault(); // Enter must not submit the form
        openFor(native);
      }
    });
  }

  /* ---- the calendar ---- */

  function inRange(d) {
    return !((cur.min && d < cur.min) || (cur.max && d > cur.max));
  }

  function clamp(d) {
    if (cur.min && d < cur.min) return cur.min;
    if (cur.max && d > cur.max) return cur.max;
    return d;
  }

  function openFor(native) {
    if (native.disabled) return;
    if (cur) close(false);
    const sel = parse(native.value);
    cur = {
      native, shown: native._dpShown, sel, view: "days",
      min: parse(native.min), max: parse(native.max), cursor: null,
      panel: el("div", "p-date-pop"), scrim: el("div", "p-date-scrim"),
    };
    cur.cursor = clamp(sel || today());
    const { panel, scrim, shown } = cur;
    panel.id = "p-date-pop";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "Choose a date");
    const wide = WIDE.matches;
    panel.classList.add(wide ? "is-pop" : "is-sheet");
    if (!wide) {
      panel.setAttribute("aria-modal", "true");
      scrim.setAttribute("aria-hidden", "true");
      scrim.addEventListener("click", () => close(true));
      document.body.append(scrim);
      lockScroll(true);
    }
    draw();
    document.body.append(panel);
    place();
    shown.setAttribute("aria-expanded", "true");
    shown.setAttribute("aria-controls", panel.id);
    panel.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onOutside, true);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    focusCursor();
  }

  function close(refocus) {
    if (!cur) return;
    const { panel, scrim, shown } = cur;
    panel.remove();
    scrim.remove();
    lockScroll(false);
    shown.setAttribute("aria-expanded", "false");
    shown.removeAttribute("aria-controls");
    document.removeEventListener("pointerdown", onOutside, true);
    window.removeEventListener("resize", place);
    window.removeEventListener("scroll", place, true);
    cur = null;
    if (refocus) shown.focus({ preventScroll: true });
  }

  function pick(d) {
    const { native } = cur;
    native.value = iso(d);
    native.dispatchEvent(new Event("input", { bubbles: true }));
    native.dispatchEvent(new Event("change", { bubbles: true }));
    close(true);
  }

  function clear() {
    const { native } = cur;
    native.value = "";
    native.dispatchEvent(new Event("input", { bubbles: true }));
    native.dispatchEvent(new Event("change", { bubbles: true }));
    close(true);
  }

  function onOutside(e) {
    if (cur && !cur.panel.contains(e.target) && !cur.shown.closest(".p-date").contains(e.target)) close(false);
  }

  function lockScroll(on) {
    const body = document.body;
    if (on && !body.classList.contains("p-date-lock")) {
      const sbw = window.innerWidth - document.documentElement.clientWidth;
      document.documentElement.style.setProperty("--dp-sbw", `${Math.max(0, sbw)}px`);
    }
    body.classList.toggle("p-date-lock", on);
  }

  // the popover sits under the field (above it when there is no room below), inside the window
  function place() {
    if (!cur || !cur.panel.classList.contains("is-pop")) return;
    const r = cur.shown.getBoundingClientRect();
    const pw = cur.panel.offsetWidth;
    const ph = cur.panel.offsetHeight;
    const vw = document.documentElement.clientWidth;
    const vh = window.innerHeight;
    const x = Math.max(8, Math.min(r.left, vw - pw - 8));
    let y = r.bottom + 6;
    if (y + ph > vh - 8 && r.top - ph - 6 >= 8) y = r.top - ph - 6;
    cur.panel.classList.toggle("is-above", y < r.top);
    cur.panel.style.setProperty("--dp-x", `${x}px`);
    cur.panel.style.setProperty("--dp-y", `${Math.max(8, y)}px`);
  }

  function draw() {
    const { panel, view, cursor } = cur;
    panel.textContent = "";
    if (panel.classList.contains("is-sheet")) panel.append(el("div", "p-date-grab"));

    const head = el("div", "p-date-head");
    const prev = button("p-date-nav", "", view === "days" ? "Previous month" : "Previous year");
    const next = button("p-date-nav", "", view === "days" ? "Next month" : "Next year");
    prev.append(icon("prev", "p-date-navi"));
    next.append(icon("next", "p-date-navi"));
    prev.dataset.step = "-1";
    next.dataset.step = "1";
    const title = button("p-date-title", view === "days" ? fmtTitle.format(cursor) : String(cursor.getFullYear()));
    title.setAttribute("aria-label", view === "days" ? `${fmtMonthLong.format(cursor)}, choose a month` : `${cursor.getFullYear()}, back to the days`);
    title.setAttribute("aria-live", "polite");
    title.append(icon("down", "p-date-titlei" + (view === "months" ? " is-up" : "")));
    head.append(title, prev, next);
    panel.append(head);

    head.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b === title) {
        cur.view = cur.view === "days" ? "months" : "days";
        draw();
        (cur.view === "days" ? focusCursor : () => panel.querySelector(".p-date-month.is-cursor")?.focus())();
        return;
      }
      const step = +b.dataset.step;
      cur.cursor = cur.view === "days" ? addMonths(cur.cursor, step) : addMonths(cur.cursor, 12 * step);
      draw();
      panel.querySelector(`.p-date-nav[data-step="${step}"]`)?.focus();
    });

    if (view === "days") drawDays(); else drawMonths();

    const foot = el("div", "p-date-foot");
    const t = today();
    const chips = [["Today", t], ["Yesterday", addDays(t, -1)]];
    chips.forEach(([label, d]) => {
      const c = button("p-date-chip", label);
      if (same(d, cur.sel)) c.classList.add("is-on");
      c.disabled = !inRange(d);
      c.addEventListener("click", () => pick(d));
      foot.append(c);
    });
    if (!cur.native.dataset.dpRequired && cur.sel) {
      const c = button("p-date-chip is-clear", "Clear");
      c.addEventListener("click", clear);
      foot.append(c);
    }
    panel.append(foot);
    place();
  }

  function drawDays() {
    const { panel, cursor, sel } = cur;
    const t = today();
    const week = el("div", "p-date-week");
    week.setAttribute("aria-hidden", "true");
    WEEKDAYS.forEach((w, i) => week.append(el("span", i > 4 ? "is-we" : "", w)));
    const grid = el("div", "p-date-grid");
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", fmtMonthLong.format(cursor));
    const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
    const start = addDays(first, -((first.getDay() + 6) % 7)); // weeks start on Monday
    for (let i = 0; i < 42; i++) {
      const d = addDays(start, i);
      const b = button("p-date-day", String(d.getDate()), fmtDay.format(d));
      b.dataset.date = iso(d);
      b.tabIndex = -1;
      if (d.getMonth() !== cursor.getMonth()) b.classList.add("is-out");
      if ((d.getDay() + 6) % 7 > 4) b.classList.add("is-we");
      if (same(d, t)) { b.classList.add("is-today"); b.setAttribute("aria-current", "date"); }
      if (same(d, sel)) { b.classList.add("is-sel"); b.setAttribute("aria-pressed", "true"); }
      if (same(d, cursor)) { b.classList.add("is-cursor"); b.tabIndex = 0; }
      if (!inRange(d)) b.disabled = true;
      grid.append(b);
    }
    grid.addEventListener("click", (e) => {
      const b = e.target.closest(".p-date-day");
      if (b && !b.disabled) pick(parse(b.dataset.date));
    });
    panel.append(week, grid);
  }

  function drawMonths() {
    const { panel, cursor, sel } = cur;
    const grid = el("div", "p-date-months");
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", String(cursor.getFullYear()));
    const t = today();
    for (let m = 0; m < 12; m++) {
      const d = new Date(cursor.getFullYear(), m, 1);
      const b = button("p-date-month", fmtMonth.format(d), fmtMonthLong.format(d));
      b.dataset.month = String(m);
      b.tabIndex = m === cursor.getMonth() ? 0 : -1;
      if (m === cursor.getMonth()) b.classList.add("is-cursor");
      if (sel && sel.getFullYear() === d.getFullYear() && sel.getMonth() === m) b.classList.add("is-sel");
      if (t.getFullYear() === d.getFullYear() && t.getMonth() === m) b.classList.add("is-today");
      const last = new Date(d.getFullYear(), m + 1, 0);
      if ((cur.min && last < cur.min) || (cur.max && d > cur.max)) b.disabled = true;
      grid.append(b);
    }
    grid.addEventListener("click", (e) => {
      const b = e.target.closest(".p-date-month");
      if (!b || b.disabled) return;
      cur.cursor = clamp(addMonths(cur.cursor, +b.dataset.month - cur.cursor.getMonth()));
      cur.view = "days";
      draw();
      focusCursor();
    });
    panel.append(grid);
  }

  function focusCursor() {
    cur?.panel.querySelector(".p-date-day.is-cursor")?.focus({ preventScroll: true });
  }

  function moveTo(d) {
    d = clamp(d);
    const redraw = d.getMonth() !== cur.cursor.getMonth() || d.getFullYear() !== cur.cursor.getFullYear();
    cur.cursor = d;
    if (redraw) draw();
    else {
      cur.panel.querySelectorAll(".p-date-day").forEach((b) => {
        const on = b.dataset.date === iso(d);
        b.classList.toggle("is-cursor", on);
        b.tabIndex = on ? 0 : -1;
      });
    }
    focusCursor();
  }

  function onKey(e) {
    if (!cur) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); return; }
    if (e.key === "Tab") { // keep focus inside the calendar
      const f = Array.from(cur.panel.querySelectorAll("button:not(:disabled)")).filter((b) => b.tabIndex >= 0);
      if (!f.length) return;
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
      return;
    }
    if (cur.view !== "days" || !e.target.classList.contains("p-date-day")) {
      if (cur.view === "months" && e.target.classList.contains("p-date-month")) monthKey(e);
      return;
    }
    const c = cur.cursor;
    const dow = (c.getDay() + 6) % 7;
    const moves = {
      ArrowLeft: () => addDays(c, -1), ArrowRight: () => addDays(c, 1),
      ArrowUp: () => addDays(c, -7), ArrowDown: () => addDays(c, 7),
      Home: () => addDays(c, -dow), End: () => addDays(c, 6 - dow),
      PageUp: () => addMonths(c, e.shiftKey ? -12 : -1), PageDown: () => addMonths(c, e.shiftKey ? 12 : 1),
    };
    if (moves[e.key]) { e.preventDefault(); moveTo(moves[e.key]()); }
  }

  function monthKey(e) {
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -3, ArrowDown: 3 }[e.key];
    if (!step) return;
    e.preventDefault();
    const m = +e.target.dataset.month + step;
    if (m < 0 || m > 11) return;
    cur.panel.querySelector(`.p-date-month[data-month="${m}"]`)?.focus();
  }

  /* ---- setup ---- */

  function enhance(root) {
    const scope = root && root.querySelectorAll ? root : document;
    const list = Array.from(scope.querySelectorAll('input[type="date"]'));
    if (scope.matches && scope.matches('input[type="date"]')) list.push(scope);
    list.filter(wants).forEach(build);
  }

  document.addEventListener("htmx:load", (e) => enhance(e.target));
  // a page swap or a history snapshot must not keep an open calendar
  document.addEventListener("htmx:beforeSwap", () => close(false));
  document.addEventListener("htmx:beforeHistorySave", () => close(false));
  WIDE.addEventListener("change", () => close(false));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => enhance(document));
  else enhance(document);
})();
