"use strict";
/* ============================================================================
   settings-hub.js — Settings for traders as grouped cards with one row per setting.
   Layout only: every existing section (same ids, forms and handlers) stays in the page.
   A row opens its section on its own screen; the back arrow returns to the cards.
   Row names are read from each section's own heading, so nothing is renamed.
   Sections nobody mapped land in "More settings", so none can go missing.
   ============================================================================ */
(function () {
  const root = document.getElementById("settings-content");
  if (!root) return;

  const ICONS = {
    account: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>',
    display: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    shop: '<path d="M4 9l1.5-5h13L20 9M4 9v11h16V9M10 20v-5h4v5"/>',
    security: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    bell: '<path d="M6 16V11a6 6 0 0112 0v5l2 2H4zM10 21h4"/>',
    truck: '<path d="M2 6h11v10H2zM13 9h5l3 3v4h-8M6 19a2 2 0 100-4 2 2 0 000 4zM17 19a2 2 0 100-4 2 2 0 000 4z"/>',
    brief: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V4h6v3M3 13h18"/>',
    more: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
    out: '<path d="M9 4H5v16h4M16 8l4 4-4 4M20 12H9"/>',
    back: '<path d="M15 5l-7 7 7 7"/>',
    tool: '<path d="M3 12l9-9 9 9M5 10v10h14V10"/>'
  };
  const icon = name => `<svg class="sh-ic" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;

  /* group → [selector of an existing section]; the row name is that section's own heading */
  const GROUPS = [
    { key: "account", title: "Account", icon: "account", items: ["#standing-settings"] },
    { key: "display", title: "Display", icon: "display", items: [".theme-preferences"] },
    { key: "shop", title: "Profile & Shop", icon: "shop", items: ["#profile-edit-form", "#banner-section", "#payout-form", "#cb-card"] },
    { key: "security", title: "Security", icon: "security", items: ["#pin-section", "#mfa-settings", "#password-form", "#security-section", "#devices-settings"] },
    { key: "notify", title: "Notifications", icon: "bell", items: ["#notify-settings"] },
    { key: "delivery", title: "Delivery & Location", icon: "truck", items: ["#delivery-mode-settings", "#sponsor-settings", "#pickup-settings", "#address-settings"] },
    { key: "business", title: "Business Presence", icon: "brief", items: ["#links-settings", "#schat-section"] }
  ];

  let openEl = null, signature = "", building = false;

  const isTrader = () => typeof currentUser !== "undefined" && currentUser && currentUser.role === "trader";
  const esc = value => (typeof escapeHTML === "function" ? escapeHTML(value) : String(value));

  function sections() {
    return [...root.children].filter(el => el.matches("section, form") && !el.classList.contains("sh-hub"));
  }
  function headingOf(el) {
    const h = el.querySelector("h2, h3");
    if (!h) return "";
    const copy = h.cloneNode(true);
    copy.querySelectorAll(".rec-badge, .fold-toggle, small, em").forEach(n => n.remove());
    return copy.textContent.replace(/[▾▴]/g, "").trim();
  }
  function statusOf(el) {
    if (el.matches(".theme-preferences")) {
      const chosen = el.querySelector("input[data-theme-choice]:checked");
      return chosen ? (chosen.value === "light" ? "Light" : "Dark") : "";
    }
    return "";
  }
  function recommended(el) {
    const badge = el.querySelector(".rec-badge");
    return badge && !badge.hidden ? badge.textContent.trim() : "";
  }

  function rowHTML(el, id, extra = "") {
    const title = headingOf(el); if (!title) return "";
    const value = statusOf(el), tag = recommended(el);
    return `<button class="sh-row" type="button" data-sh-open="${id}">
      <span class="sh-row-text">${esc(title)}${extra}</span>
      ${value ? `<span class="sh-value">${esc(value)}</span>` : ""}${tag ? `<span class="sh-tag">${esc(tag)}</span>` : ""}
      <span class="sh-chev" aria-hidden="true"></span></button>`;
  }

  function buildHub() {
    const secs = sections();
    const placed = new Set(), user = currentUser;
    let n = 0;
    const idFor = el => { if (!el.dataset.shId) el.dataset.shId = "s" + (++n) + "-" + (el.id || "x"); return el.dataset.shId; };
    secs.forEach(el => { delete el.dataset.shId; });
    n = 0;
    const cards = [];
    GROUPS.forEach(group => {
      const rows = [];
      group.items.forEach(sel => {
        const el = secs.find(s => s.matches(sel));
        if (!el || placed.has(el)) return;
        placed.add(el);
        const id = idFor(el);
        if (group.key === "account") {
          const initials = ((user.first_name || "")[0] || "") + ((user.last_name || "")[0] || "");
          const avatar = user.profile_picture ? `<img class="sh-avatar" src="${esc(user.profile_picture)}" alt="">` : `<span class="sh-avatar sh-initials" aria-hidden="true">${esc(initials.toUpperCase())}</span>`;
          rows.push(`<button class="sh-row sh-row-big" type="button" data-sh-open="${id}">${avatar}<span class="sh-row-text">${esc(headingOf(el))}<small>Trader account · ${esc(user.email || "")} · Account @ ${esc(user.id)}</small></span><span class="sh-chev" aria-hidden="true"></span></button>`);
        } else rows.push(rowHTML(el, id));
      });
      if (rows.length) cards.push(`<section class="sh-card" aria-label="${esc(group.title)}"><h2 class="sh-card-head">${icon(group.icon)}<span>${esc(group.title)}</span></h2>${rows.join("")}</section>`);
    });
    const rest = secs.filter(el => !placed.has(el) && !el.classList.contains("profile-summary") && headingOf(el));
    if (rest.length) cards.push(`<section class="sh-card" aria-label="More settings"><h2 class="sh-card-head">${icon("more")}<span>More settings</span></h2>${rest.map(el => rowHTML(el, idFor(el))).join("")}</section>`);

    const hub = document.createElement("div");
    hub.className = "sh-hub";
    hub.innerHTML = `
      <div class="sh-bar" hidden><button class="sh-back" type="button" data-sh-back aria-label="Back to settings">${icon("back")}</button><h2 class="sh-bar-title"></h2></div>
      <div class="sh-home">
        <div class="sh-grid">${cards.join("")}</div>
        <div class="sh-foot">
          <button class="sh-row sh-plain" type="button" data-page-link="trader-dashboard">${icon("tool")}<span class="sh-row-text">Back to account centre</span><span class="sh-chev" aria-hidden="true"></span></button>
          ${user.is_admin ? `<button class="sh-row sh-plain" type="button" data-page-link="admin"><span class="sh-row-text">🛠 Admin</span><span class="sh-chev" aria-hidden="true"></span></button>` : ""}
          <button class="sh-row sh-logout" type="button" data-logout>${icon("out")}<span class="sh-row-text">Log out</span></button>
        </div>
      </div>`;
    root.querySelector(":scope > .sh-hub")?.remove();
    root.prepend(hub);
  }

  function showScreen(el) {
    openEl = el;
    sections().forEach(s => s.classList.remove("sh-open"));
    el.classList.remove("is-folded");
    el.classList.add("sh-open");
    root.classList.add("sh-in-screen");
    const hub = root.querySelector(".sh-hub");
    hub.querySelector(".sh-bar").hidden = false;
    hub.querySelector(".sh-bar-title").textContent = headingOf(el);
    window.scrollTo({ top: 0 });
  }
  function showHome() {
    openEl = null;
    sections().forEach(s => s.classList.remove("sh-open"));
    root.classList.remove("sh-in-screen");
    const bar = root.querySelector(".sh-hub .sh-bar");
    if (bar) bar.hidden = true;
    window.scrollTo({ top: 0 });
  }

  function refresh() {
    if (building) return;
    if (!isTrader() || !root.querySelector(":scope > #standing-settings, :scope > #profile-edit-form")) {
      root.classList.remove("sh-on", "sh-in-screen");
      if (!root.querySelector(":scope > #profile-edit-form")) { root.querySelector(":scope > .sh-hub")?.remove(); signature = ""; }
      return;
    }
    const sig = sections().map(el => (el.id || el.className) + ":" + headingOf(el) + ":" + recommended(el)).join("|") + "|" + (typeof getThemePreference === "function" ? getThemePreference() : "");
    const present = !!root.querySelector(":scope > .sh-hub");
    if (present && sig === signature) return;
    building = true;
    try {
      const keep = openEl && openEl.isConnected ? openEl.id || null : (openEl ? openEl.id || null : null);
      signature = sig;
      buildHub();
      root.classList.add("sh-on");
      const target = keep && root.querySelector(`:scope > #${CSS.escape(keep)}`);
      if (target) showScreen(target); else { openEl = null; root.classList.remove("sh-in-screen"); }
    } finally { building = false; }
  }

  new MutationObserver(() => requestAnimationFrame(refresh)).observe(root, { childList: true });
  root.addEventListener("click", event => {
    const open = event.target.closest("[data-sh-open]");
    if (open) { const el = sections().find(s => s.dataset.shId === open.dataset.shOpen); if (el) showScreen(el); return; }
    if (event.target.closest("[data-sh-back]")) showHome();
  });
  /* choosing a theme changes the Display status text */
  root.addEventListener("change", event => { if (event.target.matches("[data-theme-choice]")) setTimeout(() => { signature = ""; refresh(); }, 0); });
  /* a fresh Settings visit always starts on the cards */
  document.addEventListener("click", event => { if (event.target.closest("[data-page-link='settings'], [data-page='settings']")) openEl = null; }, true);
  refresh();
})();
