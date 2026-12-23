/*
 * Portal dropdowns ("combo"): a keyboard-first, searchable replacement for <select>. No inline JS.
 *
 * Which selects: every `select[data-combo]`, and every other single <select> inside the portal with more than
 * COMBO_MIN options. `data-combo="off"` keeps the native control. Long lists (> SEARCH_MIN options) get a
 * search box; short ones open a plain list.
 *
 * The native <select> stays in the form (visually hidden) and is the value that is submitted. Picking an
 * option sets select.value and fires a bubbling `change` on the select, so existing listeners keep working.
 *
 * Keys (ARIA combobox pattern):
 *   ArrowDown / ArrowUp   open the list, then move to the next / previous option
 *   Home / End            first / last option (while open)
 *   Enter                 pick the highlighted option (does not submit the form while the list is open)
 *   Escape                close and restore the current value
 *   Tab                   picks the highlighted option (if the list is open) and moves to the next field
 *   typing                filters the list (accents and case are ignored)
 *
 * Long lists: only CHUNK options are drawn at first; scrolling near the end of the list (or moving there with
 * the keys) draws the next CHUNK.
 *
 * Server lists (`select[data-combo-src="<url>"]`, e.g. the supplier of a purchase or a return): the select holds
 * only its empty option and the chosen one, and the list loads from the URL a page at a time (20 options, JSON
 * {results: [{id, name}], page, pages, per_page, total}) as it is searched (`?q=`, on the server) and scrolled
 * (`&page=`). At most WINDOW pages are drawn: scrolling down draws the next page and drops the first one,
 * scrolling back up draws the earlier pages again (from memory, no second request). `data-combo-keep` is sent
 * as `&keep=` (an edit's own supplier stays in the list). Picking an option adds it to the select.
 */
