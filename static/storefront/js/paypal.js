/* PayPal buttons (plan-006 WP6). Loaded only on the A/B done page and the pay page, after the SDK.
 * The browser sends an order number and a purpose and nothing else; the server fixes the amount.
 * It never decides the outcome: after the server's answer it shows the matching text and, where
 * the page survives, reloads so the server page shows the truth. The capture is ALWAYS our
 * endpoint (S14); the SDK is never asked to capture. No inline JS, no eval (CSP). */
(function () {
  "use strict";
  const root = document.querySelector("[data-paypal]");
  if (!root) return;
  const d = root.dataset;
  const status = root.querySelector("[data-pp-status]");
  const holder = root.querySelector("[data-pp-buttons]");
  const RELOAD_MS = 2500;
  let shown = false; // a message for the current attempt is already on screen

  function say(text, kind) {
    shown = true;
    status.textContent = text;
    status.className = "pp-status" + (kind ? " pp-" + kind : "");
  }
  function reloadSoon() {
    if (d.reload) window.setTimeout(() => window.location.reload(), RELOAD_MS);
  }
  function post(url, body) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": d.csrf, Accept: "application/json" },
      body: body === undefined ? "{}" : JSON.stringify(body),
    });
  }
  function json(res) {
    return res.json().catch(() => ({}));
  }
  function failText(res, body) {
    if (res.status === 404 && d.msgGone) return d.msgGone; // a counter sale's QR is dead
    if (res.status === 429) return d.msgLimit;
    if (res.status === 503) return d.msgUnavailable;
    if (res.status === 409) {
      if (body.code === "payment_in_progress") return d.msgBusy;
      if (body.code === "expired") return d.msgExpired;
      if (["nothing_due", "wrong_purpose", "not_payable", "attempt_closed"].includes(body.code)) return d.msgClosed;
      if (body.code === "too_many_attempts") return d.msgLimit;
    }
    return d.msgError;
  }

  function createOrder() {
    shown = false;
    status.textContent = ""; // drop the message of the previous attempt
    status.className = "pp-status";
    return post(d.createUrl, { order_number: d.order, purpose: d.purpose })
      .then((res) => json(res).then((body) => ({ res, body })))
      .then(({ res, body }) => {
        if (res.status === 201 && body.paypal_order_id) return body.paypal_order_id;
        say(failText(res, body), "error");
        if (res.status === 409) reloadSoon();
        throw new Error("create_" + res.status);
      }, () => {
        say(d.msgNetwork, "error");
        throw new Error("create_network");
      });
  }

  function onApprove(data, actions) {
    say(d.msgVerifying, "wait");
    const url = d.captureUrl.replace("__id__", encodeURIComponent(data.orderID));
    return post(url)
      .then((res) => json(res).then((body) => ({ res, body })))
      .then(({ res, body }) => {
        if (res.status === 200) {
          if (body.result === "pending") say(d.msgPending, "ok");
          else if (body.result === "review") say(d.msgReview, "ok");
          else if (body.result === "partly_paid") say(d.msgPartly, "ok");
          else say(d.msgPaid, "ok");
          holder.hidden = true;
          reloadSoon();
          return;
        }
        if (res.status === 402) {
          say(d.msgDeclined, "error");
          if (body.restart) actions.restart();
          return;
        }
        if (res.status === 409 && body.restart) {
          // RestartRequired: the order or amount changed under the attempt; start the flow again
          say(d.msgRestart, "error");
          actions.restart();
          return;
        }
        // a counter sale: the till may have captured first, so never call the QR dead here
        say(res.status === 404 && d.msgCheck ? d.msgCheck : failText(res, body), "error");
        if (res.status === 409) reloadSoon();
      }, () => {
        say(d.msgNetwork, "error"); // the capture may have run: never invite a second payment
      });
  }

  function onCancel() {
    say(d.msgCancelled, "info");
  }
  function onError() {
    if (!shown) say(d.msgError, "error");
  }

  if (!window.paypal || !window.paypal.Buttons) {
    say(d.msgSdk, "error");
    return;
  }
  window.paypal
    .Buttons({
      style: { layout: "vertical", shape: "rect", height: 48 },
      createOrder: createOrder,
      onApprove: onApprove,
      onCancel: onCancel,
      onError: onError,
    })
    .render(holder)
    .then(() => {
      if (!shown) status.textContent = "";
    })
    .catch(() => say(d.msgSdk, "error"));
})();
