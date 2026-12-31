/* Splash: shown once per visit (a reload inside the same visit skips it). It never blocks the app: it leaves when the page has
   finished loading (after the check has drawn, at least 1.5 s), and always by 4.5 s even on a slow connection. */
(function () {
  const el = document.getElementById("splash");
  if (!el) return;
  let seen = false;
  try { seen = sessionStorage.getItem("stech-splash") === "1"; sessionStorage.setItem("stech-splash", "1"); } catch (_) { /* private mode: just show it */ }
  if (seen) { el.remove(); return; }
  const t0 = performance.now(); let gone = false;
  function leave() {
    if (gone) return; gone = true;
    el.classList.add("is-done");
    setTimeout(() => el.remove(), 700);
  }
  function whenReady() { setTimeout(leave, Math.max(0, 1500 - (performance.now() - t0))); }
  if (document.readyState === "complete") whenReady(); else window.addEventListener("load", whenReady, { once: true });
  setTimeout(leave, 4500);
})();
