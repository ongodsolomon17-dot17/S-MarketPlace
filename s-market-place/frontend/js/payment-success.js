"use strict";
/* payment-success.js — the "payment received" pop-up with the green check animation (a transparent animated picture). */
function showPaymentSuccess(title, text) {
  document.getElementById("payment-success")?.remove();
  const quiet = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const picture = quiet ? "images/payment-success-final.png" : `images/payment-success.webp?t=${Date.now()}`;   // the ?t makes the animation start from the beginning each time
  const overlay = document.createElement("div");
  overlay.id = "payment-success";
  overlay.className = "payment-success";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-labelledby", "payment-success-title");
  overlay.innerHTML = `<div class="payment-success-card">
      <img src="${picture}" alt="" width="140" height="140">
      <h2 id="payment-success-title">${escapeHTML(title)}</h2>
      <p>${escapeHTML(text)}</p>
      <button type="button" class="primary-button" data-payment-success-close>Continue</button>
    </div>`;
  document.body.appendChild(overlay);
  overlay.querySelector("button").focus();
}

document.addEventListener("click", event => {
  if (!event.target.closest) return;
  if (event.target.closest("[data-payment-success-close]") || event.target.id === "payment-success") document.getElementById("payment-success")?.remove();
});
document.addEventListener("keydown", event => { if (event.key === "Escape") document.getElementById("payment-success")?.remove(); });
