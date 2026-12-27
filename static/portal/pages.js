/* Content pages (plan-009 slice B). First block: the IT | EN tabs of the editor and the preview
   frame at a desktop (1280) or phone (390) width, scaled to its box. Second block: the text editor.
   Sets itself up on htmx:load, so it works
   after a boosted change and on a direct load. State lives per editor element and goes with the
   page. CSP-safe. */
(function () {
  "use strict";

  const WIDTHS = { desktop: 1280, mobile: 390 };
  const devices = new WeakMap(); // editor -> "desktop" | "mobile"

  const editorOf = (el) => (el instanceof Element ? el.closest("[data-pg-editor]") : null);
  const deviceOf = (editor) => {
    if (!devices.has(editor)) {
      devices.set(editor, window.matchMedia("(max-width: 767px)").matches ? "mobile" : "desktop");
    }
    return devices.get(editor);
  };

  function press(editor) {
    editor.querySelectorAll("[data-pg-device]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.pgDevice === deviceOf(editor)));
    });
  }

  function fit(frame) {
    const editor = editorOf(frame);
    const stage = frame.parentElement;
    const main = frame.contentDocument && frame.contentDocument.getElementById("main");
    if (!editor || !stage || !stage.clientWidth) return; // a closed preview has no width yet
    const width = WIDTHS[deviceOf(editor)];
    const scale = Math.min(1, stage.clientWidth / width);
    stage.classList.add("is-scaled");
    frame.style.width = width + "px";
    frame.style.transform = "scale(" + scale + ")";
    // a narrow frame in a wide box sits in the middle
    frame.style.marginLeft = Math.max((stage.clientWidth - width * scale) / 2, 0) + "px";
    const height = main ? Math.ceil(main.getBoundingClientRect().height) : 0;
    if (height) {
      frame.style.height = height + "px";
      // a transform does not shrink the box: take back the empty room under the scaled frame
      frame.style.marginBottom = -Math.floor(height * (1 - scale)) + "px";
    }
  }

  const frameOf = (editor) => editor.querySelector("iframe.pg-frame");
  const fitAll = (editor) => {
    const frame = frameOf(editor);
    if (frame) fit(frame);
  };

  function showLang(editor, lang) {
    const input = editor.querySelector('input[name="pv_lang"]');
    if (!input) return;
    editor.dataset.lang = lang;
    editor.querySelectorAll("[data-pg-tab]").forEach((tab) => {
      const on = tab.dataset.pgTab === lang;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
    });
    editor.querySelectorAll("[data-pg-lang]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.pgLang === lang));
    });
    if (input.value === lang) return;
    input.value = lang;
    // the preview listens to the form
    input.form.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // the preview box is observed, not the stage: the stage is replaced by every refresh
  const watched = new WeakSet();
  const resizer = window.ResizeObserver ? new ResizeObserver((entries) => {
    entries.forEach((entry) => {
      const frame = entry.target.querySelector("iframe.pg-frame");
      const stage = frame && frame.parentElement;
      // only a width change matters; the height is set by fit() itself
      if (!stage || stage.dataset.pgWidth === String(stage.clientWidth)) return;
      stage.dataset.pgWidth = String(stage.clientWidth);
      fit(frame);
    });
  }) : null;

  function init(root) {
    const scope = root instanceof Element ? root : document.body;
    const editor = editorOf(scope);
    const editors = editor ? [editor] : Array.from(scope.querySelectorAll("[data-pg-editor]"));
    editors.forEach((one) => {
      one.classList.add("is-js");
      showLang(one, one.dataset.lang);
      press(one);
      const box = one.querySelector("#pg-preview-box");
      if (box && !box.dataset.pgSeen) {
        box.dataset.pgSeen = "1";
        if (window.matchMedia("(min-width: 1024px)").matches) box.open = true;
      }
      const preview = one.querySelector(".pg-preview, .pg-pv");
      if (resizer && preview && !watched.has(preview)) {
        watched.add(preview);
        resizer.observe(preview);
      }
      fitAll(one);
    });
  }

  // iframe load and details toggle events do not bubble: listen while capturing
  document.addEventListener("load", (e) => {
    if (e.target instanceof HTMLIFrameElement && e.target.classList.contains("pg-frame")) fit(e.target);
  }, true);
  document.addEventListener("toggle", (e) => {
    const editor = editorOf(e.target);
    if (editor && e.target.open) fitAll(editor);
  }, true);

  document.addEventListener("click", (e) => {
    const button = e.target instanceof Element
      ? e.target.closest("[data-pg-device], [data-pg-lang], [data-pg-tab], [data-pg-open]") : null;
    const editor = editorOf(button);
    if (!button || !editor) return;
    if (button.dataset.pgDevice) {
      devices.set(editor, button.dataset.pgDevice);
      press(editor);
      fitAll(editor);
    } else if (button.dataset.pgLang || button.dataset.pgTab) {
      showLang(editor, button.dataset.pgLang || button.dataset.pgTab);
    } else {
      const box = editor.querySelector("#pg-preview-box");
      if (!box) return;
      box.open = true;
      box.scrollIntoView({ block: "start" });
    }
  });

  document.addEventListener("keydown", (e) => {
    const tab = e.target instanceof Element ? e.target.closest("[data-pg-tab]") : null;
    if (!tab || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
    const other = Array.from(tab.parentElement.children).find((b) => b !== tab);
    e.preventDefault();
    showLang(editorOf(tab), other.dataset.pgTab);
    other.focus();
  });

  document.addEventListener("htmx:beforeRequest", (e) => {
    if (e.target instanceof Element && e.target.id === "pg-preview") e.target.setAttribute("aria-busy", "true");
  });
  document.addEventListener("htmx:afterRequest", (e) => {
    if (e.target instanceof Element && e.target.id === "pg-preview") e.target.removeAttribute("aria-busy");
  });
  document.addEventListener("htmx:load", (e) => init(e.target));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document.body));
  else init(document.body);
})();

