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

  function build(select) {
    select.dataset.comboReady = "1";
    const id = "combo-" + ++seq;
    const searchable = select.options.length > SEARCH_MIN;
    const noMatch = document.body.dataset.labelNoMatch || "No match";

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
    empty.textContent = noMatch;
    empty.hidden = true;

    // Options are data; only the matching ones are drawn, CHUNK at a time, and more are drawn when the list
    // is scrolled near its end ("scroll pagination"), so a select with thousands of options opens instantly.
    const opts = Array.from(select.options).map((opt, i) => ({
      i, text: label(opt), key: fold(label(opt)), disabled: opt.disabled, li: null,
    }));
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
      // open upwards when there is no room below
      const r = wrap.getBoundingClientRect();
      wrap.classList.toggle("up", window.innerHeight - r.bottom < 260 && r.top > window.innerHeight - r.bottom);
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

  function init(scope) {
    (scope || document).querySelectorAll(".p-main select, .p-page select").forEach((s) => { if (wants(s)) build(s); });
  }

  document.addEventListener("htmx:afterSwap", (e) => init(e.target && e.target.isConnected && e.target.querySelectorAll ? e.target : document));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document));
  else init(document);
})();
