/* Opening loader. Shown once per visit (a reload inside the same visit skips it). It never blocks the app: it leaves when the
   page has finished loading (after the intro has played, at least 2.2 s) and always by 5 s, even on a slow connection. */
(function () {
  const el = document.getElementById("stm");
  if (!el) return;
  let seen = false;
  try { seen = sessionStorage.getItem("stech-splash") === "1"; sessionStorage.setItem("stech-splash", "1"); } catch (_) { /* private mode: just show it */ }
  if (seen) { el.remove(); return; }
  try { const t = localStorage.getItem("smpTheme"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; } catch (_) { /* follow the device */ }
  const SPEED = 0.7;                                   // 1 = normal, 1.5 = faster, 0.7 = slower
  try { el.getAnimations({ subtree: true }).forEach(a => { a.playbackRate = SPEED; }); } catch (_) { /* older browsers: normal speed */ }
  const t0 = performance.now(); let gone = false;
  function leave() { if (gone) return; gone = true; el.classList.add("done"); setTimeout(() => el.remove(), 700); }
  function whenReady() { setTimeout(leave, Math.max(0, 2200 - (performance.now() - t0))); }
  if (document.readyState === "complete") whenReady(); else window.addEventListener("load", whenReady, { once: true });
  setTimeout(leave, 5000);
})();
