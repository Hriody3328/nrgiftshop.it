/* Product page: the server renders the chosen variant; this swaps it without a reload.
   Data: <script type="application/json" id="pdp-variants"> (price/compare/pct/state/label/image
   text built by the server, no SKU, no stock numbers beyond the "low" label).
   Without JS the chips are ?v= links and everything above still works. */
(function () {
  "use strict";
  var dataEl = document.getElementById("pdp-variants");
  if (!dataEl) return;
  var list = JSON.parse(dataEl.textContent || "[]");
  var byId = {};
  list.forEach(function (v) { byId[v.id] = v; });

  var input = document.querySelector("[data-variant-input]");
  var priceEl = document.querySelector("[data-price]");
  var compareEl = document.querySelector("[data-compare]");
  var badgeEl = document.querySelector("[data-badge]");
  var stateEl = document.querySelector("[data-state]");
  var noteEl = document.querySelector("[data-offer-note]");
  var fromEl = document.querySelector("[data-from]");
  var addBtn = document.querySelector("[data-add-btn]");
  var chips = Array.prototype.slice.call(document.querySelectorAll("[data-chip]"));
  var strip = document.querySelector("[data-strip]");
  var thumbs = Array.prototype.slice.call(document.querySelectorAll("[data-thumb]"));
  var cartOn = !!addBtn && !document.querySelector(".pdp-fs[disabled]");
  var current = input ? parseInt(input.value, 10) : null;

  // Small screens: a bar with the price and the button while the real button is off screen.
  var bar = document.querySelector("[data-buybar]");
  var barPrice = document.querySelector("[data-bar-price]");
  var addSeen = true;
  function syncBar() { if (bar) bar.hidden = addSeen || !addBtn || addBtn.disabled; }
  if (bar && addBtn && "IntersectionObserver" in window) {
    new IntersectionObserver(function (entries) {
      addSeen = entries[entries.length - 1].isIntersecting;
      syncBar();
    }).observe(addBtn);
  }

  function key(pos) { return pos === 1 ? "v1" : "v2"; }

  // Same rule as the server: keep the other option's value if that variant exists, else the
  // first in-stock variant with this value, else the first one.
  function targetFor(pos, valueId) {
    var sel = byId[current];
    var k = key(pos), o = key(pos === 1 ? 2 : 1);
    var pool = list.filter(function (v) { return v[k] === valueId; });
    if (!pool.length) return current;
    var keep = pool.filter(function (v) { return v[o] === sel[o]; })[0];
    var inStock = pool.filter(function (v) { return !v.out; })[0];
    return (keep || inStock || pool[0]).id;
  }

  function showSlide(i, smooth) {
    if (!strip || i == null || !strip.children[i]) return;
    strip.scrollTo({ left: strip.children[i].offsetLeft - strip.offsetLeft, behavior: smooth ? "smooth" : "auto" });
    markThumb(i);
  }
  function markThumb(i) {
    thumbs.forEach(function (t) { t.classList.toggle("on", parseInt(t.dataset.thumb, 10) === i); });
  }

  function select(id) {
    var v = byId[id];
    if (!v) return;
    current = id;
    if (input) input.value = String(id);
    if (priceEl) priceEl.textContent = v.price;
    if (barPrice) barPrice.textContent = v.price;
    if (fromEl) { fromEl.hidden = true; }
    if (compareEl) { compareEl.textContent = v.compare; compareEl.hidden = !v.compare; }
    if (badgeEl) {
      badgeEl.textContent = "\u2212" + v.pct + "%"; badgeEl.hidden = !v.pct;
      badgeEl.classList.toggle("offer", !!v.offer);
    }
    if (noteEl) { noteEl.textContent = v.note || ""; noteEl.hidden = !v.note; }
    if (stateEl) { stateEl.textContent = v.label; stateEl.setAttribute("data-state", v.state); }
    if (addBtn) addBtn.disabled = !cartOn || v.out;
    syncBar();
    chips.forEach(function (c) {
      var pos = parseInt(c.dataset.pos, 10), val = parseInt(c.dataset.value, 10);
      var on = v[key(pos)] === val;
      c.classList.toggle("on", on);
      if (on) c.setAttribute("aria-current", "true"); else c.removeAttribute("aria-current");
      c.setAttribute("href", "?v=" + targetFor(pos, val));
    });
    if (v.image != null) showSlide(v.image, true);
    var url = new URL(window.location.href);
    url.searchParams.set("v", String(id));
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }

  chips.forEach(function (c) {
    c.addEventListener("click", function (e) {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault();
      select(targetFor(parseInt(c.dataset.pos, 10), parseInt(c.dataset.value, 10)));
    });
  });

  thumbs.forEach(function (t) {
    t.addEventListener("click", function (e) {
      e.preventDefault();
      showSlide(parseInt(t.dataset.thumb, 10), true);
    });
  });
  if (strip && thumbs.length) {
    var ticking = false;
    strip.addEventListener("scroll", function () {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(function () {
        ticking = false;
        var w = strip.clientWidth || 1;
        markThumb(Math.round(strip.scrollLeft / w));
      });
    }, { passive: true });
  }
  var gallery = document.querySelector("[data-gallery]");
  if (gallery) showSlide(parseInt(gallery.dataset.start, 10) || 0, false);

  // quantity stepper (1..20) and the card message counter
  var qty = document.getElementById("pdp-qty");
  document.querySelectorAll("[data-qty-step]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (!qty) return;
      var n = (parseInt(qty.value, 10) || 1) + parseInt(b.dataset.qtyStep, 10);
      qty.value = String(Math.max(1, Math.min(20, n)));
    });
  });
  var note = document.getElementById("pdp-note");
  var count = document.querySelector("[data-note-count]");
  if (note && count) {
    var upd = function () { count.textContent = note.value.length + "/200"; };
    note.addEventListener("input", upd);
    upd();
  }
})();
