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

  /* The bar docks the moment its natural spot reaches the line under the search box. At that instant the fixed bar sits exactly
     where the normal one was, so nothing jumps; scrolling on then fades it out, and scrolling up brings it back. */
  function update() {
    ticking = false;
    const y = window.scrollY, dy = y - last;
    const homeOn = document.getElementById("page-home")?.classList.contains("is-active");
    if (!homeOn) { last = y; return; }
    const line = (header ? header.offsetHeight : 0) + (sticky.offsetParent === null ? 0 : sticky.offsetHeight);
    const docked = slot.getBoundingClientRect().top < line - 0.5;
    const was = nav.classList.contains("is-docked");
    if (docked && !was) {
      nav.classList.add("is-docked", "is-shown");                      // starts visible, exactly in place
      shown = dy <= 0;
      if (!shown) requestAnimationFrame(() => requestAnimationFrame(() => { if (!shown) nav.classList.remove("is-shown"); }));
    } else if (!docked && was) {
      nav.classList.remove("is-docked", "is-shown"); shown = false;
    } else if (docked) {
      if (dy < -4) shown = true; else if (dy > 4) shown = false;
      nav.classList.toggle("is-shown", shown);
    }
    last = y;
  }

  window.addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(update); } }, { passive: true });
  window.addEventListener("resize", () => { measure(); update(); });
  window.addEventListener("load", () => { measure(); update(); });
  new MutationObserver(() => { measure(); update(); }).observe(document.body, { attributes: true, attributeFilter: ["class"] });   // comm-view hides the search box
  document.fonts?.ready.then(measure);
  window.homeNavMeasure = () => { measure(); update(); };

  /* Chip row: keep the chosen chip fully in view, let the mouse wheel and dragging move it sideways (desktop has no swipe). */
  const row = document.getElementById("category-chips");
  function reveal(chip) {
    if (!row || !chip) return;
    const target = chip.offsetLeft - (row.clientWidth - chip.offsetWidth) / 2;
    row.scrollTo({ left: Math.max(0, target), behavior: "smooth" });
  }
  row?.addEventListener("click", e => { const chip = e.target.closest(".chip"); if (chip) setTimeout(() => reveal(row.querySelector(".chip.is-active") || chip), 120); });
  row?.addEventListener("wheel", e => { if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && row.scrollWidth > row.clientWidth) { row.scrollLeft += e.deltaY; e.preventDefault(); } }, { passive: false });
  let dragX = null, moved = false;
  row?.addEventListener("pointerdown", e => { if (e.pointerType === "mouse" && e.button === 0) { dragX = e.clientX; moved = false; } });
  window.addEventListener("pointermove", e => { if (dragX === null) return; const d = e.clientX - dragX; if (Math.abs(d) > 4) moved = true; if (moved) { row.style.scrollBehavior = "auto"; row.scrollLeft -= e.clientX - dragX; dragX = e.clientX; } });
  window.addEventListener("pointerup", () => { dragX = null; if (row) row.style.scrollBehavior = ""; });
  row?.addEventListener("click", e => { if (moved) { e.stopPropagation(); e.preventDefault(); moved = false; } }, true);
  measure();
})();
