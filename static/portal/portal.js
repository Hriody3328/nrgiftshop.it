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

  /* ---- theme buttons and the profile popover ---- */
  document.addEventListener("click", (e) => {
    const set = e.target.closest("[data-theme-set]");
    if (set && window.nrTheme) window.nrTheme.set(set.dataset.themeSet);
    if (e.target.closest("[data-theme-toggle]") && window.nrTheme) window.nrTheme.toggle();
    document.querySelectorAll("details.p-profile[open]").forEach((d) => {
      if (!d.contains(e.target)) d.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    document.querySelectorAll("details.p-profile[open]").forEach((d) => {
      d.removeAttribute("open");
      const s = d.querySelector("summary");
      s && s.focus();
    });
  });

  /* ---- show / hide password ---- */
  const body = document.body;
  const eye = '<svg class="pi" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  document.querySelectorAll("input[type=password]").forEach((input) => {
    const wrap = document.createElement("div");
    wrap.className = "pw";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pw-toggle";
    btn.innerHTML = eye;
    btn.setAttribute("aria-label", body.dataset.labelShow || "Show password");
    btn.setAttribute("aria-pressed", "false");
    btn.addEventListener("click", () => {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-pressed", show ? "true" : "false");
      btn.setAttribute("aria-label", (show ? body.dataset.labelHide : body.dataset.labelShow) || "Password");
    });
    wrap.appendChild(btn);
  });

  /* ---- errors: tell assistive tech which input is invalid ---- */
  document.querySelectorAll(".fld.has-error").forEach((fld) => {
    const input = fld.querySelector("input, textarea, select");
    const err = fld.querySelector(".err");
    if (!input) return;
    input.setAttribute("aria-invalid", "true");
    if (err && err.id) input.setAttribute("aria-describedby", err.id);
  });

  /* ---- disable submit buttons once a form is sent (no double submit) ---- */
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
