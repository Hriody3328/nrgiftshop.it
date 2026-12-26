/* Banner editor (plan-009): the preview frame at a desktop (1280) or phone (390) width, scaled to
   its box; the IT / EN switch; chosen but unsaved images shown in the frame (data: URLs, because the
   CSP allows data: but not blob:). Sets itself up on htmx:load, so it works after a boosted change
   and on a direct load. State lives per editor element and goes with the page. CSP-safe. */
(function () {
  "use strict";

  const WIDTHS = { desktop: 1280, mobile: 390 };
  const FILES = { image: "pending_image", image_mobile: "pending_mobile" };
  // what the server takes; anything else (SVG, a huge file) is never read into the page
  const TYPES = ["image/jpeg", "image/png", "image/webp", "image/gif"];
  const state = new WeakMap(); // editor -> { device, image, image_mobile }

  const editorOf = (el) => (el instanceof Element ? el.closest("[data-bn-editor]") : null);
  const stateOf = (editor) => {
    if (!state.has(editor)) {
      const narrow = window.matchMedia("(max-width: 767px)").matches;
      state.set(editor, { device: narrow ? "mobile" : "desktop", image: "", image_mobile: "" });
    }
    return state.get(editor);
  };

  function press(editor) {
    const { device } = stateOf(editor);
    editor.querySelectorAll("[data-bn-device]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.bnDevice === device));
    });
  }

  function fit(frame) {
    const editor = editorOf(frame);
    const stage = frame.parentElement;
    const main = frame.contentDocument && frame.contentDocument.getElementById("main");
    if (!editor || !stage || !stage.clientWidth) return;
    const width = WIDTHS[stateOf(editor).device];
    const scale = Math.min(1, stage.clientWidth / width);
    stage.classList.add("is-scaled");
    frame.style.width = width + "px";
    frame.style.transform = "scale(" + scale + ")";
    // a narrow frame in a wide box sits in the middle
    frame.style.marginLeft = Math.max((stage.clientWidth - width * scale) / 2, 0) + "px";
    const height = main ? Math.ceil(main.getBoundingClientRect().height) : 0;
    if (height) {
      frame.style.height = height + "px";
      stage.style.height = Math.ceil(height * scale) + 2 + "px";
    }
  }

  // put the chosen files into the edited banner of the frame (the promos frame holds two)
  function show(frame) {
    const editor = editorOf(frame);
    const doc = frame.contentDocument;
    const box = frame.closest("[data-bn-pv]");
    if (!editor || !doc || !box || !doc.getElementById("main")) return;
    const chosen = stateOf(editor);
    const images = doc.querySelectorAll('img[data-bn-src="main"]');
    const img = images[box.dataset.slot === "promo_b" ? 1 : 0];
    if (img) {
      let picture = img.closest("picture");
      let source = picture && picture.querySelector('source[data-bn-src="phone"]');
      if (chosen.image) img.src = chosen.image;
      const phone = chosen.image_mobile || (box.hasAttribute("data-own-phone") ? "" : chosen.image);
      // a promo without a phone image yet has no <source>: add one for the chosen phone image
      if (!source && chosen.image_mobile) {
        if (!picture) {
          picture = doc.createElement("picture");
          img.replaceWith(picture);
          picture.append(img);
        }
        source = doc.createElement("source");
        source.media = "(max-width: 640px)";
        source.dataset.bnSrc = "phone";
        picture.prepend(source);
      }
      if (source && phone) source.srcset = phone;
      if (chosen.image_mobile) {
        const root = img.closest('[class*="bn-tone-"]');
        if (root) root.classList.add("bn-fm");
      }
      if (img.decode) img.decode().then(() => fit(frame), () => {});
    }
    fit(frame);
  }

  const frameOf = (editor) => editor.querySelector("iframe.bn-frame");
  const refresh = (editor) => {
    const form = editor.querySelector("#banner-form");
    if (form) form.dispatchEvent(new Event("change", { bubbles: true }));
  };

  // the preview box is observed, not the stage: the stage is replaced by every refresh
  const watched = new WeakSet();
  const resizer = window.ResizeObserver ? new ResizeObserver((entries) => {
    entries.forEach((entry) => {
      const frame = entry.target.querySelector("iframe.bn-frame");
      const stage = frame && frame.parentElement;
      // only a width change matters; the height is set by fit() itself
      if (!stage || stage.dataset.bnWidth === String(stage.clientWidth)) return;
      stage.dataset.bnWidth = String(stage.clientWidth);
      fit(frame);
    });
  }) : null;

  function init(root) {
    const scope = root instanceof Element ? root : document.body;
    const editor = editorOf(scope);
    const editors = editor ? [editor] : Array.from(scope.querySelectorAll("[data-bn-editor]"));
    editors.forEach((one) => {
      press(one);
      const frame = frameOf(one);
      if (!frame) return;
      const box = frame.closest(".bn-preview");
      if (resizer && box && !watched.has(box)) {
        watched.add(box);
        resizer.observe(box);
      }
      show(frame);
    });
  }

  // iframe load events do not bubble: listen while capturing
  document.addEventListener("load", (e) => {
    if (e.target instanceof HTMLIFrameElement && e.target.classList.contains("bn-frame")) show(e.target);
  }, true);

  document.addEventListener("click", (e) => {
    const button = e.target instanceof Element ? e.target.closest("[data-bn-device], [data-bn-lang]") : null;
    const editor = editorOf(button);
    if (!button || !editor) return;
    if (button.dataset.bnDevice) {
      stateOf(editor).device = button.dataset.bnDevice;
      press(editor);
      const frame = frameOf(editor);
      if (frame) fit(frame);
      return;
    }
    const input = editor.querySelector('input[name="pv_lang"]');
    if (!input) return;
    input.value = button.dataset.bnLang;
    button.parentElement.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    refresh(editor);
  });

  document.addEventListener("change", (e) => {
    const input = e.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "file" || !(input.name in FILES)) return;
    const editor = editorOf(input);
    const form = input.form;
    if (!editor || !form) return;
    const name = input.name;
    const flag = form.elements.namedItem(FILES[name]);
    const size = form.elements.namedItem(FILES[name] + "_size");
    const thumb = editor.querySelector(name === "image" ? "[data-bn-thumb]" : "[data-bn-phone-thumb]");
    const note = editor.querySelector('[data-bn-file-note="' + name + '"]');
    const file = input.files && input.files[0];
    let problem = "";
    if (file && !TYPES.includes(file.type)) problem = "type";
    else if (file && file.size > Number(editor.dataset.bnMaxBytes)) problem = "size";
    if (note) {
      note.textContent = problem ? note.dataset[problem] : "";
      note.hidden = !problem;
    }
    // the saved picture, to put back when the choice is cleared or refused
    if (thumb && thumb.dataset.bnSaved === undefined) thumb.dataset.bnSaved = thumb.getAttribute("src") || "";
    size.value = "";
    if (!file || problem) {
      flag.value = "";
      stateOf(editor)[name] = "";
      if (thumb) {
        thumb.setAttribute("src", thumb.dataset.bnSaved);
        thumb.hidden = !thumb.dataset.bnSaved;
      }
      return; // the form's own change event reloads the preview
    }
    flag.value = "1";
    const reader = new FileReader();
    reader.onload = () => {
      if (input.files[0] !== file) return; // another file was chosen meanwhile
      const url = String(reader.result);
      stateOf(editor)[name] = url;
      if (thumb) { thumb.src = url; thumb.hidden = false; }
      const frame = frameOf(editor);
      if (frame) show(frame);
      const probe = new Image();
      probe.onload = () => {
        if (input.files[0] !== file) return;
        size.value = probe.naturalWidth + "x" + probe.naturalHeight;
        refresh(editor);
      };
      probe.src = url;
    };
    reader.readAsDataURL(file);
  });

  document.addEventListener("htmx:beforeRequest", (e) => {
    if (e.target instanceof Element && e.target.id === "bn-preview") e.target.setAttribute("aria-busy", "true");
  });
  document.addEventListener("htmx:afterRequest", (e) => {
    if (e.target instanceof Element && e.target.id === "bn-preview") e.target.removeAttribute("aria-busy");
  });
  document.addEventListener("htmx:load", (e) => init(e.target));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document.body));
  else init(document.body);
})();
