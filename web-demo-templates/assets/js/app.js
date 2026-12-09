/* NR Gift Shop v3 — Firenze. Shared shell (header with logo, search, footer), bag + checkout, wishlist, product card. */
(function () {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" });
  const eur = (n) => fmt.format(n);
  const byId = (id) => PRODUCTS.find((p) => p.id === Number(id));
  const LOGO = "assets/img/logo.jpg";

  /* line icons */
  const ic = (d, cls = "i") => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const I = {
    search: ic('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'),
    heart: ic('<path d="M12 20s-7-4.4-9.2-8.7C1.3 8.2 3.2 4.5 6.8 4.5c2.1 0 3.6 1.2 4.2 2.4.6-1.2 2.1-2.4 4.2-2.4 3.6 0 5.5 3.7 4 6.8C19 15.6 12 20 12 20z"/>'),
    bag: ic('<path d="M5 8h14l-1 12H6L5 8z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/>'),
    user: ic('<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>'),
    menu: ic('<path d="M4 7h16M4 12h16M4 17h16"/>'),
    close: ic('<path d="M6 6l12 12M18 6 6 18"/>'),
    plus: ic('<path d="M12 5v14M5 12h14"/>'),
    truck: ic('<path d="M3 7h11v9H3zM14 10h4l3 3v3h-7"/><circle cx="7" cy="17" r="1.6"/><circle cx="17" cy="17" r="1.6"/>'),
    gift: ic('<rect x="3" y="9" width="18" height="12" rx="1"/><path d="M3 13h18M12 9v12M12 9c-2-4-6-4-6-1.5S9 9 12 9zm0 0c2-4 6-4 6-1.5S15 9 12 9z"/>'),
    pen: ic('<path d="M4 20l4-1 11-11-3-3L5 16l-1 4z"/><path d="M14 6l3 3"/>'),
    back: ic('<path d="M4 12a8 8 0 1 0 3-6.2"/><path d="M4 4v4h4"/>'),
    pin: ic('<path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>'),
    phone: ic('<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>'),
    mail: ic('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>'),
    clock: ic('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
    leaf: ic('<path d="M5 19C5 10 11 5 20 5c0 9-5 15-14 15"/><path d="M5 19 13 11"/>'),
    star: ic('<path d="m12 4 2.4 5 5.6.7-4.1 3.8 1 5.5L12 16.4 7.1 19l1-5.5L4 9.7 9.6 9z"/>'),
    shield: ic('<path d="M12 3 5 6v5c0 5 3 8.5 7 10 4-1.5 7-5 7-10V6l-7-3z"/><path d="m9 12 2 2 4-4"/>'),
  };

  /* ---------- store ---------- */
  const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
  const save = (k, v) => localStorage.setItem(k, JSON.stringify(v));
  const S = { bag: load("nr3-bag", {}), fav: load("nr3-fav", []), wrap: load("nr3-wrap", true), note: load("nr3-note", "") };
  const persist = () => { save("nr3-bag", S.bag); save("nr3-fav", S.fav); save("nr3-wrap", S.wrap); save("nr3-note", S.note); };
  const count = () => Object.values(S.bag).reduce((a, b) => a + b, 0);
  const subtotal = () => Object.entries(S.bag).reduce((a, [id, q]) => a + (byId(id)?.price || 0) * q, 0);

  function add(id, q = 1, open = false) {
    S.bag[id] = (S.bag[id] || 0) + q; persist(); badges(); renderBag();
    const p = byId(id);
    toast(`<img src="${img(p.img, 88, 88)}" alt=""><span><b>${esc(p.name)}</b><br>aggiunto al carrello</span>`);
    if (open) openBag();
  }
  function fav(id) {
    id = Number(id);
    const i = S.fav.indexOf(id);
    i > -1 ? S.fav.splice(i, 1) : S.fav.push(id);
    persist(); badges();
    $$(`[data-fav="${id}"]`).forEach((b) => b.classList.toggle("on", S.fav.includes(id)));
    toast(i > -1 ? "Rimosso dai preferiti" : "Salvato nei preferiti");
  }

  /* ---------- product card ---------- */
  function card(p) {
    const off = p.was ? Math.round((1 - p.price / p.was) * 100) : 0;
    const flag = off ? `<span class="pc-flag sale">−${off}%</span>`
      : p.tag === "nuovo" ? `<span class="pc-flag new">Novità</span>`
      : p.tag === "top" ? `<span class="pc-flag">Più amato</span>` : "";
    return `
      <article class="pc">
        <div class="pc-media">
          <a class="${p.alt ? "" : "single"}" href="prodotto.html?id=${p.id}" aria-label="${esc(p.name)}">
            <img class="a" loading="lazy" src="${img(p.img, 480, 600)}" alt="${esc(p.name)}">
            ${p.alt ? `<img class="b" loading="lazy" src="${img(p.alt, 480, 600)}" alt="">` : ""}
          </a>
          ${flag}
          <button class="pc-fav ${S.fav.includes(p.id) ? "on" : ""}" data-fav="${p.id}" aria-label="Aggiungi ${esc(p.name)} ai preferiti">${I.heart}</button>
        </div>
        <div class="pc-body">
          <span class="pc-cat">${esc(p.cat)}</span>
          <h4><a href="prodotto.html?id=${p.id}">${esc(p.name)}</a></h4>
          <div class="pc-foot">
            <span class="price ${p.was ? "sale" : ""}">${eur(p.price)}${p.was ? `<s>${eur(p.was)}</s>` : ""}</span>
            <button class="pc-add" data-add="${p.id}" aria-label="Aggiungi ${esc(p.name)} al carrello">${I.plus}</button>
          </div>
        </div>
      </article>`;
  }

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-add]");
    if (a) { e.preventDefault(); add(Number(a.dataset.add)); return; }
    const f = e.target.closest("[data-fav]");
    if (f) { e.preventDefault(); fav(f.dataset.fav); }
  });

  /* ---------- reveal ---------- */
  const io = "IntersectionObserver" in window
    ? new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }), { rootMargin: "0px 0px -5% 0px" })
    : null;
  const observe = (root = document) => $$(".rv:not(.in)", root).forEach((el) => (io ? io.observe(el) : el.classList.add("in")));

  /* ---------- shell ---------- */
  const page = document.body.dataset.page;
  const NAV = [["index.html", "Home", "home"], ["negozio.html", "Negozio", "shop"], ["box-regalo.html?cat=Box%20Regalo", "Box Regalo", "box"], ["chi-siamo.html", "Chi siamo", "about"], ["contatti.html", "Contatti", "contact"]];

  function shell() {
    const fi = document.createElement("link");
    fi.rel = "icon"; fi.href = LOGO;
    document.head.appendChild(fi);

    document.body.insertAdjacentHTML("afterbegin", `
      <div class="topbar">Spedizione <b>gratuita</b> in tutta Italia sopra i 60 € · Confezione regalo sempre inclusa</div>
      <header class="header"><div class="wrap">
        <button class="hicon burger" id="burger" aria-label="Apri menu">${I.menu}</button>
        <a class="brand" href="index.html" aria-label="NR Gift Shop Firenze, home">
          <img src="${LOGO}" alt="Logo NR Gift Shop Firenze" width="52" height="52">
          <span><b>NR Gift Shop</b><small>Firenze</small></span>
        </a>
        <nav class="hnav" aria-label="Principale">${NAV.map(([h, t, k]) => `<a href="${h}" class="${page === k ? "on" : ""}">${t}</a>`).join("")}</nav>
        <form class="hsearch" action="negozio.html" role="search">
          ${I.search}
          <input name="q" id="sq" placeholder="Cerca un regalo…" autocomplete="off" aria-label="Cerca prodotti">
          <div class="hsres" id="sres"></div>
        </form>
        <div class="hicons">
          <a class="hicon" href="negozio.html?preferiti=1" aria-label="Preferiti">${I.heart}<span class="n" id="nFav"></span></a>
          <button class="hicon" id="openBag" aria-label="Carrello">${I.bag}<span class="n" id="nBag"></span></button>
        </div>
      </div></header>
      <div class="mmenu" id="mmenu">
        <div class="top"><a class="brand" href="index.html"><img src="${LOGO}" alt="" width="44" height="44"><span><b>NR Gift Shop</b><small>Firenze</small></span></a><button class="x" id="closeMenu" aria-label="Chiudi menu">${I.close}</button></div>
        <form action="negozio.html" class="f" style="margin:0 0 8px"><input name="q" placeholder="Cerca un regalo…" aria-label="Cerca prodotti"></form>
        <nav>${NAV.map(([h, t]) => `<a href="${h}">${t}</a>`).join("")}<a href="negozio.html?preferiti=1">Preferiti</a></nav>
      </div>`);

    document.body.insertAdjacentHTML("beforeend", `
      <footer class="footer"><div class="wrap">
        <div class="news">
          <div><h3>Idee regalo, una volta al mese</h3><p>Iscriviti e ricevi il 10% di sconto sul primo ordine.</p></div>
          <form id="newsForm"><input type="email" required placeholder="La tua email" aria-label="Email"><button>Iscriviti</button></form>
        </div>
        <div class="f-grid" style="margin-top:56px">
          <div class="f-brand"><img src="${LOGO}" alt="NR Gift Shop Firenze" loading="lazy"><p>Regali italiani scelti a mano, confezionati nel nostro negozio di Firenze e spediti in tutta Italia.</p></div>
          <div><h5>Negozio</h5><ul>${CATS.slice(0, 5).map((c) => `<li><a href="negozio.html?cat=${encodeURIComponent(c)}">${c}</a></li>`).join("")}</ul></div>
          <div><h5>Occasioni</h5><ul>${OCCASIONS.slice(0, 5).map((o) => `<li><a href="negozio.html?occ=${encodeURIComponent(o)}">${o}</a></li>`).join("")}</ul></div>
          <div><h5>Assistenza</h5><ul><li><a href="contatti.html#faq">Spedizioni</a></li><li><a href="contatti.html#faq">Resi e rimborsi</a></li><li><a href="contatti.html">Regali aziendali</a></li><li><a href="contatti.html">Contatti</a></li></ul></div>
          <div><h5>Il negozio</h5><ul><li>Via Esempio 12</li><li>50123 Firenze</li><li>Mar–Sab 10:00–19:30</li><li><a href="tel:+390550000000">+39 055 000 0000</a></li></ul></div>
        </div>
        <div class="f-legal">
          <span>© 2026 NR Gift Shop Firenze · P.IVA 00000000000</span>
          <span><a href="#">Privacy</a> · <a href="#">Cookie</a> · <a href="#">Termini di vendita</a> · <a href="paypal.html">Integrazione PayPal</a></span>
          <div class="pay">${["VISA", "Mastercard", "PayPal", "Satispay", "Contrassegno"].map((x) => `<span>${x}</span>`).join("")}</div>
        </div>
      </div></footer>
      <div class="veil" id="veil"></div>
      <aside class="drawer" id="drawer" aria-label="Carrello" aria-hidden="true">
        <div class="d-head"><h3 id="dTitle">Carrello</h3><button class="x" id="closeBag" aria-label="Chiudi">${I.close}</button></div>
        <div class="d-steps" id="dSteps"><span>1. Carrello</span><span>2. Dati e pagamento</span><span>3. Conferma</span></div>
        <div class="d-body" id="dBody"></div>
        <div class="d-foot" id="dFoot"></div>
      </aside>
      <div class="pp" id="pp" role="dialog" aria-modal="true" aria-label="PayPal (simulazione)" aria-hidden="true">
        <div class="pp-win">
          <div class="pp-bar"><span>🔒 sandbox.paypal.com</span><span class="pp-demo">Demo</span></div>
          <div class="pp-body" id="ppBody"></div>
        </div>
        <aside class="pp-dev">
          <h4>Dietro le quinte <small>per lo sviluppatore</small></h4>
          <ol id="ppLog"></ol>
          <a href="paypal.html" target="_blank" rel="noopener">Piano di integrazione completo →</a>
        </aside>
      </div>
      <div class="toast" id="toast" role="status" aria-live="polite"></div>
      <div class="cookie" id="cookie" role="dialog" aria-label="Cookie">
        <b>Cookie</b>
        Usiamo cookie tecnici e, con il tuo consenso, cookie di analisi per migliorare il negozio.
        <div class="row"><button class="btn btn-line" data-ck="0">Rifiuta</button><button class="btn btn-dark" data-ck="1">Accetta</button></div>
      </div>`);

    // live search dropdown
    const sq = $("#sq"), sres = $("#sres");
    sq.oninput = () => {
      const q = sq.value.trim().toLowerCase();
      if (q.length < 2) { sres.classList.remove("open"); return; }
      const r = PRODUCTS.filter((p) => (p.name + " " + p.cat + " " + p.desc).toLowerCase().includes(q)).slice(0, 5);
      sres.innerHTML = r.length
        ? r.map((p) => `<a href="prodotto.html?id=${p.id}"><img src="${img(p.img, 88, 88)}" alt=""><span>${esc(p.name)}<small>${eur(p.price)}</small></span></a>`).join("")
        : `<div class="none">Nessun risultato per “${esc(sq.value)}”</div>`;
      sres.classList.add("open");
    };
    document.addEventListener("click", (e) => { if (!e.target.closest(".hsearch")) sres.classList.remove("open"); });

    $("#burger").onclick = () => $("#mmenu").classList.add("open");
    $("#closeMenu").onclick = () => $("#mmenu").classList.remove("open");

    $("#openBag").onclick = openBag;
    $("#closeBag").onclick = closeBag;
    $("#veil").onclick = closeBag;
    addEventListener("keydown", (e) => { if (e.key === "Escape") { closeBag(); sres.classList.remove("open"); $("#mmenu").classList.remove("open"); } });

    $("#newsForm").onsubmit = (e) => { e.preventDefault(); e.target.reset(); toast("Grazie! Il tuo codice sconto: <b>&nbsp;CIAO10</b>"); };

    const ck = $("#cookie");
    if (localStorage.getItem("nr3-cookie") === null) ck.classList.add("show");
    ck.onclick = (e) => { const b = e.target.closest("[data-ck]"); if (b) { localStorage.setItem("nr3-cookie", b.dataset.ck); ck.classList.remove("show"); } };

    badges();
  }

  function badges() {
    const nb = $("#nBag"), nf = $("#nFav");
    if (nb) { nb.textContent = count(); nb.classList.toggle("has", count() > 0); }
    if (nf) { nf.textContent = S.fav.length; nf.classList.toggle("has", S.fav.length > 0); }
  }

  let tt;
  function toast(html) {
    const t = $("#toast"); if (!t) return;
    t.innerHTML = html; t.classList.add("show");
    clearTimeout(tt); tt = setTimeout(() => t.classList.remove("show"), 2600);
  }

  /* ---------- bag & checkout ---------- */
  let step = 1, order = null;
  const co = { name: "", email: "", phone: "", addr: "", cap: "", city: "Firenze", ship: "standard", pay: "carta", err: "", bad: [] };

  function openBag() {
    if (step === 3) step = 1;
    renderBag();
    $("#drawer").classList.add("open"); $("#drawer").setAttribute("aria-hidden", "false");
    $("#veil").classList.add("open"); document.body.style.overflow = "hidden";
  }
  function closeBag() {
    $("#drawer")?.classList.remove("open"); $("#drawer")?.setAttribute("aria-hidden", "true");
    $("#veil")?.classList.remove("open"); document.body.style.overflow = "";
  }
  function totals() {
    const sub = subtotal();
    let ship = SHIPPING[co.ship].fee;
    if (co.ship === "standard" && sub >= FREE_SHIP) ship = 0;
    const payFee = PAYMENTS[co.pay][1];
    return { sub, ship, payFee, total: sub + ship + payFee };
  }

  function renderBag() {
    const body = $("#dBody"), foot = $("#dFoot");
    if (!body) return;
    $$("#dSteps span").forEach((s, i) => s.classList.toggle("on", i + 1 === step));
    const items = Object.entries(S.bag).filter(([, q]) => q > 0);

    if (step === 3 && order) {
      $("#dTitle").textContent = "Grazie!";
      body.innerHTML = `<div class="done"><div class="tick">✓</div><h3>Ordine confermato</h3>
        <p>Stiamo preparando il tuo regalo. Riceverai una email di conferma a <b>${esc(order.email)}</b>.</p>
        <div class="kv">
          <div><span>Numero ordine</span>${order.id}</div><div><span>Totale</span>${eur(order.total)}</div>
          <div><span>Spedizione</span>${esc(order.ship)}</div><div><span>Pagamento</span>${esc(order.pay)}</div>
          ${order.pp ? `<div><span>ID ordine PayPal</span><code>${order.pp.orderId}</code></div><div><span>ID transazione</span><code>${order.pp.captureId}</code></div>` : ""}
        </div></div>`;
      foot.innerHTML = `<button class="btn btn-dark btn-block" id="again">Continua lo shopping</button>`;
      $("#again").onclick = () => { step = 1; closeBag(); renderBag(); };
      return;
    }

    if (!items.length) {
      step = 1;
      $("#dTitle").textContent = "Carrello";
      body.innerHTML = `<div class="empty"><h3>Il carrello è vuoto</h3><p>Scopri le nostre idee regalo.</p><a class="btn btn-red" href="negozio.html">Vai al negozio</a></div>`;
      foot.innerHTML = ""; foot.style.display = "none"; return;
    }
    foot.style.display = "";

    if (step === 2) return renderCheckout(body, foot);

    $("#dTitle").textContent = `Carrello (${count()})`;
    const sub = subtotal(), left = Math.max(0, FREE_SHIP - sub);
    body.innerHTML = `
      <div class="freebar">${left ? `Ancora <b>${eur(left)}</b> per la spedizione gratuita` : `<b>Spedizione gratuita</b> sbloccata`}
        <div class="bar"><i style="width:${Math.min(100, (sub / FREE_SHIP) * 100)}%"></i></div></div>
      ${items.map(([id, q]) => { const p = byId(id); return `
        <div class="li"><img src="${img(p.img, 150, 180)}" alt="">
          <div><h4>${esc(p.name)}</h4><div class="cat2">${esc(p.cat)}</div>
            <div class="qty"><button data-q="-1" data-id="${id}" aria-label="Diminuisci">−</button><span>${q}</span><button data-q="1" data-id="${id}" aria-label="Aumenta">+</button></div></div>
          <div><span class="price">${eur(p.price * q)}</span><button class="rm" data-rm="${id}">Rimuovi</button></div>
        </div>`; }).join("")}
      <label class="opt"><input type="checkbox" id="wrapChk" ${S.wrap ? "checked" : ""}><span><b>Confezione regalo</b><small>Carta, nastro e biglietto — gratuita</small></span></label>
      <div class="f"><label for="noteTxt">Messaggio sul biglietto (facoltativo)</label>
        <textarea id="noteTxt" maxlength="200" placeholder="Tanti auguri, Giulia!">${esc(S.note)}</textarea></div>`;
    foot.innerHTML = `
      <div class="sum"><span>Subtotale</span><span>${eur(sub)}</span></div>
      <div class="sum muted"><span>Spedizione</span><span>al passo successivo</span></div>
      <button class="btn btn-red btn-block" id="toCo" style="margin-top:14px">Procedi all'acquisto</button>`;

    body.onclick = (e) => {
      const q = e.target.closest("[data-q]"), r = e.target.closest("[data-rm]");
      if (q) { const id = q.dataset.id; S.bag[id] += Number(q.dataset.q); if (S.bag[id] <= 0) delete S.bag[id]; }
      else if (r) delete S.bag[r.dataset.rm];
      else return;
      persist(); badges(); renderBag();
    };
    $("#wrapChk").onchange = (e) => { S.wrap = e.target.checked; persist(); };
    $("#noteTxt").oninput = (e) => { S.note = e.target.value; persist(); };
    $("#toCo").onclick = () => { step = 2; renderBag(); $("#dBody").scrollTop = 0; };
  }

  function renderCheckout(body, foot) {
    $("#dTitle").textContent = "Checkout";
    const t = totals();
    const bad = (k) => (co.bad.includes(k) ? "err" : "");
    body.innerHTML = `
      <button class="link" id="back" style="margin-top:14px">← Torna al carrello</button>
      <div class="f ${bad("name")}"><label for="coName">Nome e cognome *</label><input id="coName" value="${esc(co.name)}" autocomplete="name"></div>
      <div class="frow">
        <div class="f ${bad("email")}"><label for="coEmail">Email *</label><input id="coEmail" type="email" value="${esc(co.email)}" autocomplete="email"></div>
        <div class="f ${bad("phone")}"><label for="coPhone">Cellulare *</label><input id="coPhone" value="${esc(co.phone)}" placeholder="+39 3xx xxx xxxx" inputmode="tel" autocomplete="tel"></div>
      </div>
      ${co.ship === "pickup" ? "" : `
      <div class="f ${bad("addr")}"><label for="coAddr">Indirizzo *</label><input id="coAddr" value="${esc(co.addr)}" placeholder="Via e numero civico" autocomplete="street-address"></div>
      <div class="frow">
        <div class="f ${bad("cap")}"><label for="coCap">CAP *</label><input id="coCap" value="${esc(co.cap)}" maxlength="5" inputmode="numeric" autocomplete="postal-code"></div>
        <div class="f"><label for="coCity">Città</label><input id="coCity" value="${esc(co.city)}" autocomplete="address-level2"></div>
      </div>`}
      <div class="f"><label>Spedizione</label><div class="choice">${Object.entries(SHIPPING).map(([k, s]) => {
        const fee = k === "standard" && t.sub >= FREE_SHIP ? 0 : s.fee;
        return `<label class="${co.ship === k ? "on" : ""}" data-ship="${k}"><span>${s.label}<small>${s.note}</small></span><span>${fee ? eur(fee) : "Gratis"}</span></label>`; }).join("")}</div></div>
      <div class="f"><label>Pagamento</label><div class="choice">${Object.entries(PAYMENTS).map(([k, [l, fee]]) =>
        `<label class="${co.pay === k ? "on" : ""}" data-pay="${k}"><span>${l}</span><span>${fee ? "+ " + eur(fee) : ""}</span></label>`).join("")}</div></div>
      ${co.err ? `<p class="ferr">${esc(co.err)}</p>` : ""}`;
    foot.innerHTML = `
      <div class="sum"><span>Subtotale</span><span>${eur(t.sub)}</span></div>
      <div class="sum"><span>Spedizione</span><span>${t.ship ? eur(t.ship) : "Gratis"}</span></div>
      ${t.payFee ? `<div class="sum"><span>Contrassegno</span><span>${eur(t.payFee)}</span></div>` : ""}
      <div class="sum tot"><span>Totale (IVA inclusa)</span><span>${eur(t.total)}</span></div>
      ${co.pay === "paypal" ? `
      <div class="pp-wrap">
        <button class="pp-btn" id="ppPay" aria-label="Paga con PayPal"><span class="pp-word"><i>Pay</i><i>Pal</i></span></button>
        <button class="pp-btn alt" id="ppLater" aria-label="Paga in 3 rate con PayPal">Paga in 3 rate · ${eur(t.total / 3)} al mese</button>
        <p class="pp-note">Si apre la finestra sicura di PayPal: non vediamo mai i tuoi dati di pagamento. <a href="paypal.html" target="_blank" rel="noopener">Come funziona →</a></p>
      </div>` : `<button class="btn btn-red btn-block" id="pay" style="margin-top:14px">Conferma ordine</button>`}`;

    const v = (id) => $("#" + id)?.value.trim() ?? "";
    const sync = () => { co.name = v("coName"); co.email = v("coEmail"); co.phone = v("coPhone"); if ($("#coAddr")) { co.addr = v("coAddr"); co.cap = v("coCap"); co.city = v("coCity"); } };
    $("#back").onclick = () => { sync(); step = 1; renderBag(); };
    $$("[data-ship]", body).forEach((l) => (l.onclick = () => { sync(); co.ship = l.dataset.ship; renderBag(); }));
    $$("[data-pay]", body).forEach((l) => (l.onclick = () => { sync(); co.pay = l.dataset.pay; renderBag(); }));
    const validate = () => {
      sync();
      const b = [];
      if (!co.name) b.push("name");
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(co.email)) b.push("email");
      if (!/^(\+?39)?3\d{8,9}$/.test(co.phone.replace(/[\s.-]/g, ""))) b.push("phone");
      if (co.ship !== "pickup") { if (!co.addr) b.push("addr"); if (!/^\d{5}$/.test(co.cap)) b.push("cap"); }
      co.bad = b;
      if (b.length) {
        co.err = b.includes("phone") && b.length === 1 ? "Inserisci un numero di cellulare italiano valido (es. 333 123 4567)."
          : b.includes("cap") && b.length === 1 ? "Il CAP deve avere 5 cifre." : "Controlla i campi evidenziati.";
        renderBag(); return false;
      }
      co.err = ""; co.bad = [];
      $$("#dBody .f.err").forEach((f) => f.classList.remove("err"));
      const msg = $("#dBody .ferr"); if (msg) msg.hidden = true;
      return true;
    };
    if ($("#pay")) $("#pay").onclick = () => { if (validate()) finish(t); };
    if ($("#ppPay")) $("#ppPay").onclick = () => { if (validate()) paypalFlow(t, false); };
    if ($("#ppLater")) $("#ppLater").onclick = () => { if (validate()) paypalFlow(t, true); };
  }

  function finish(t, pp) {
    order = { id: "NR-" + new Date().getFullYear() + "-" + Math.floor(10000 + Math.random() * 90000), email: co.email, total: t.total,
      ship: SHIPPING[co.ship].label, pay: pp ? (pp.later ? "PayPal · 3 rate" : "PayPal") : PAYMENTS[co.pay][0], pp };
    S.bag = {}; S.note = ""; co.err = ""; co.bad = []; persist(); badges();
    step = 3; renderBag();
  }

  /* ---------- PayPal: simulated sandbox flow (mockup only) ----------
     Real integration: the PayPal JS SDK renders the buttons; createOrder calls our server
     (POST /api/paypal/orders/), PayPal opens its own popup, onApprove calls our server
     (POST /api/paypal/orders/<id>/capture/). See paypal.html for the full plan. */
  const ppId = () => Array.from({ length: 17 }, () => "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"[Math.floor(Math.random() * 33)]).join("");
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  async function paypalFlow(t, later) {
    const box = $("#pp"), body = $("#ppBody"), log = $("#ppLog");
    const L = (who, txt, cls = "") => { log.insertAdjacentHTML("beforeend", `<li class="${cls}"><b>${who}</b>${txt}</li>`); log.scrollTop = log.scrollHeight; };
    const orderId = ppId();
    log.innerHTML = ""; box.classList.add("open"); box.setAttribute("aria-hidden", "false");
    body.innerHTML = `<div class="pp-wait"><span class="pp-spin"></span>Connessione sicura a PayPal…</div>`;

    L("Browser", `Clic sul pulsante PayPal → <code>createOrder()</code>`);
    await wait(500);
    L("Sito → Server", `<code>POST /api/paypal/orders/</code> con il carrello (il totale lo ricalcola il server)`);
    await wait(500);
    L("Server → PayPal", `<code>POST /v2/checkout/orders</code> · intent CAPTURE · ${eur(t.total)}`);
    await wait(600);
    L("PayPal", `Ordine creato: <code>${orderId}</code> · stato <code>CREATED</code>`, "ok");
    L("Browser", `PayPal apre la sua finestra di approvazione`);

    const rate = eur(t.total / 3);
    body.innerHTML = `
      <div class="pp-head"><span class="pp-word sm"><i>Pay</i><i>Pal</i></span><span class="pp-amt">${eur(t.total)}</span></div>
      <p class="pp-merchant">Pagamento a <b>NR Gift Shop Firenze</b></p>
      <div class="pp-acc"><span class="pp-av">G</span><div><b>Account di prova (sandbox)</b><small>buyer-sandbox@example.com</small></div></div>
      ${later ? `<div class="pp-later"><b>Paga in 3 rate senza interessi</b><span>3 × ${rate} · la prima oggi, poi ogni mese</span></div>` : ""}
      <div class="pp-src">
        <label><input type="radio" name="ppsrc" checked> Saldo PayPal</label>
        <label><input type="radio" name="ppsrc"> Visa •••• 4242</label>
      </div>
      <p class="pp-ship">Spedizione a: ${co.ship === "pickup" ? "Ritiro in negozio" : esc(co.addr + ", " + co.cap + " " + co.city)}</p>
      <button class="pp-go" id="ppApprove">${later ? "Accetta e paga la prima rata" : "Paga ora"}</button>
      <button class="pp-cancel" id="ppCancel">Annulla e torna a NR Gift Shop</button>
      <p class="pp-fine">Finestra simulata per la demo: nessun pagamento reale, nessun dato richiesto.</p>`;

    const close = () => { box.classList.remove("open"); box.setAttribute("aria-hidden", "true"); };
    $("#ppCancel").onclick = async () => {
      L("Browser", `<code>onCancel()</code> · il cliente ha chiuso PayPal`, "warn");
      L("Server", `Nessuna cattura: l'ordine PayPal non viene addebitato`, "warn");
      await wait(900); close();
      co.err = "Pagamento PayPal annullato. Non ti è stato addebitato nulla: puoi riprovare o scegliere un altro metodo.";
      renderBag();
    };
    $("#ppApprove").onclick = async () => {
      body.innerHTML = `<div class="pp-wait"><span class="pp-spin"></span>Stiamo completando il pagamento…</div>`;
      L("PayPal", `Il cliente approva → stato <code>APPROVED</code>`, "ok");
      L("Browser", `<code>onApprove({ orderID: "${orderId}" })</code>`);
      await wait(500);
      L("Sito → Server", `<code>POST /api/paypal/orders/${orderId}/capture/</code>`);
      await wait(600);
      const captureId = ppId();
      L("Server → PayPal", `<code>POST /v2/checkout/orders/${orderId}/capture</code>`);
      await wait(500);
      L("PayPal", `Cattura <code>${captureId}</code> · stato <code>COMPLETED</code>`, "ok");
      L("Server", `Segna l'ordine come <b>pagato</b>, aggiorna il magazzino, invia l'email di conferma`, "ok");
      L("PayPal → Server", `Webhook <code>PAYMENT.CAPTURE.COMPLETED</code> (conferma di sicurezza)`, "ok");
      body.innerHTML = `<div class="pp-wait done"><span class="pp-ok">✓</span>Pagamento completato</div>`;
      await wait(1500); close();
      finish(t, { orderId, captureId, later });
    };
  }

  window.NR = { card, add, fav, S, eur, esc, byId, observe, toast, openBag, I, LOGO };

  shell();
  renderBag();
  observe();
})();
