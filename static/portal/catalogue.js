/*
 * Catalogue portal behaviour (plan-002 WP4). No inline JS; progressive: without JS every section is
 * stacked, checkboxes are always visible and the bulk bar is always shown.
 *
 * MARKUP CONTRACT (templates are built against this)
 * ---------------------------------------------------------------------------------------------
 * Select mode (product list, table and site view)
 *   [data-select-root]            wrapper of the list + bulk bar; gets class `selecting` in select mode
 *   button[data-select-toggle]    toggles select mode (aria-pressed is kept in sync); leaving it clears the selection
 *   input[type=checkbox][data-select-item]   one per product, inside `.p-sel` (label wrapper, 44 px);
 *                                 `name="ids" value="<id>"`; may use form="<bulk form id>" to submit with the bulk bar
 *   input[type=checkbox][data-select-all]    selects / clears every item inside the same root (supports indeterminate)
 *   .p-bulkbar                    inside the root; gets class `show` while >= 1 item is checked
 *   [data-select-count]           text node target: the number of checked items
 *   a[data-ids-href="<url>"]      its href becomes "<url>?ids=1,2,3" (comma list) from the selection; with no selection plain url
 *   Rows added later by htmx (Load more) are picked up (htmx:afterSwap re-syncs the state).
 *
 * Tabs (Edit | Preview, IT | EN; nestable)
 *   [data-tabs]                   tab group root
 *     .p-tabs > button[data-tab="<id>"]   tab buttons (role/aria set by JS; the first is selected unless one has aria-selected="true")
 *     [data-tab-panel="<id>"]     panels (class `p-tabpanel`); non-selected panels get the `hidden` attribute
 *   Only the direct group's buttons and panels are controlled (a nested [data-tabs] is left alone).
 *   Without JS: `.p-tabs` is hidden by CSS and all panels stay visible.
 *
 * CSS hooks (portal.css): .p-toolbar .p-seg .p-chips .p-pill(.off .warn .bad) .p-table (td.p-cell-sel .p-cell-main
 *   .p-cell-act, other td need data-label for the phone layout) .p-grid > li .p-thumb .p-bulkbar .p-tabs .p-tabpanel
 *   .p-savebar .p-edit (44 px edit link on cards) .p-section .p-edit-page .p-load .p-wide
 */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  /* ---- select mode ---- */
  function roots() { return document.querySelectorAll("[data-select-root]"); }

  function syncSelection(root) {
    const items = Array.from(root.querySelectorAll("input[data-select-item]"));
    const checked = items.filter((i) => i.checked);
    const bar = root.querySelector(".p-bulkbar");
    if (bar) bar.classList.toggle("show", checked.length > 0);
    root.querySelectorAll("[data-select-count]").forEach((el) => { el.textContent = String(checked.length); });
    root.querySelectorAll("input[data-select-all]").forEach((all) => {
      all.checked = items.length > 0 && checked.length === items.length;
      all.indeterminate = checked.length > 0 && checked.length < items.length;
    });
    const ids = checked.map((i) => i.value).join(",");
    root.querySelectorAll("a[data-ids-href]").forEach((a) => {
      const base = a.dataset.idsHref;
      a.setAttribute("href", ids ? base + (base.includes("?") ? "&" : "?") + "ids=" + ids : base);
    });
  }

  function setSelecting(root, on) {
    root.classList.toggle("selecting", on);
    root.querySelectorAll("[data-select-toggle]").forEach((b) => b.setAttribute("aria-pressed", String(on)));
    if (!on) root.querySelectorAll("input[data-select-item], input[data-select-all]").forEach((i) => { i.checked = false; });
    syncSelection(root);
  }

  document.addEventListener("click", (e) => {
    const toggle = e.target.closest("[data-select-toggle]");
    if (toggle) {
      const root = toggle.closest("[data-select-root]");
      if (root) setSelecting(root, !root.classList.contains("selecting"));
    }
  });

  document.addEventListener("change", (e) => {
    const t = e.target;
    if (!(t instanceof HTMLInputElement)) return;
    const root = t.closest("[data-select-root]");
    if (!root) return;
    if (t.matches("[data-select-all]")) {
      root.querySelectorAll("input[data-select-item]").forEach((i) => { i.checked = t.checked; });
      syncSelection(root);
    } else if (t.matches("[data-select-item]")) {
      syncSelection(root);
    }
  });

  /* ---- tabs ---- */
  function groupParts(group) {
    const own = (el) => el.closest("[data-tabs]") === group;
    return {
      buttons: Array.from(group.querySelectorAll("[data-tab]")).filter(own),
      panels: Array.from(group.querySelectorAll("[data-tab-panel]")).filter(own),
    };
  }

  function selectTab(group, id) {
    const { buttons, panels } = groupParts(group);
    buttons.forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === id)));
    panels.forEach((p) => { p.hidden = p.dataset.tabPanel !== id; });
  }

  function initTabs(scope) {
    scope.querySelectorAll("[data-tabs]").forEach((group) => {
      if (group.dataset.tabsReady) return;
      const { buttons, panels } = groupParts(group);
      if (!buttons.length) return;
      group.dataset.tabsReady = "1";
      panels.forEach((p) => p.classList.add("p-tabpanel"));
      buttons.forEach((b) => { b.setAttribute("role", "tab"); b.type = "button"; });
      const on = buttons.find((b) => b.getAttribute("aria-selected") === "true") || buttons[0];
      selectTab(group, on.dataset.tab);
    });
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tab]");
    if (!btn) return;
    const group = btn.closest("[data-tabs]");
    if (group) selectTab(group, btn.dataset.tab);
  });

  function initAll(scope) {
    initTabs(scope);
    roots().forEach(syncSelection);
  }

  /* ---- products list: "Filters" button on phones; on a wide screen the filters sit in the row and
     changing one searches at once ---- */
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-filters-toggle]");
    if (!btn) return;
    const box = document.getElementById(btn.getAttribute("aria-controls"));
    if (!box) return;
    const open = box.classList.toggle("open");
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  });
  document.addEventListener("change", (e) => {
    const select = e.target.closest(".p-toolbar select");
    if (select && select.form && window.matchMedia("(min-width: 1024px) and (hover: hover)").matches) {
      select.form.requestSubmit();
    }
  });

  document.addEventListener("htmx:afterSwap", (e) => initAll(e.target && e.target.querySelectorAll ? e.target : document));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initAll(document));
  else initAll(document);
})();
