/* Home screen bars. The search box (and photo search) stays stuck at the top once you scroll past it. The row of buttons
   (For you, Hot, Communities, Shops, categories) and the refresh button hide while you scroll down and glide back in under the
   search box as soon as you scroll up. Near the top of the page everything simply sits in its normal place. */
(function () {
  const sticky = document.getElementById("home-sticky"), slot = document.getElementById("nav-slot"), nav = document.getElementById("glass-nav"), header = document.querySelector(".site-header");
  if (!sticky || !slot || !nav) return;
  const root = document.documentElement.style;
  let last = window.scrollY, shown = false, ticking = false;

  function measure() {
    const pr = (document.getElementById("page-home") || slot.parentElement).getBoundingClientRect();
    if (pr.width) { root.setProperty("--edge-l", `${Math.max(0, pr.left)}px`); root.setProperty("--edge-r", `${Math.max(0, document.documentElement.clientWidth - pr.right)}px`); }
    root.setProperty("--hdr-h", `${header ? header.offsetHeight : 0}px`);
    root.setProperty("--srch-h", sticky.offsetParent === null ? "0px" : `${sticky.offsetHeight}px`);
    slot.style.minHeight = `${nav.offsetHeight}px`;               // keeps the space when the bar floats, so the page never jumps
  }

  function update() {
    ticking = false;
    const y = window.scrollY, dy = y - last;
    const homeOn = document.getElementById("page-home")?.classList.contains("is-active");
    if (!homeOn) { last = y; return; }
    const hdr = header ? header.offsetHeight : 0, srch = sticky.offsetParent === null ? 0 : sticky.offsetHeight;
    const docked = slot.getBoundingClientRect().bottom < hdr + srch + 4;       // the bar has scrolled away behind the search box
    nav.classList.toggle("is-docked", docked);
    if (!docked) { shown = false; nav.classList.remove("is-shown"); last = y; return; }
    if (dy < -4) shown = true; else if (dy > 4) shown = false;
    nav.classList.toggle("is-shown", shown);
    last = y;
  }

  window.addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(update); } }, { passive: true });
  window.addEventListener("resize", () => { measure(); update(); });
  window.addEventListener("load", () => { measure(); update(); });
  new MutationObserver(() => { measure(); update(); }).observe(document.body, { attributes: true, attributeFilter: ["class"] });   // comm-view hides the search box
  document.fonts?.ready.then(measure);
  measure();
})();
