/* The money page of an order and the same panel in the order page's dialog: a chip fills the box beside it
   ("All €x", ready reasons) and the PayPal refund's reason sets how much "All" is. Nothing is sent here:
   the owner still taps the button of the form. Delegated events, so it works on the plain money page and
   after the panel is swapped into the dialog; without scripts the chips stay hidden. CSP-safe. */
(function () {
  "use strict";

  function mark(field) {
    const input = field.querySelector("input");
    field.querySelectorAll("[data-pm-fill]").forEach((chip) => {
      const on = input.value !== "" && input.value === chip.dataset.pmFill;
      chip.classList.toggle("is-on", on);
      chip.setAttribute("aria-pressed", String(on));
    });
  }
  function init(root) {
    const scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll("[data-pm-fill]").forEach((chip) => { chip.hidden = false; });
    scope.querySelectorAll("[data-pm-fld]").forEach(mark);
  }

  document.addEventListener("click", (e) => {
    const chip = e.target instanceof Element ? e.target.closest("[data-pm-fill]") : null;
    const field = chip && chip.closest("[data-pm-fld]");
    if (!field) return;
    const input = field.querySelector("input");
    input.value = chip.dataset.pmFill;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  document.addEventListener("input", (e) => {
    const field = e.target instanceof Element ? e.target.closest("[data-pm-fld]") : null;
    if (field) mark(field);
  });
  document.addEventListener("change", (e) => {
    const select = e.target instanceof Element ? e.target.closest("select[data-pm-limit]") : null;
    const chip = select && select.form.querySelector("[data-pm-full]");
    if (!chip) return;
    const option = select.selectedOptions[0];
    const field = chip.closest("[data-pm-fld]");
    const input = field.querySelector("input");
    const filled = input.value === chip.dataset.pmFill;  // "All" was tapped: it follows the new limit
    chip.dataset.pmFill = option.dataset.limit;
    chip.querySelector("b").textContent = option.dataset.limitText;
    if (filled) input.value = option.dataset.limit;
    mark(field);
  });

  document.addEventListener("htmx:load", (e) => init(e.target));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init(document));
  else init(document);
})();
