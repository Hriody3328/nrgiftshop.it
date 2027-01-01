/* Charts of the portal Home: the line chart, the figure buttons of a card and one tooltip for every
 * mark with data-tip. Draws from data-chart; sets itself up on htmx:load (D0011). CSP-safe: SVG
 * attributes and element.style only, text always through textContent. */
(function () {
  "use strict";
  if (window.__nrDash) return;
  window.__nrDash = true;

  const NS = "http://www.w3.org/2000/svg";
  const chosen = {}; // the figure picked per card, kept when the period changes
  const charts = new WeakMap();

  function svg(name, attrs, parent) {
    const el = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach((k) => el.setAttribute(k, attrs[k]));
    if (parent) parent.appendChild(el);
    return el;
  }

  /* ---------- tooltip: one for the page, on top of everything ---------- */
  let tip = null;
  let tipFor = null;
  function showTip(rows, title, x, y) {
    if (!tip || !tip.isConnected) {
      tip = document.createElement("div");
      tip.className = "dx-tip";
      tip.setAttribute("aria-hidden", "true");
      document.body.appendChild(tip);
    }
    tip.textContent = "";
    rows.forEach((r) => {
      const line = document.createElement("p");
      if (r.key) { const k = document.createElement("i"); k.className = "is-" + r.key; line.appendChild(k); }
      const b = document.createElement("b");
      b.textContent = r.value;
      line.appendChild(b);
      if (r.name) { const s = document.createElement("span"); s.textContent = r.name; line.appendChild(s); }
      tip.appendChild(line);
    });
    if (title) { const t = document.createElement("small"); t.textContent = title; tip.appendChild(t); }
    tip.classList.add("is-on");
    const w = tip.offsetWidth, h = tip.offsetHeight, gap = 12;
    const room = document.documentElement.clientWidth;
    const left = Math.max(8, Math.min(room - w - 8, x - w / 2));
    const top = y - h - gap < 8 ? y + gap : y - h - gap;
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  }
  function hideTip() {
    tipFor = null;
    if (tip) tip.classList.remove("is-on");
  }
  function tipOf(el) {
    const box = el.getBoundingClientRect();
    tipFor = el;
    showTip([{ value: el.dataset.tip }], el.dataset.tipName, box.left + box.width / 2, box.top);
  }
  function pointAt(e) {
    const el = e.target.closest && e.target.closest(".dx [data-tip]");
    if (el) { if (el !== tipFor) tipOf(el); }
    else if (tipFor) hideTip();
  }
  document.addEventListener("pointerover", pointAt);
  document.addEventListener("pointermove", pointAt); // again after a scroll has closed it
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest && e.target.closest(".dx [data-tip]");
    if (el && e.target.matches(":focus-visible")) tipOf(el);
  });
  document.addEventListener("focusout", () => { if (tipFor) hideTip(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideTip(); });
  window.addEventListener("scroll", () => { if (tip) hideTip(); }, { passive: true, capture: true });
  document.addEventListener("htmx:beforeSwap", hideTip);

  /* ---------- scale ---------- */
  function niceStep(span, count, whole) {
    const raw = span / count || 1;
    const pow = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw - 1e-9);
    return whole ? Math.max(1, Math.ceil(step)) : step;
  }
  function axisText(v, money, step) {
    const abs = Math.abs(v);
    let text;
    if (abs >= 10000) text = (abs / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "K";
    else text = abs.toLocaleString("en-US", { maximumFractionDigits: step < 1 ? 2 : step % 1 ? 1 : 0 });
    return (v < 0 ? "-" : "") + (money ? "€" : "") + text;
  }

  /* ---------- the line chart ---------- */
  function draw(box) {
    const state = charts.get(box);
    const data = state.data;
    const line = data.series.find((s) => s.key === state.key) || data.series[0];
    const width = Math.floor(box.clientWidth);
    if (width < 40) return;
    const height = Math.floor(box.clientHeight) || 240;
    const n = line.now.length;
    const all = line.now.concat(line.before);
    let high = Math.max(0, ...all), low = Math.min(0, ...all);
    if (high === 0 && low === 0) high = 1;
    const step = niceStep(high - low, 4, !line.money);
    high = Math.ceil(high / step - 1e-9) * step;
    low = Math.floor(low / step + 1e-9) * step;

    box.textContent = "";
    const root = svg("svg", { width: width, height: height, viewBox: "0 0 " + width + " " + height, "aria-hidden": "true", focusable: "false" }, box);
    const ticks = [];
    for (let v = low; v <= high + step / 2; v += step) ticks.push(v);
    const labels = ticks.map((v) => svg("text", { class: "dx-ax", "text-anchor": "end" }, root));
    labels.forEach((t, i) => { t.textContent = axisText(ticks[i], line.money, step); });
    const left = Math.ceil(Math.max(...labels.map((t) => t.getComputedTextLength()))) + 10;
    const right = 10, top = 12, bottom = 26;
    const w = width - left - right, h = height - top - bottom;
    const X = (i) => (n > 1 ? left + (i * w) / (n - 1) : left + w / 2);
    const Y = (v) => top + h - ((v - low) / (high - low)) * h;
    labels.forEach((t, i) => {
      t.setAttribute("x", left - 8);
      t.setAttribute("y", Y(ticks[i]) + 4);
      svg("line", { class: Math.abs(ticks[i]) < 1e-9 ? "dx-base" : "dx-gl", x1: left, x2: width - right, y1: Y(ticks[i]), y2: Y(ticks[i]) }, root);
    });

    // dates: as many as fit, always ending on the last one
    const probe = svg("text", { class: "dx-ax" }, root);
    let widest = 0;
    data.short.forEach((s) => { probe.textContent = s; widest = Math.max(widest, probe.getComputedTextLength()); });
    probe.remove();
    const every = Math.max(1, Math.ceil((widest + 16) / (n > 1 ? w / (n - 1) : w)));
    for (let i = n - 1; i >= 0; i -= every) {
      const half = widest / 2;
      const t = svg("text", { class: "dx-ax", "text-anchor": "middle", x: Math.max(half, Math.min(width - half, X(i))), y: height - 8 }, root);
      t.textContent = data.short[i];
    }

    const points = (v) => v.map((y, i) => X(i).toFixed(1) + "," + Y(y).toFixed(1)).join(" ");
    if (line.before.length > 1) svg("polyline", { class: "dx-before", points: points(line.before) }, root);
    else if (line.before.length) svg("circle", { class: "dx-dot-b", cx: X(0), cy: Y(line.before[0]), r: 4 }, root);
    if (n > 1) {
      svg("polygon", { class: "dx-area", points: X(0) + "," + Y(0) + " " + points(line.now) + " " + X(n - 1) + "," + Y(0) }, root);
      svg("polyline", { class: "dx-now", points: points(line.now) }, root);
    }
    const dot = (i, cls) => svg("circle", { class: cls, cx: X(i), cy: Y(line.now[i]), r: 4.5 }, root);
    if (n <= 12) line.now.forEach((_v, i) => dot(i, "dx-dot"));
    else dot(n - 1, "dx-dot");

    const cross = svg("g", { class: "dx-cross" }, root);
    const hair = svg("line", { y1: top, y2: top + h }, cross);
    const old = line.before.length ? svg("circle", { class: "dx-dot-b", r: 4 }, cross) : null;
    const now = svg("circle", { class: "dx-dot", r: 5.5 }, cross);
    state.show = function (i) {
      i = Math.max(0, Math.min(n - 1, i));
      state.at = i;
      const x = X(i);
      hair.setAttribute("x1", x);
      hair.setAttribute("x2", x);
      now.setAttribute("cx", x);
      now.setAttribute("cy", Y(line.now[i]));
      const rows = [{ key: "now", value: line.nowText[i], name: data.names[i] }];
      const has = i < line.before.length;
      if (old) {
        old.setAttribute("cx", x);
        old.setAttribute("cy", has ? Y(line.before[i]) : -20);
      }
      if (has) rows.push({ key: "before", value: line.beforeText[i], name: data.beforeNames[i] });
      cross.classList.add("is-on");
      const r = box.getBoundingClientRect();
      const y = has ? Math.min(Y(line.now[i]), Y(line.before[i])) : Y(line.now[i]);
      showTip(rows, line.label, r.left + x, r.top + y);
    };
    state.hide = function () { state.at = -1; cross.classList.remove("is-on"); hideTip(); };
    state.nearest = (px) => (n > 1 ? Math.round(((px - left) / w) * (n - 1)) : 0);
    state.count = n;
  }

  const sizes = new ResizeObserver((entries) => {
    entries.forEach((e) => {
      const state = charts.get(e.target);
      const size = e.target.clientWidth + "x" + e.target.clientHeight;
      if (!state || state.size === size) return;
      state.size = size;
      draw(e.target);
    });
  });

  function setUpChart(box) {
    if (charts.has(box)) return;
    let data;
    try { data = JSON.parse(box.dataset.chart); } catch (e) { return; }
    const state = { data: data, key: chosen.trend || data.series[0].key, at: -1, size: "" };
    charts.set(box, state);
    sizes.observe(box);
    const move = (e) => state.show && state.show(state.nearest(e.clientX - box.getBoundingClientRect().left));
    box.addEventListener("pointermove", move);
    box.addEventListener("pointerdown", move);
    box.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && state.hide) state.hide(); });
    box.addEventListener("blur", () => state.hide && state.hide());
    box.addEventListener("keydown", (e) => {
      if (!state.show) return;
      const last = state.count - 1;
      const at = state.at < 0 ? last + (e.key === "ArrowLeft" ? 1 : 0) : state.at;
      const to = { ArrowLeft: at - 1, ArrowRight: state.at < 0 ? last : at + 1, Home: 0, End: last }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      state.show(to);
    });
  }

  /* ---------- the figure buttons of a card ---------- */
  function choose(card, key) {
    const buttons = Array.from(card.querySelectorAll("[data-dx-show]"));
    if (!buttons.some((b) => b.dataset.dxShow === key)) return;
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.dxShow === key)));
    card.querySelectorAll("[data-dx-panel]").forEach((p) => { p.hidden = p.dataset.dxPanel !== key; });
    const box = card.querySelector(".dx-plot");
    const state = box && charts.get(box);
    if (state) { state.key = key; state.at = -1; draw(box); }
  }
  document.addEventListener("click", (e) => {
    const button = e.target.closest && e.target.closest("[data-dx-show]");
    const card = button && button.closest("[data-dx-card]");
    if (!card) return;
    chosen[card.dataset.dxCard] = button.dataset.dxShow;
    hideTip();
    choose(card, button.dataset.dxShow);
  });

  function setUp(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll(".dx-plot[data-chart]").forEach(setUpChart);
    root.querySelectorAll("[data-dx-card]").forEach((card) => {
      if (chosen[card.dataset.dxCard]) choose(card, chosen[card.dataset.dxCard]);
    });
  }
  document.addEventListener("htmx:load", (e) => setUp(e.detail && e.detail.elt && e.detail.elt.parentNode ? e.detail.elt.parentNode : document));
})();