/* The text editor: a contenteditable over each textarea (the textarea stays the posted field),
   paste cleaning, links, pictures, live fields, FAQ cards and the leave-without-saving question.
   What is written here is only a convenience: the server's sanitiser is the gate. */
(function () {
  "use strict";

  /* ---------- allowlist rebuild (mirrors apps/content/page_html.py) ---------- */
  const DROP = new Set(("script style template iframe object embed noscript svg math head title xml " +
    "meta link form input button select textarea xmp noembed noframes").split(" "));
  const BREAKS = new Set(("address article aside body caption center dd div dl dt figcaption figure " +
    "footer header hr li main nav p pre section table tbody td tfoot th thead tr").split(" "));
  const HEADINGS = { h1: "h2", h2: "h2", h3: "h3", h4: "h3", h5: "h3", h6: "h3" };
  const BLOCK = /^(p|h2|h3|ul|ol|li|blockquote)$/;
  const IMAGE_RE = /^\/media\/pages\/[0-9a-f]{32}\.webp$/;
  const SIZE_RE = /^[1-9][0-9]{0,4}$/;
  const word = new WeakSet(); // list items built from Word list paragraphs

  function cleanHref(raw) {
    let v = String(raw || "").replace(/[\t\n\r]/g, "").trim();
    if (v.toLowerCase().startsWith(location.origin.toLowerCase() + "/")) v = v.slice(location.origin.length);
    if (!v || v.length > 500) return "";
    let m;
    if ((m = /^mailto:(.*)$/i.exec(v))) {
      return /^[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/.test(m[1]) ? "mailto:" + m[1] : "";
    }
    if ((m = /^tel:(.*)$/i.exec(v))) {
      return /^[0-9 +()-]{1,40}$/.test(m[1]) && /[0-9]/.test(m[1]) ? "tel:" + m[1] : "";
    }
    if ((m = /^https:(\/\/[^/?#].*)$/i.exec(v))) return /[\s\\]/.test(v) ? "" : "https:" + m[1];
    if (!/^\/(it|en)\//.test(v) || v.includes("//") || /[\s\\]/.test(v)) return "";
    // only ASCII escapes can spell "." or "/"; a stray % is kept, as the server keeps it
    const route = v.split("?")[0].split("#")[0]
      .replace(/%([0-7][0-9a-f])/gi, (m, hex) => String.fromCharCode(parseInt(hex, 16)));
    return route.split(/[/\\]/).some((p) => p === "." || p === "..") ? "" : v;
  }

  const isBlock = (n) => n.nodeType === 1 && BLOCK.test(n.localName);
  const hasContent = (n) => n.textContent.trim() !== "" ||
    (n.nodeType === 1 && (n.localName === "img" || !!n.querySelector("img")));
  const isGap = (n) => (n.nodeType === 3 && !n.data.trim()) || n.nodeName === "BR";

  function trim(nodes) {
    while (nodes.length && isGap(nodes[0])) nodes.shift();
    while (nodes.length && isGap(nodes[nodes.length - 1])) nodes.pop();
    return nodes;
  }

  // opt: { doc, mini, paste, images (skipped count) }
  function element(opt, tag, nodes) {
    const el = opt.doc.createElement(tag);
    if (nodes) el.append(...nodes);
    return el;
  }

  // runs of inline nodes become a <tag>; blocks pass through
  function wrapRuns(opt, tag, nodes) {
    const out = [];
    let run = [];
    const flush = () => {
      if (run.some(hasContent)) out.push(element(opt, tag, trim(run)));
      run = [];
    };
    nodes.forEach((n) => {
      if (isBlock(n)) { flush(); out.push(n); } else run.push(n);
    });
    flush();
    return out;
  }

  function wrapInline(opt, el, nodes) {
    if (nodes.some(isBlock) || !nodes.some(hasContent)) return nodes;
    el.append(...nodes);
    return [el];
  }

  const children = (opt, node) => Array.from(node.childNodes).flatMap((n) => convert(opt, n));

  // a list item holds text and nested lists only
  function itemParts(opt, nodes) {
    const out = [];
    nodes.forEach((n) => {
      if (isBlock(n) && n.localName !== "ul" && n.localName !== "ol") {
        if (out.length) out.push(element(opt, "br"));
        out.push(...itemParts(opt, Array.from(n.childNodes)));
      } else out.push(n);
    });
    return trim(out);
  }

  function list(opt, node) {
    const items = [];
    const add = (nodes) => {
      if (nodes.some((n) => hasContent(n))) items.push(element(opt, "li", nodes));
    };
    Array.from(node.childNodes).forEach((child) => {
      const tag = child.nodeType === 1 ? child.localName : "";
      if (tag === "ul" || tag === "ol") { // what "indent" writes: it belongs to the item above
        const nested = list(opt, child);
        if (items.length) items[items.length - 1].append(...nested);
        else nested.forEach((l) => items.push(...l.children));
      } else {
        add(itemParts(opt, tag === "li" ? children(opt, child) : convert(opt, child)));
      }
    });
    return items.length ? [element(opt, node.localName, items)] : [];
  }

  function convert(opt, node) {
    if (node.nodeType === 3) return [opt.doc.createTextNode(node.data.replace(/[ \t\n\r\f]+/g, " "))];
    if (node.nodeType !== 1) return []; // comments
    const tag = node.localName;
    if (DROP.has(tag)) return [];
    const style = (node.getAttribute("data-pg-style") || node.getAttribute("style") || "").replace(/\s/g, "").toLowerCase();
    if (tag === "span" && style.includes("mso-list:ignore")) return [];
    if (tag === "br") return [element(opt, "br")];
    if (tag === "img") {
      const src = node.getAttribute("src") || "";
      if (opt.paste) { opt.images += 1; return []; }
      if (opt.mini || !IMAGE_RE.test(src)) return [];
      const img = element(opt, "img");
      img.setAttribute("src", src);
      img.setAttribute("alt", node.getAttribute("alt") || "");
      ["width", "height"].forEach((name) => {
        const value = node.getAttribute(name) || "";
        if (SIZE_RE.test(value)) img.setAttribute(name, value);
      });
      return [img];
    }
    if (tag === "ul" || tag === "ol") return list(opt, node);
    const inner = children(opt, node);
    if (tag === "a") {
      const href = cleanHref(node.getAttribute("href"));
      if (!href) return inner;
      const a = element(opt, "a");
      a.setAttribute("href", href);
      return wrapInline(opt, a, inner);
    }
    if (tag === "strong" || tag === "b") {
      return style.includes("font-weight:normal") ? inner : wrapInline(opt, element(opt, "strong"), inner);
    }
    if (tag === "em" || tag === "i") return wrapInline(opt, element(opt, "em"), inner);
    if (tag === "blockquote" && !opt.mini) {
      const flat = inner.flatMap((n) => (n.nodeName === "BLOCKQUOTE" ? Array.from(n.childNodes) : [n]));
      const blocks = wrapRuns(opt, "p", flat);
      return blocks.length ? [element(opt, "blockquote", blocks)] : [];
    }
    if (HEADINGS[tag]) return wrapRuns(opt, opt.mini ? "p" : HEADINGS[tag], inner);
    if (tag === "p" && (/MsoListParagraph/.test(node.className) || style.includes("mso-list:l"))) {
      const parts = itemParts(opt, inner);
      if (!parts.some(hasContent)) return [];
      const li = element(opt, "li", parts);
      word.add(li);
      return [li];
    }
    if (BREAKS.has(tag) || tag === "blockquote") return wrapRuns(opt, "p", inner);
    return inner; // unknown: unwrapped, its text is kept
  }

  function groupWord(opt, nodes) {
    const out = [];
    let current = null;
    nodes.forEach((n) => {
      if (!word.has(n)) { current = null; out.push(n); return; }
      if (!current) { current = element(opt, "ul"); out.push(current); }
      current.append(n);
    });
    nodes.forEach((n) => {
      if (n.nodeName === "BLOCKQUOTE") n.replaceChildren(...groupWord(opt, Array.from(n.childNodes)));
    });
    return out;
  }

  // the clean blocks of `root`, built in a document that loads nothing
  function rebuild(root, mini, paste) {
    const opt = { doc: document.implementation.createHTMLDocument(""), mini: mini, paste: paste, images: 0 };
    const blocks = groupWord(opt, wrapRuns(opt, "p", children(opt, root)));
    return { blocks: blocks, images: opt.images };
  }

  function parseHtml(html) {
    // style rules and attributes are renamed before parsing: the CSP would report each of them
    const safe = String(html)
      .replace(/<style\b[\s\S]*?<\/style\s*>/gi, "")
      // the tag patterns step over quoted values: a ">" or "style=" inside one is only text
      .replace(/<[a-zA-Z](?:[^>=]|=\s*(?:"[^"]*"|'[^']*'|(?![\s"'])))*>/g, (tag) => tag.replace(
        /(=\s*(?:"[^"]*"|'[^']*'))|(?<=[\s/"'])style(?=\s*=)/gi, (m, value) => value || "data-pg-style"));
    return new DOMParser().parseFromString(safe, "text/html").body;
  }

  const htmlOf = (blocks) => blocks.map((b) => b.outerHTML).join("\n");

  /* ---------- one text box ---------- */
  const boxes = new WeakMap(); // [data-pg-rte] -> { ta, area, range }
  const rteOf = (node) => {
    const el = node && (node.nodeType === 1 ? node : node.parentElement);
    return el ? el.closest("[data-pg-rte]") : null;
  };
  const editorOf = (el) => (el instanceof Element ? el.closest("[data-pg-editor]") : null);
  const exec = (name, value) => document.execCommand(name, false, value);

  function note(where, text, error) {
    const line = where && where.querySelector("[data-pg-status]");
    if (!line) return;
    line.textContent = text;
    line.classList.toggle("is-error", !!error);
  }

  function seed(box) {
    const { blocks } = rebuild(parseHtml(box.ta.value), box.mini, false);
    box.area.replaceChildren(...blocks.map((b) => document.importNode(b, true)));
  }

  function setUpBox(rte) {
    if (boxes.has(rte)) return;
    const ta = rte.querySelector("textarea");
    const label = rte.querySelector("label");
    if (!ta || !label) return;
    const old = rte.querySelector(".pg-editable");
    if (old) old.remove();
    const area = document.createElement("div");
    area.className = "pg-editable";
    area.contentEditable = "true";
    area.setAttribute("role", "textbox");
    area.setAttribute("aria-multiline", "true");
    label.id = ta.id + "_label";
    area.setAttribute("aria-labelledby", label.id);
    area.lang = ta.lang;
    // a link in the text is something to edit: <body hx-boost> must not make it a page change
    area.setAttribute("hx-boost", "false");
    const box = { ta: ta, area: area, range: null, mini: rte.hasAttribute("data-mini") };
    boxes.set(rte, box);
    seed(box);
    // in the editor's own format, so that an action that changes nothing is not a change
    ta.value = htmlOf(rebuild(area, box.mini, false).blocks);
    ta.after(area);
    // last resort (Android composition): the browser's own style="" never stays in the text
    new MutationObserver(() => {
      area.querySelectorAll("[style]").forEach((el) => el.removeAttribute("style"));
    }).observe(area, { subtree: true, childList: true, attributes: true, attributeFilter: ["style"] });
    rte.classList.add("is-rte");
    rte.querySelectorAll(".pg-tb > *").forEach((item, i) => { item.tabIndex = i ? -1 : 0; });
  }

  function sync(rte) {
    const box = boxes.get(rte);
    if (!box) return;
    const value = htmlOf(rebuild(box.area, box.mini, false).blocks);
    if (box.ta.value === value) return;
    box.ta.value = value;
    box.ta.dispatchEvent(new Event("input", { bubbles: true })); // the preview listens to the form
  }

  function rangeIn(box) {
    const sel = window.getSelection();
    if (!sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    return box.area.contains(range.commonAncestorContainer) ? range.cloneRange() : null;
  }

  // the caret where it was, or at the end of the text
  function restore(rte, move) {
    const box = boxes.get(rte);
    // already there: selecting again would drop the typing style (Bold at a caret)
    const there = !move && document.activeElement === box.area && !!rangeIn(box);
    box.area.focus({ preventScroll: true });
    exec("styleWithCSS", "false");
    exec("defaultParagraphSeparator", "p");
    if (there) return;
    let range = box.range;
    if (!range || !box.area.contains(range.commonAncestorContainer)) {
      range = document.createRange();
      range.selectNodeContents(box.area.lastElementChild || box.area);
      range.collapse(false);
    }
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  const around = (box, selector) => {
    const range = rangeIn(box) || box.range;
    if (!range) return null;
    let node = range.startContainer;
    if (node.nodeType === 1 && node.childNodes[range.startOffset] && !range.collapsed) {
      node = node.childNodes[range.startOffset];
    }
    const el = node.nodeType === 1 ? node : node.parentElement;
    const found = el && el.closest(selector);
    return found && found !== box.area && box.area.contains(found) ? found : null;
  };

  function states(rte) {
    const box = boxes.get(rte);
    const heading = around(box, "h2, h3");
    rte.querySelectorAll("[data-pg-cmd][aria-pressed]").forEach((button) => {
      const cmd = button.dataset.pgCmd;
      let on;
      if (cmd === "link") on = !!around(box, "a");
      else if (heading && cmd === "bold") on = !!around(box, "b, strong"); // headings look bold anyway
      else on = document.queryCommandState(cmd);
      button.setAttribute("aria-pressed", String(on));
    });
    const select = rte.querySelector("[data-pg-block]");
    if (select) {
      select.value = around(box, "blockquote") ? "blockquote" : heading ? heading.localName : "p";
    }
  }

  function setBlock(rte, value) {
    const box = boxes.get(rte);
    box.range = rangeIn(box) || box.range; // selectionchange may not have arrived yet
    restore(rte);
    const quoted = !!around(box, "blockquote");
    if (value === "blockquote") {
      if (!quoted) exec("formatBlock", "<blockquote>");
    } else {
      if (quoted) exec("outdent");
      exec("formatBlock", "<" + value + ">");
    }
    sync(rte);
    states(rte);
  }

  /* ---------- joining blocks ---------- */
  // When the browser joins two different blocks itself it writes <span style>, which the CSP
  // refuses: such a join is made here.
  const LEAF = "p, h2, h3, li";
  const JOINS = /^(delete(Content|Word|SoftLine|HardLine|EntireSoftLine|ByCut)|insert(Text|ReplacementText|Paragraph|LineBreak)$)/;
  const nestedList = (block) => block.querySelector(":scope > ul, :scope > ol");
  const endOf = (block) => {
    const list = nestedList(block);
    return list ? Array.prototype.indexOf.call(block.childNodes, list) : block.childNodes.length;
  };

  // the text block that holds one end of a range: { block, node, offset }
  function blockAt(area, node, offset, atEnd) {
    const el = node.nodeType === 1 ? node : node.parentElement;
    const own = el.closest(LEAF);
    if (own && area.contains(own)) return { block: own, node: node, offset: offset };
    let child = node.childNodes[atEnd ? offset - 1 : offset];
    while (child && child.nodeType === 1 && !child.matches(LEAF)) {
      child = atEnd ? child.lastElementChild : child.firstElementChild;
    }
    if (!child || child.nodeType !== 1) return null;
    return { block: child, node: child, offset: atEnd ? child.childNodes.length : 0 };
  }

  // nothing typed between the start of the block and this point
  function atStart(at) {
    const before = document.createRange();
    before.setStart(at.block, 0);
    before.setEnd(at.node, at.offset);
    return !before.toString() && !before.cloneContents().querySelector("img, br");
  }

  // Backspace at the start or Delete at the end of a block also takes its neighbour
  function reach(box, caret, type) {
    const at = blockAt(box.area, caret.startContainer, caret.startOffset, false);
    if (!at) return null;
    const leaves = Array.from(box.area.querySelectorAll(LEAF));
    const i = leaves.indexOf(at.block);
    const range = document.createRange();
    if (/Backward$/.test(type) && i > 0 && atStart(at)) {
      range.setStart(leaves[i - 1], endOf(leaves[i - 1]));
      range.setEnd(at.node, at.offset);
      return range;
    }
    if (/Forward$/.test(type) && leaves[i + 1]) {
      const after = document.createRange();
      after.setStart(at.node, at.offset);
      after.setEnd(at.block, endOf(at.block));
      const rest = after.cloneContents(); // one <br> at the end only holds the line open
      if (after.toString() || rest.querySelector("img") || rest.querySelectorAll("br").length > 1) return null;
      range.setStart(at.node, at.offset);
      range.setEnd(leaves[i + 1], 0);
      return range;
    }
    return null;
  }

  // Does what the edit would do to two different blocks: true = done, the caret is at the join.
  function join(box, type) {
    let range = rangeIn(box);
    const selected = !!range && !range.collapsed;
    if (range && !selected) range = type.startsWith("delete") ? reach(box, range, type) : null;
    if (!range) return false;
    const a = blockAt(box.area, range.startContainer, range.startOffset, false);
    const b = blockAt(box.area, range.endContainer, range.endOffset, true);
    if (!a || !b || a.block === b.block) return false;
    const leaves = Array.from(box.area.querySelectorAll(LEAF));
    if (selected && atStart(a) && atStart(b)) {
      // whole blocks (a triple click): the block after them was not meant
      const last = leaves[leaves.indexOf(b.block) - 1];
      window.getSelection().setBaseAndExtent(a.node, a.offset, last, endOf(last));
      return join(box, type);
    }
    const first = a.block;
    const second = b.block;
    if (first.localName === second.localName && first.parentNode === second.parentNode) return false;
    const empty = !hasContent(first); // an empty line before: it goes, the next one stays as it is
    const cut = document.createRange();
    cut.setStart(a.node, a.offset);
    cut.setEnd(b.node, b.offset);
    cut.deleteContents();
    let gone = second;
    let caret = [second, 0];
    if (empty && !first.contains(second)) {
      gone = first;
    } else {
      if (!hasContent(first)) first.querySelectorAll(":scope > br").forEach((br) => br.remove());
      const kept = hasContent(second);
      const moved = Array.from(second.childNodes);
      const lists = moved.filter((n) => n.nodeName === "UL" || n.nodeName === "OL");
      const text = moved.filter((n) => !lists.includes(n) && (kept || n.nodeName !== "BR"));
      const before = nestedList(first);
      caret = [first, endOf(first)];
      text.forEach((n) => first.insertBefore(n, before));
      if (first.localName === "li") first.append(...lists);
      else first.after(...lists);
    }
    let parent = gone.parentElement;
    gone.remove();
    while (parent && parent !== box.area && parent !== first && !parent.children.length && !parent.textContent.trim()) {
      const up = parent.parentElement;
      parent.remove();
      parent = up;
    }
    const block = caret[0];
    if (!block.firstChild) block.append(document.createElement("br"));
    window.getSelection().collapse(block, caret[1]);
    return true;
  }

  // Bold in a heading would be written as style="font-weight: normal": true = handled here
  function headingBold(box) {
    const range = rangeIn(box);
    if (!range) return false;
    const headings = Array.from(box.area.querySelectorAll("h2, h3"));
    if (!headings.some((h) => range.intersectsNode(h))) return false;
    const node = range.commonAncestorContainer;
    const within = !!(node.nodeType === 1 ? node : node.parentElement).closest("h2, h3");
    if (!within && !document.queryCommandState("bold")) return false; // bolds the other blocks only
    const strong = around(box, "b, strong");
    if (strong && strong.closest("h2, h3")) strong.replaceWith(...strong.childNodes);
    return true;
  }

  /* ---------- dialogs ---------- */
  let open = null; // { dialog, rte, link, img, upload }

  function show(editor, selector, context) {
    const dialog = editor.querySelector(selector);
    if (!dialog || dialog.open || (open && open.dialog.open)) return null;
    open = Object.assign({ dialog: dialog }, context);
    dialog.showModal();
    return dialog;
  }

  // close first (the caret goes back), then change the text
  function close() {
    const was = open;
    open = null;
    if (!was) return null;
    was.dialog.close();
    if (was.rte && was.rte.isConnected) restore(was.rte);
    return was;
  }

  function openLink(rte) {
    const box = boxes.get(rte);
    box.range = rangeIn(box) || box.range;
    const link = around(box, "a");
    const dialog = show(editorOf(rte), "[data-pg-linkdlg]", { rte: rte, link: link });
    if (!dialog) return;
    const url = dialog.querySelector("#pg-link-url");
    url.value = link ? link.getAttribute("href") : "";
    dialog.querySelector("#pg-link-page").value = "";
    dialog.querySelector("[data-pg-linkerr]").textContent = "";
    dialog.querySelector('[data-pg-link="remove"]').hidden = !link;
    url.focus();
  }

  function selectNode(node) {
    const range = document.createRange();
    range.selectNode(node);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function linkAction(action) {
    if (!open) return;
    const dialog = open.dialog;
    let href = "";
    if (action === "apply") {
      href = cleanHref(dialog.querySelector("#pg-link-url").value);
      if (!href) {
        dialog.querySelector("[data-pg-linkerr]").textContent =
          "Use https://, mailto:, tel: or a page of this site (/it/… or /en/…).";
        return;
      }
    }
    const page = dialog.querySelector("#pg-link-page");
    const label = page.value ? page.options[page.selectedIndex].text : href;
    const was = close();
    const box = boxes.get(was.rte);
    if (action === "remove") {
      if (was.link) { selectNode(was.link); exec("unlink"); }
    } else if (was.link) {
      was.link.setAttribute("href", href);
    } else if (window.getSelection().isCollapsed) {
      const a = document.createElement("a");
      a.setAttribute("href", href);
      a.textContent = label;
      exec("insertHTML", a.outerHTML);
    } else {
      exec("createLink", href);
    }
    box.range = rangeIn(box);
    sync(was.rte);
    states(was.rte);
  }

  /* ---------- pictures ---------- */
  let wanted = null; // { rte } for the text, { lead } for the About picture

  function choose(editor, target) {
    const input = editor.querySelector("[data-pg-file]");
    wanted = target;
    input.value = "";
    input.click();
  }

  async function upload(editor, file, target) {
    const where = target.rte || target.lead;
    note(where, "Uploading the picture…");
    const data = new FormData();
    data.append("image", file);
    const meta = document.querySelector('meta[name="csrf-token"]');
    let message = "The picture could not be uploaded. Check the connection and try again.";
    try {
      const response = await fetch(editor.dataset.upload, {
        method: "POST", body: data, headers: { "X-CSRFToken": meta ? meta.content : "" },
        redirect: "manual", // the only redirect here is the sign-in page
      });
      if (response.type === "opaqueredirect") {
        note(where, "Your session ended. Sign in again, then choose the image again.", true);
        return;
      }
      const json = (response.headers.get("Content-Type") || "").startsWith("application/json");
      const answer = json ? await response.json() : null;
      if (response.status === 201 && answer && IMAGE_RE.test(answer.url)) {
        if (!where.isConnected) return;
        note(where, "");
        picked(editor, target, answer);
        return;
      }
      if (response.status === 422 && answer && answer.error) message = String(answer.error);
      else message = "The picture could not be uploaded (error " + response.status + ").";
    } catch (err) {
      // a lost connection or an unreadable answer: the message above
    }
    note(where, message, true);
  }

  function picked(editor, target, answer) {
    if (target.lead) {
      const thumb = target.lead.querySelector("[data-pg-thumb]");
      thumb.src = answer.url;
      thumb.width = answer.width;
      thumb.height = answer.height;
      thumb.hidden = false;
      target.lead.querySelector("[data-pg-lead-remove]").hidden = false;
      setLead(editor, String(answer.id));
    } else if (open && open.dialog.open && open.dialog.matches("[data-pg-imgdlg]")) {
      note(target.rte, "Finish the open picture first, then choose the next one again.", true);
    } else {
      close(); // one dialog at a time: the link or live-field one gives way
      openImage(target.rte, null, answer);
    }
  }

  function setLead(editor, value) {
    const input = editor.querySelector('input[name="lead_image"]');
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function openImage(rte, img, answer) {
    const dialog = show(editorOf(rte), "[data-pg-imgdlg]", { rte: rte, img: img, upload: answer });
    if (!dialog) return;
    dialog.querySelector("[data-pg-imgthumb]").src = img ? img.getAttribute("src") : answer.url;
    const alt = dialog.querySelector("#pg-img-alt");
    alt.value = img ? img.getAttribute("alt") || "" : "";
    dialog.querySelector('[data-pg-img="remove"]').hidden = !img;
    alt.focus();
  }

  function imageAction(action) {
    if (!open) return;
    const alt = open.dialog.querySelector("#pg-img-alt").value.trim();
    const was = close();
    if (action === "remove") {
      selectNode(was.img);
      exec("delete");
      if (was.img.isConnected) was.img.remove();
    } else if (was.img) {
      was.img.setAttribute("alt", alt);
    } else {
      const img = document.createElement("img");
      img.setAttribute("src", was.upload.url);
      img.setAttribute("alt", alt);
      img.setAttribute("width", String(was.upload.width));
      img.setAttribute("height", String(was.upload.height));
      join(boxes.get(was.rte), "insertHTML");
      exec("insertHTML", img.outerHTML);
    }
    sync(was.rte);
  }

  /* ---------- paste and drop ---------- */
  function insert(rte, data) {
    const box = boxes.get(rte);
    const html = data.getData("text/html");
    const text = data.getData("text/plain");
    let skipped = data.files ? data.files.length : 0;
    if (html) {
      const clean = rebuild(parseHtml(html), box.mini, true);
      skipped = clean.images;
      // one plain paragraph joins the line the caret is on
      const one = clean.blocks.length === 1 && clean.blocks[0].localName === "p";
      const out = one ? clean.blocks[0].innerHTML : htmlOf(clean.blocks);
      if (out) {
        join(box, "insertFromPaste");
        exec("insertHTML", out);
      }
    } else if (text) {
      join(box, "insertFromPaste");
      exec("insertText", text);
    }
    note(rte, skipped ? "Pictures cannot be pasted or dropped. Use the Image button." : "");
    sync(rte);
  }

  let dragging = false; // a drag that started inside the page's text

  document.addEventListener("paste", (e) => {
    const rte = rteOf(e.target);
    if (!rte || !boxes.has(rte) || !e.target.closest(".pg-editable")) return;
    e.preventDefault();
    insert(rte, e.clipboardData);
  });
  document.addEventListener("dragstart", (e) => { dragging = !!rteOf(e.target); });
  document.addEventListener("dragend", () => { dragging = false; });
  document.addEventListener("drop", (e) => {
    const area = e.target instanceof Node ? (e.target.nodeType === 1 ? e.target : e.target.parentElement).closest(".pg-editable") : null;
    if (!area) return;
    e.preventDefault();
    const rte = rteOf(area);
    if (dragging) { note(rte, "To move text, cut it and paste it."); return; }
    let range = null;
    if (document.caretRangeFromPoint) range = document.caretRangeFromPoint(e.clientX, e.clientY);
    else if (document.caretPositionFromPoint) {
      const at = document.caretPositionFromPoint(e.clientX, e.clientY);
      if (at) { range = document.createRange(); range.setStart(at.offsetNode, at.offset); }
    }
    boxes.get(rte).range = range;
    restore(rte, true);
    insert(rte, e.dataTransfer);
  });
  document.addEventListener("beforeinput", (e) => {
    if (!(e.target instanceof Element) || !e.target.closest(".pg-editable")) return;
    const rte = rteOf(e.target);
    const type = e.inputType;
    // never let the browser insert foreign markup by itself
    if (e.inputType === "insertFromDrop" || e.inputType === "deleteByDrag") e.preventDefault();
    if (e.inputType === "insertFromPaste") e.preventDefault();
    if (e.defaultPrevented || !e.cancelable) return;
    if (type === "formatBold") {
      if (!headingBold(boxes.get(rte))) return;
      e.preventDefault();
    } else if (JOINS.test(type) && join(boxes.get(rte), type)) {
      e.preventDefault();
      const text = e.data || (e.dataTransfer && e.dataTransfer.getData("text/plain"));
      if (type === "insertParagraph" || type === "insertLineBreak") exec(type);
      else if (type.startsWith("insert") && text) exec("insertText", text);
    } else {
      return;
    }
    sync(rte);
    states(rte);
  });

  /* ---------- FAQ cards ---------- */
  let made = 0;

  function renumber(list) {
    Array.from(list.children).forEach((li, i) => {
      const pos = li.querySelector('input[name="faq_pos"]');
      if (pos) pos.value = String(i + 1);
    });
  }

  function addCard(section) {
    const item = boxes.get(section).blank.cloneNode(true);
    made += 1;
    item.querySelectorAll("[id]").forEach((el) => {
      const id = el.id + "new" + made;
      const label = item.querySelector('label[for="' + el.id + '"]');
      el.id = id;
      if (label) label.htmlFor = id;
    });
    const list = section.querySelector(".pg-faq-list");
    list.append(item);
    renumber(list);
    item.querySelectorAll("[data-pg-rte]").forEach(setUpBox);
    return item;
  }

  function faqChanged(section) {
    renumber(section.querySelector(".pg-faq-list"));
    const form = section.closest("form");
    form.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function faqAction(button) {
    const section = button.closest("[data-pg-faq]");
    const action = button.dataset.pgFaqAct;
    if (action === "add") {
      const item = addCard(section);
      const lang = editorOf(section).dataset.lang;
      item.querySelector('[data-pg-panel="' + lang + '"] input[type=text]').focus();
    } else {
      const item = button.closest(".pg-faq-item");
      if (action === "delete") {
        const filled = Array.from(item.querySelectorAll("input[type=text], textarea")).some((f) => f.value.trim());
        if (filled && !window.confirm("Delete this question in both languages?")) return;
        item.remove();
        section.querySelector('[data-pg-faq-act="add"]').focus();
      } else {
        const other = action === "up" ? item.previousElementSibling : item.nextElementSibling;
        if (!other) return;
        if (action === "up") other.before(item);
        else other.after(item);
        button.focus();
      }
    }
    faqChanged(section);
  }

  function setUpFaq(section) {
    if (boxes.has(section)) return;
    // the server always sends blank rows: one is the card "Add question" clones (kept untouched)
    const blank = section.querySelector("[data-pg-blank]");
    boxes.set(section, { blank: blank.cloneNode(true) });
    section.querySelectorAll("[data-pg-blank]").forEach((li) => {
      if (Array.from(li.querySelectorAll("input[type=text], textarea")).every((f) => !f.value.trim())) li.remove();
    });
    if (!section.querySelector(".pg-faq-item")) addCard(section);
  }

  /* ---------- leave without saving ---------- */
  const dirty = new WeakSet();
  const addresses = new WeakMap(); // editor -> its own URL
  const LEAVE = "Leave without saving? Your changes will be lost.";
  // only the editor proper: the confirm and version pages share the attribute, not the form
  const editorNow = () => {
    const form = document.getElementById("pg-form");
    return form ? form.closest("[data-pg-editor]") : null;
  };

  document.addEventListener("input", (e) => {
    if (!(e.target instanceof Element) || e.target.closest(".pg-tb") || !e.target.closest("#pg-form")) return;
    dirty.add(editorOf(e.target));
  });
  window.addEventListener("beforeunload", (e) => {
    const editor = editorNow();
    if (!editor || !dirty.has(editor)) return;
    e.preventDefault();
    e.returnValue = "";
  });
  // capture: before the page's other listeners start the progress bar or note the form as sent
  document.addEventListener("htmx:beforeRequest", (e) => {
    const d = e.detail;
    const editor = editorNow();
    if (!d || !d.boosted || !editor || !dirty.has(editor)) return;
    if (d.elt && d.elt.id === "pg-form") return; // saving is not leaving
    if (!window.confirm(LEAVE)) e.preventDefault();
  }, true);
  // Back / Forward sends no beforeRequest; the address has already changed when this runs
  document.addEventListener("htmx:historyCacheMiss", (e) => {
    const editor = editorNow();
    if (!editor || !dirty.has(editor)) return;
    if (window.confirm(LEAVE)) {
      dirty.delete(editor);
      return;
    }
    e.preventDefault();
    e.stopPropagation(); // the progress bar must not start
    history.pushState({ htmx: true }, "", addresses.get(editor));
  }, true);
  // Saved only when a page of this section answers: a sign-in page or an error keeps the guard
  document.addEventListener("htmx:beforeSwap", (e) => {
    const d = e.detail;
    const sent = d && d.requestConfig && d.requestConfig.elt;
    const editor = editorNow();
    if (!editor || !sent || sent.id !== "pg-form" || !d.xhr || d.xhr.status >= 400) return;
    if (new URL(d.xhr.responseURL, location.href).pathname.startsWith("/portal/pages/")) dirty.delete(editor);
  }, true);

  /* ---------- events ---------- */
  document.addEventListener("selectionchange", () => {
    const sel = window.getSelection();
    const rte = sel.rangeCount ? rteOf(sel.anchorNode) : null;
    const box = rte && boxes.get(rte);
    if (!box) return;
    const range = rangeIn(box);
    if (!range) return;
    box.range = range;
    states(rte);
  });

  // an empty box starts with a paragraph, so that the first words are in one
  document.addEventListener("focusin", (e) => {
    const area = e.target instanceof Element ? e.target.closest(".pg-editable") : null;
    if (!area) return;
    exec("styleWithCSS", "false");
    exec("defaultParagraphSeparator", "p");
    if (area.firstChild) return;
    const p = document.createElement("p");
    p.append(document.createElement("br"));
    area.append(p);
    window.getSelection().collapse(p, 0);
  });

  document.addEventListener("input", (e) => {
    if (e.target instanceof Element && e.target.classList.contains("pg-editable")) sync(rteOf(e.target));
  });

  // the pointer on a toolbar button must not take the selection away
  document.addEventListener("mousedown", (e) => {
    if (e.target instanceof Element && e.target.closest(".pg-tb button")) e.preventDefault();
  });

  document.addEventListener("change", (e) => {
    const el = e.target;
    if (!(el instanceof Element)) return;
    if (el.matches("[data-pg-block]")) {
      setBlock(rteOf(el), el.value);
    } else if (el.matches("#pg-link-page") && el.value && open) {
      const option = el.options[el.selectedIndex];
      const lang = boxes.get(open.rte).ta.lang === "en" ? "En" : "It";
      open.dialog.querySelector("#pg-link-url").value = option.dataset["path" + lang];
      open.dialog.querySelector("[data-pg-linkerr]").textContent = "";
    } else if (el.matches("[data-pg-file]") && el.files.length && wanted) {
      upload(editorOf(el), el.files[0], wanted);
    }
  });

  document.addEventListener("cancel", (e) => { // Esc in a dialog
    if (!open || e.target !== open.dialog) return;
    e.preventDefault();
    close();
  }, true);

  document.addEventListener("click", (e) => {
    const el = e.target instanceof Element ? e.target : null;
    const editor = editorOf(el);
    if (!editor) return;
    let hit;
    if ((hit = el.closest("[data-pg-cmd]"))) {
      const rte = rteOf(hit);
      const cmd = hit.dataset.pgCmd;
      const box = boxes.get(rte);
      box.range = rangeIn(box) || box.range;
      if (cmd === "link") { restore(rte); openLink(rte); }
      else if (cmd === "token") { restore(rte); show(editor, "[data-pg-tokendlg]", { rte: rte }); }
      else if (cmd === "image") { restore(rte); choose(editor, { rte: rte }); }
      else {
        restore(rte);
        if (cmd !== "bold" || !headingBold(box)) exec(cmd);
        sync(rte);
        states(rte);
      }
    } else if ((hit = el.closest("[data-pg-token]"))) {
      const was = close();
      join(boxes.get(was.rte), "insertHTML");
      exec("insertText", "[" + hit.dataset.pgToken + "]");
      sync(was.rte);
    } else if (el.closest("[data-pg-close]")) {
      close();
    } else if ((hit = el.closest("[data-pg-link]"))) {
      linkAction(hit.dataset.pgLink);
    } else if ((hit = el.closest("[data-pg-img]"))) {
      imageAction(hit.dataset.pgImg);
    } else if ((hit = el.closest("[data-pg-faq-act]"))) {
      faqAction(hit);
    } else if (el.closest("[data-pg-lead-pick]")) {
      choose(editor, { lead: el.closest("[data-pg-lead]") });
    } else if ((hit = el.closest("[data-pg-lead-remove]"))) {
      const lead = hit.closest("[data-pg-lead]");
      lead.querySelector("[data-pg-thumb]").hidden = true;
      hit.hidden = true;
      setLead(editor, "");
    } else if (el.closest(".pg-editable")) {
      if (el.closest("a")) e.preventDefault();
      if (el.localName === "img") {
        const rte = rteOf(el);
        selectNode(el);
        boxes.get(rte).range = rangeIn(boxes.get(rte));
        openImage(rte, el, null);
      }
    } else if ((hit = el.closest(".pg-rte > label"))) {
      const box = boxes.get(hit.parentElement);
      if (box) { e.preventDefault(); restore(hit.parentElement); }
    }
  });

  document.addEventListener("keydown", (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && el.closest(".pg-editable")) {
      e.preventDefault();
      openLink(rteOf(el));
    } else if (e.key === "Enter" && el.matches("#pg-link-url")) {
      e.preventDefault();
      linkAction("apply");
    } else if (e.key === "Enter" && el.matches("#pg-img-alt")) {
      e.preventDefault();
      imageAction("apply");
    } else if (el.closest(".pg-tb")) {
      const items = Array.from(el.closest(".pg-tb").children);
      const at = items.indexOf(el);
      const next = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: items.length - 1 }[e.key];
      if (at < 0 || next === undefined) return;
      e.preventDefault();
      const to = items[(next + items.length) % items.length];
      items.forEach((item) => { item.tabIndex = item === to ? 0 : -1; });
      to.focus();
    }
  });

  function init(root) {
    const scope = root instanceof Element ? root : document.body;
    const editor = editorOf(scope) || scope.querySelector("[data-pg-editor]");
    if (!editor) return;
    editor.querySelectorAll("[data-pg-faq]").forEach(setUpFaq); // before the editors are built
    editor.querySelectorAll("[data-pg-rte]").forEach(setUpBox);
    if (!addresses.has(editor)) {
      addresses.set(editor, location.pathname + location.search);
      // a refused save shows text that is not stored
      if (editor.querySelector("#pg-form") && editor.querySelector(".p-alert")) dirty.add(editor);
    }
  }
  document.addEventListener("htmx:load", (e) => init(e.target));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document.body));
  else init(document.body);
})();
