"use strict";
/* pwa.js — makes STECH MART installable: registers the service worker and offers an "Install app" bar. */
(function () {
  if ("serviceWorker" in navigator && location.protocol.startsWith("http")) {
    window.addEventListener("load", () => navigator.serviceWorker.register("sw.js").catch(() => {}));
  }
  const KEY = "smpInstallDismissed";
  const remembered = () => { try { return localStorage.getItem(KEY) === "1"; } catch (_) { return false; } };
  const standalone = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  let deferred = null;

  function bar(text, withButton) {
    if (standalone() || remembered() || document.getElementById("install-bar")) return;
    const el = document.createElement("div");
    el.id = "install-bar"; el.className = "install-bar"; el.setAttribute("role", "region"); el.setAttribute("aria-label", "Install the app");
    el.innerHTML = `<span>${text}</span>${withButton ? '<button type="button" class="primary-button" data-install-app>Install</button>' : ""}<button type="button" class="text-button" data-install-dismiss aria-label="Not now">✕</button>`;
    document.body.appendChild(el);
  }

  window.addEventListener("beforeinstallprompt", event => { event.preventDefault(); deferred = event; bar("Install STECH MART on your phone for faster shopping.", true); });
  window.addEventListener("appinstalled", () => { document.getElementById("install-bar")?.remove(); deferred = null; });
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent) && !/crios|fxios/i.test(navigator.userAgent);
  if (ios) window.addEventListener("load", () => setTimeout(() => bar("To install: tap the Share button, then “Add to Home Screen”.", false), 4000));

  document.addEventListener("click", async event => {
    if (!event.target.closest) return;
    if (event.target.closest("[data-install-app]") && deferred) {
      deferred.prompt(); await deferred.userChoice.catch(() => {}); deferred = null;
      document.getElementById("install-bar")?.remove();
    } else if (event.target.closest("[data-install-dismiss]")) {
      try { localStorage.setItem(KEY, "1"); } catch (_) { /* fine */ }
      document.getElementById("install-bar")?.remove();
    }
  });
})();