(function () {
  "use strict";

  const COMBO_MIN = 8;
  const SEARCH_MIN = 7;
  const CHUNK = 50; // options drawn per "page" of the dropdown list
  let seq = 0;

  const fold = (s) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  const label = (opt) => (opt ? opt.textContent.trim() : "");

  function wants(select) {
    if (select.dataset.comboReady || select.multiple || select.size > 1 || select.closest(".p-combo")) return false;
    if (select.dataset.combo === "off") return false;
    return select.hasAttribute("data-combo") || select.options.length > COMBO_MIN;
  }

  // the visible part of a combo (input, chevron, list) around a select; the select stays inside, hidden
  function frame(select, id, searchable) {
    const wrap = document.createElement("div");
    wrap.className = "p-combo";
    select.parentNode.insertBefore(wrap, select);

    const input = document.createElement("input");
    input.type = "text";
    input.className = "p-combo-input";
    input.id = id + "-input";
    // the native select keeps its id (scripts and tests find it); its <label for> now points at the input
    if (select.id) document.querySelectorAll('label[for="' + CSS.escape(select.id) + '"]').forEach((l) => { l.htmlFor = input.id; });
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", id + "-list");
    input.setAttribute("aria-autocomplete", searchable ? "list" : "none");
    input.setAttribute("autocomplete", "off");
    input.setAttribute("spellcheck", "false");
    ["aria-label", "aria-describedby", "aria-invalid", "required"].forEach((a) => {
      if (select.hasAttribute(a)) input.setAttribute(a, select.getAttribute(a));
    });
    if (!searchable) {
      input.readOnly = true;
      wrap.classList.add("is-plain");
    }
    input.disabled = select.disabled;

    const list = document.createElement("ul");
    list.className = "p-combo-list";
    list.id = id + "-list";
    list.setAttribute("role", "listbox");
    list.hidden = true;
    if (select.hasAttribute("aria-label")) list.setAttribute("aria-label", select.getAttribute("aria-label"));

    const empty = document.createElement("li");
    empty.className = "p-combo-empty";
    empty.textContent = document.body.dataset.labelNoMatch || "No match";
    empty.hidden = true;
    list.appendChild(empty);

    const chev = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    chev.setAttribute("class", "pi p-combo-chev");
    chev.setAttribute("viewBox", "0 0 24 24");
    chev.setAttribute("aria-hidden", "true");
    chev.innerHTML = '<path d="m6 9 6 6 6-6"/>';

    select.classList.add("p-combo-native");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");
    select.removeAttribute("required"); // the visible input carries it; a hidden required select blocks submit
    wrap.append(input, chev, list, select);
    return { wrap, input, list, empty, chev };
  }

  // open upwards when there is no room below
  function place(wrap) {
    const r = wrap.getBoundingClientRect();
    wrap.classList.toggle("up", window.innerHeight - r.bottom < 260 && r.top > window.innerHeight - r.bottom);
  }

  function build(select) {
    if (select.dataset.comboSrc) { buildRemote(select); return; }
    select.dataset.comboReady = "1";
    const id = "combo-" + ++seq;
    const searchable = select.options.length > SEARCH_MIN;
    const { wrap, input, list, empty, chev } = frame(select, id, searchable);

    // Options are data; only the matching ones are drawn, CHUNK at a time, and more are drawn when the list
    // is scrolled near its end ("scroll pagination"), so a select with thousands of options opens instantly.
    const opts = Array.from(select.options).map((opt, i) => ({
      i, text: label(opt), key: fold(label(opt)), disabled: opt.disabled, li: null,
    }));

    let matches = opts; // options that match the search text, in order
    let drawn = 0;      // how many of `matches` are in the list
    let active = -1;    // position in `matches` of the highlighted option

    function liFor(o) {
      if (!o.li) {
        o.li = document.createElement("li");
        o.li.id = id + "-o" + o.i;
        o.li.setAttribute("role", "option");
        o.li.className = "p-combo-opt";
        o.li.textContent = o.text;
        o.li.dataset.index = String(o.i);
        if (o.disabled) o.li.setAttribute("aria-disabled", "true");
      }
      return o.li;
    }

    function drawMore(upTo) {
      const end = Math.min(matches.length, Math.max(drawn + CHUNK, upTo === undefined ? 0 : upTo + 1));
      if (end <= drawn) return;
      const frag = document.createDocumentFragment();
      for (let k = drawn; k < end; k++) {
        const li = liFor(matches[k]);
        li.setAttribute("aria-selected", String(matches[k].i === select.selectedIndex));
        li.setAttribute("aria-posinset", String(k + 1));
        li.setAttribute("aria-setsize", String(matches.length));
        frag.appendChild(li);
      }
      list.insertBefore(frag, empty);
      drawn = end;
    }

    function redraw(q) {
      highlight(-1); // clear the old highlight before the list changes
      list.querySelectorAll(".p-combo-opt").forEach((li) => li.remove());
      matches = q ? opts.filter((o) => o.key.includes(q)) : opts;
      drawn = 0;
      list.scrollTop = 0;
      drawMore();
      empty.hidden = matches.length > 0;
    }

    const usable = (k) => k >= 0 && k < matches.length && !matches[k].disabled;

    function showValue() {
      input.value = label(select.options[select.selectedIndex]);
      wrap.classList.toggle("has-value", select.value !== "");
    }

    function highlight(k, scroll) {
      if (active >= 0 && matches[active] && matches[active].li) matches[active].li.classList.remove("on");
      if (!usable(k)) {
        active = -1;
        input.removeAttribute("aria-activedescendant");
        return;
      }
      if (k >= drawn) drawMore(k);
      active = k;
      const li = matches[k].li;
      li.classList.add("on");
      input.setAttribute("aria-activedescendant", li.id);
      if (scroll) li.scrollIntoView({ block: "nearest" });
    }

    // first usable position from `from` going `step` (+1 / -1)
    function seek(from, step) {
      for (let k = from; k >= 0 && k < matches.length; k += step) if (usable(k)) return k;
      return -1;
    }

    function filter(text) {
      redraw(fold(text));
      highlight(seek(0, 1), true);
    }

    function open() {
      if (!list.hidden || input.disabled) return;
      redraw("");
      list.hidden = false;
      wrap.classList.add("open");
      input.setAttribute("aria-expanded", "true");
      place(wrap);
      highlight(usable(select.selectedIndex) ? select.selectedIndex : seek(0, 1), true);
      if (searchable) input.select();
    }

    function close(restore) {
      if (list.hidden) return;
      list.hidden = true;
      wrap.classList.remove("open", "up");
      input.setAttribute("aria-expanded", "false");
      highlight(-1);
      if (restore) showValue();
    }

    function pick(o) {
      if (!o || o.disabled) return;
      const changed = select.selectedIndex !== o.i;
      select.selectedIndex = o.i;
      close(false);
      showValue();
      if (changed) select.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function move(step) {
      if (!matches.length) return;
      if (active < 0) { highlight(step > 0 ? seek(0, 1) : seek(matches.length - 1, -1), true); return; }
      const target = Math.min(matches.length - 1, Math.max(0, active + step));
      const k = seek(target, step > 0 ? 1 : -1);
      highlight(k >= 0 ? k : seek(target, step > 0 ? -1 : 1), true);
    }

    list.addEventListener("scroll", () => {
      if (drawn < matches.length && list.scrollTop + list.clientHeight >= list.scrollHeight - 48) drawMore();
    });

    input.addEventListener("keydown", (e) => {
      const isOpen = !list.hidden;
      switch (e.key) {
        case "ArrowDown":
        case "ArrowUp":
          e.preventDefault();
          if (!isOpen) open();
          else move(e.key === "ArrowDown" ? 1 : -1);
          break;
        case "Home":
        case "End":
          if (!isOpen) return;
          e.preventDefault();
          highlight(e.key === "Home" ? seek(0, 1) : seek(matches.length - 1, -1), true);
          break;
        case "PageDown":
        case "PageUp":
          if (!isOpen) return;
          e.preventDefault();
          move(e.key === "PageDown" ? 8 : -8);
          break;
        case "Enter":
          if (!isOpen) return; // closed: Enter submits the form as usual
          e.preventDefault();
          pick(matches[active]);
          break;
        case " ":
          if (searchable) return; // a space is part of the search text
          e.preventDefault();
          if (isOpen) pick(matches[active]);
          else open();
          break;
        case "Escape":
          if (!isOpen) return;
          e.preventDefault();
          e.stopPropagation();
          close(true);
          break;
        case "Tab":
          // keep the default: focus goes to the next field
          if (isOpen && matches[active] && (!searchable || input.value !== label(select.options[select.selectedIndex]))) pick(matches[active]);
          else close(true);
          break;
        default:
          if (!searchable && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
            // type-ahead on a short list: jump to the first option starting with the key
            const k = fold(e.key);
            if (!isOpen) open();
            const hit = matches.findIndex((o) => !o.disabled && o.key.startsWith(k));
            if (hit >= 0) highlight(hit, true);
          }
      }
    });

    input.addEventListener("input", () => {
      if (list.hidden) open();
      filter(input.value);
    });
    input.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      if (list.hidden) {
        // no default: the click would drop the caret into the text; the whole value is selected instead,
        // so typing replaces it and starts a search
        e.preventDefault();
        if (document.activeElement !== input) input.focus();
        open();
      } else if (!searchable) {
        e.preventDefault();
        close(true);
      }
    });
    input.addEventListener("focus", () => { if (searchable) input.select(); });
    input.addEventListener("blur", () => close(true));
    chev.addEventListener("mousedown", (e) => {
      e.preventDefault();
      if (list.hidden) { input.focus(); open(); } else close(true);
    });

    // mousedown (not click) so the input does not blur first; preventDefault keeps focus in the input
    list.addEventListener("mousedown", (e) => {
      e.preventDefault();
      const li = e.target.closest(".p-combo-opt");
      if (li) pick(opts[+li.dataset.index]);
    });
    list.addEventListener("mousemove", (e) => {
      const li = e.target.closest(".p-combo-opt");
      if (li && !(matches[active] && matches[active].li === li)) highlight(matches.indexOf(opts[+li.dataset.index]), false);
    });

    // a script or form.reset() may change the native value
    select.addEventListener("change", showValue);
    const form = select.form;
    if (form) form.addEventListener("reset", () => setTimeout(showValue, 0));

    showValue();
  }

  /* ---- server lists: `select[data-combo-src]` ---------------------------------------------------------- */
  const WINDOW = 3; // pages of a server list drawn at a time

  function buildRemote(select) {
    select.dataset.comboReady = "1";
    const id = "combo-" + ++seq;
    const { wrap, input, list, empty, chev } = frame(select, id, true);
    wrap.classList.add("is-remote");
    const src = select.dataset.comboSrc;
    const keep = select.dataset.comboKeep || "";
    const labels = document.body.dataset;
    const text = {
      none: labels.labelNoMatch || "No match",
      loading: labels.labelLoading || "Loading…",
      failed: labels.labelLoadFailed || "The list did not load. Tap here to try again.",
    };
    const blank = Array.from(select.options).find((o) => o.value === "") || null;

    // a message row above the options (loading the page before) and the one under them (`empty`)
    const top = document.createElement("li");
    top.className = "p-combo-empty";
    top.hidden = true;
    list.prepend(top);
    function say(row, message) {
      row.textContent = message || "";
      row.hidden = !message;
      row.classList.toggle("is-retry", message === text.failed);
      list.setAttribute("aria-busy", String(message === text.loading));
    }

    // what the server sent per search text: total, pages, rows of each page, the requests on their way
    const found = new Map();
    let set = null;     // the search on show
    let query = "";     // its text
    let gen = 0;        // a new search, open or close bumps it: answers for an older one are dropped
    let first = 0;      // first and last page drawn (0 = none)
    let last = 0;
    let active = -1;    // highlighted position in the whole list
    let timer = 0;
    let typed = false;  // typed into since the list opened (else the box still shows the chosen name)
    let failedAt = 0;   // the page whose request failed (its message row retries it when tapped)

    function lookup(q) {
      let s = found.get(q);
      if (!s) {
        s = { q, total: 0, pages: 0, per: 0, rows: new Map(), wait: new Map() };
        found.set(q, s);
      }
      return s;
    }

    function fetchPage(s, n) {
      if (s.rows.has(n)) return Promise.resolve(true);
      if (s.wait.has(n)) return s.wait.get(n);
      const params = new URLSearchParams({ q: s.q, page: String(n) });
      if (keep) params.set("keep", keep);
      const req = fetch(src + (src.includes("?") ? "&" : "?") + params, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      })
        .then((r) => {
          if (!r.ok) throw new Error(String(r.status));
          return r.json();
        })
        .then((data) => {
          s.total = data.total;
          s.pages = data.pages;
          s.per = data.per_page;
          s.rows.set(n, data.results);
          return true;
        })
        .catch(() => false) // offline, a server error, or a login page (session over): a message row says so
        .finally(() => s.wait.delete(n));
      s.wait.set(n, req);
      return req;
    }

    // positions: the empty option ("No supplier") heads the list while nothing is typed, then the rows
    const head = () => (query === "" && blank ? 1 : 0);
    const size = () => head() + (set ? set.total : 0);
    const pageOf = (k) => (k < head() || !set.per ? 1 : Math.floor((k - head()) / set.per) + 1);
    const lowOf = (n) => (n === 1 ? 0 : head() + (n - 1) * set.per);
    const highOf = (n) => head() + n * set.per - 1;

    function itemAt(k) {
      if (k < 0 || k >= size()) return null;
      if (k < head()) return { id: "", name: label(blank) };
      const rows = set.rows.get(pageOf(k));
      return (rows && rows[(k - head()) % set.per]) || null;
    }

    function liFor(k, item) {
      const li = document.createElement("li");
      li.id = id + "-o" + k;
      li.setAttribute("role", "option");
      li.className = "p-combo-opt";
      li.textContent = item.name;
      li.dataset.k = String(k);
      li.setAttribute("aria-selected", String(String(item.id) === select.value));
      li.setAttribute("aria-posinset", String(k + 1));
      li.setAttribute("aria-setsize", String(size()));
      if (k === active) li.classList.add("on");
      return li;
    }

    function pageNodes(n) {
      const frag = document.createDocumentFragment();
      const rows = set.rows.get(n) || [];
      for (let k = lowOf(n); k < head() + (n - 1) * set.per + rows.length; k++) {
        const item = itemAt(k);
        if (item) frag.appendChild(liFor(k, item));
      }
      return frag;
    }

    function clearRows() {
      list.querySelectorAll(".p-combo-opt").forEach((li) => li.remove());
      first = 0;
      last = 0;
    }

    function drawOnly(n) {
      clearRows();
      list.insertBefore(pageNodes(n), empty);
      first = n;
      last = n;
    }

    // the page under the drawn ones; a full window drops its first page (the scroll position stays)
    function append(n) {
      list.insertBefore(pageNodes(n), empty);
      last = n;
      if (!first) first = n;
      if (last - first + 1 > WINDOW) drop(first);
    }

    // the page above the drawn ones, keeping the options on screen where they are
    function prepend(n) {
      const y = list.scrollTop;
      const before = list.scrollHeight;
      list.insertBefore(pageNodes(n), top.nextSibling);
      list.scrollTop = y + (list.scrollHeight - before);
      first = n;
      if (last - first + 1 > WINDOW) drop(last);
    }

    function drop(n) {
      if (n < 1) return;
      const lo = lowOf(n);
      const hi = highOf(n);
      const y = list.scrollTop;
      const before = list.scrollHeight;
      list.querySelectorAll(".p-combo-opt").forEach((li) => {
        const k = +li.dataset.k;
        if (k >= lo && k <= hi) li.remove();
      });
      if (n === first) {
        list.scrollTop = y - (before - list.scrollHeight);
        first = n + 1;
      } else {
        last = n - 1;
      }
      if (active >= lo && active <= hi) input.removeAttribute("aria-activedescendant");
    }

    // near the end of the drawn options: the next page; near the start: the page before
    let busy = false;
    function fill() {
      if (busy || list.hidden || !set || !last) return;
      // only a list that scrolls asks for more (a list as tall as its rows would load page after page)
      if (list.scrollHeight <= list.clientHeight + 8) return;
      if (list.scrollTop + list.clientHeight >= list.scrollHeight - 48 && last < set.pages) grow(last + 1);
      else if (list.scrollTop <= 48 && first > 1) grow(first - 1);
    }

    function grow(n) {
      const g = gen;
      const s = set;
      const down = n > last;
      const ready = s.rows.has(n);
      if (!ready) {
        busy = true;
        say(down ? empty : top, text.loading);
      }
      fetchPage(s, n).then((ok) => {
        busy = false;
        if (g !== gen || s !== set || list.hidden) return;
        say(down ? empty : top, ok ? "" : text.failed);
        if (!ok) {
          failedAt = n;
          return;
        }
        failedAt = 0;
        if (n === last + 1) append(n);
        else if (n === first - 1) prepend(n);
        requestAnimationFrame(fill);
      });
    }

    function highlight(k, scroll) {
      const old = list.querySelector(".p-combo-opt.on");
      if (old) old.classList.remove("on");
      if (k < 0 || k >= size()) {
        active = -1;
        input.removeAttribute("aria-activedescendant");
        return;
      }
      active = k;
      const li = document.getElementById(id + "-o" + k);
      if (!li) {
        input.removeAttribute("aria-activedescendant");
        return;
      }
      li.classList.add("on");
      input.setAttribute("aria-activedescendant", li.id);
      if (scroll) li.scrollIntoView({ block: "nearest" });
    }

    // highlight position k, drawing (and loading) its page first
    function goTo(k) {
      if (!set || !size()) return;
      k = Math.max(0, Math.min(size() - 1, k));
      const n = pageOf(k);
      if (n >= first && n <= last) {
        highlight(k, true);
        return;
      }
      const g = gen;
      const s = set;
      fetchPage(s, n).then((ok) => {
        if (g !== gen || s !== set || list.hidden || !ok) return;
        if (!last) drawOnly(n); // the first page had failed: start the list again here
        else if (n < first || n > last) {
          if (n === last + 1) append(n);
          else if (n === first - 1) prepend(n);
          else drawOnly(n);
        }
        failedAt = 0;
        say(top, "");
        say(empty, size() ? "" : text.none);
        highlight(k, true);
        requestAnimationFrame(fill);
      });
    }

    // the search the box asks for: its text once typed into, else the whole list
    const wanted = () => (typed ? input.value.trim() : "");
    // the list on show is the answer for that search (not for text typed before it)
    const current = () => !list.hidden && set !== null && last > 0 && query === wanted();

    // the first page of a search; unsearched, the chosen option is highlighted when it is on it.
    // `thenPick`: Enter came before the answer, so the highlighted option is picked once it is there
    function search(q, thenPick) {
      clearTimeout(timer);
      gen++;
      query = q;
      set = lookup(q);
      busy = false;
      active = -1;
      input.removeAttribute("aria-activedescendant");
      clearRows();
      say(top, "");
      list.scrollTop = 0;
      const g = gen;
      const s = set;
      if (!s.rows.has(1)) say(empty, text.loading);
      fetchPage(s, 1).then((ok) => {
        if (g !== gen || list.hidden) return;
        if (!ok) {
          failedAt = 1;
          say(empty, text.failed);
          return;
        }
        failedAt = 0;
        drawOnly(1);
        say(empty, size() ? "" : text.none);
        let k = -1;
        if (q) k = size() ? 0 : -1; // Enter takes the first match
        else if (select.value === "") k = head() ? 0 : -1;
        else {
          const at = (s.rows.get(1) || []).findIndex((r) => String(r.id) === select.value);
          if (at >= 0) k = head() + at;
        }
        highlight(k, true);
        if (thenPick && k >= 0) pick(k);
        else requestAnimationFrame(fill);
      });
    }

    // a failed page, tapped: ask for it again
    function retry() {
      const n = failedAt;
      failedAt = 0;
      if (!last) search(query);
      else if (n === last + 1 || n === first - 1) grow(n);
    }

    function showValue() {
      input.value = label(select.options[select.selectedIndex]);
      wrap.classList.toggle("has-value", select.value !== "");
    }

    function show() {
      if (!list.hidden || input.disabled) return false;
      list.hidden = false;
      wrap.classList.add("open");
      input.setAttribute("aria-expanded", "true");
      place(wrap);
      return true;
    }

    function open() {
      if (!show()) return;
      typed = false;
      search("");
      input.select();
    }

    function close(restore) {
      if (list.hidden) return;
      clearTimeout(timer);
      gen++;
      busy = false;
      list.hidden = true;
      wrap.classList.remove("open", "up");
      input.setAttribute("aria-expanded", "false");
      highlight(-1);
      clearRows();
      say(top, "");
      say(empty, "");
      if (restore) showValue();
    }

    function pick(k) {
      const item = itemAt(k);
      if (!item) return;
      close(false);
      choose(item);
    }

    // Tab right after typing: the list closes and focus moves on; the typed text's first match (or the
    // empty option, for an emptied box) is chosen when the answer comes, unless the box is used again
    function pickLater(q) {
      const g = gen;
      if (!q) {
        if (blank) choose({ id: "", name: label(blank) });
        return;
      }
      const s = lookup(q);
      fetchPage(s, 1).then((ok) => {
        if (!ok || g !== gen || !list.hidden) return;
        const row = (s.rows.get(1) || [])[0];
        if (row) choose(row);
      });
    }

    // the select takes the option (added when it is not there yet) and tells its listeners
    function choose(item) {
      const value = String(item.id);
      let opt = Array.from(select.options).find((o) => o.value === value);
      if (!opt) {
        opt = new Option(item.name, value);
        opt.dataset.comboAdded = "1";
        select.add(opt);
      }
      // options picked earlier go; the server-drawn ones stay (form.reset() goes back to them)
      Array.from(select.options).forEach((o) => {
        if (o !== opt && o.dataset.comboAdded) o.remove();
      });
      const changed = select.value !== value;
      opt.selected = true;
      showValue();
      if (changed) select.dispatchEvent(new Event("change", { bubbles: true }));
    }

    list.addEventListener("scroll", fill, { passive: true });

    input.addEventListener("keydown", (e) => {
      const isOpen = !list.hidden;
      switch (e.key) {
        case "ArrowDown":
        case "ArrowUp":
          e.preventDefault();
          if (!isOpen) open();
          else if (active < 0) goTo(e.key === "ArrowDown" ? 0 : size() - 1);
          else goTo(active + (e.key === "ArrowDown" ? 1 : -1));
          break;
        case "Home":
        case "End":
          if (!isOpen) return;
          e.preventDefault();
          goTo(e.key === "Home" ? 0 : size() - 1);
          break;
        case "PageDown":
        case "PageUp":
          if (!isOpen) return;
          e.preventDefault();
          goTo(Math.max(active, 0) + (e.key === "PageDown" ? 8 : -8));
          break;
        case "Enter":
          if (!isOpen) return; // closed: Enter submits the form as usual
          e.preventDefault();
          // the list on show is not the answer for the box yet (typed faster than the search, or still
          // loading): ask for it now and pick once it is there, never an option of an older search
          if (!current()) search(wanted(), true);
          else if (active >= 0) pick(active);
          break;
        case "Escape":
          if (!isOpen) return;
          e.preventDefault();
          e.stopPropagation();
          close(true);
          break;
        case "Tab":
          // focus moves on (no preventDefault); something typed is chosen, arrows alone choose nothing
          if (!isOpen) return;
          if (!typed) close(true);
          else if (current()) {
            if (active >= 0) pick(active);
            else close(true);
          } else {
            const q = wanted();
            close(true);
            pickLater(q);
          }
          break;
        default:
      }
    });

    input.addEventListener("input", () => {
      typed = true;
      const q = input.value.trim();
      // the first key opens the list on its matches (the typed text stays as it is); later keys wait
      // for a pause in typing, so the server gets one request per word, not per letter
      if (show()) { search(q); return; }
      clearTimeout(timer);
      timer = setTimeout(() => { if (!list.hidden) search(q); }, 200);
    });
    input.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || !list.hidden) return;
      // no default: the click would drop the caret into the text; the whole value is selected instead
      e.preventDefault();
      if (document.activeElement !== input) input.focus();
      open();
    });
    input.addEventListener("focus", () => input.select());
    input.addEventListener("blur", () => close(true));
    chev.addEventListener("mousedown", (e) => {
      e.preventDefault();
      if (list.hidden) { input.focus(); open(); } else close(true);
    });
    list.addEventListener("mousedown", (e) => {
      e.preventDefault(); // focus stays in the input
      const li = e.target.closest(".p-combo-opt");
      if (li) pick(+li.dataset.k);
      else if (failedAt && (e.target === empty || e.target === top)) retry();
    });
    list.addEventListener("mousemove", (e) => {
      const li = e.target.closest(".p-combo-opt");
      if (li && +li.dataset.k !== active) highlight(+li.dataset.k, false);
    });

    select.addEventListener("change", showValue);
    const form = select.form;
    if (form) form.addEventListener("reset", () => setTimeout(showValue, 0));
    showValue();
  }

  function init(scope) {
    (scope || document).querySelectorAll(".p-main select, .p-page select").forEach((s) => { if (wants(s)) build(s); });
  }

  document.addEventListener("htmx:afterSwap", (e) => init(e.target && e.target.isConnected && e.target.querySelectorAll ? e.target : document));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document));
  else init(document);
})();
