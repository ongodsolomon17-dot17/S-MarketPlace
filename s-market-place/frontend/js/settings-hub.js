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

  const DESC = {
    account: "Your standing and account status.", display: "Choose how the app looks on this device.",
    shop: "How you and your shop appear, and where you get paid.", security: "Keep your account and payouts safe.",
    notify: "Choose which updates reach you.", delivery: "Delivery prices, pickup point and saved addresses.",
    business: "Where shoppers can find you elsewhere.", more: "Other settings for your account."
  };
  const PILL = {
    "#standing-settings": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>',
    ".theme-preferences": ICONS.display,
    "#profile-edit-form": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>',
    "#banner-section": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15l5-5 4 4 3-3 6 6"/>',
    "#payout-form": '<rect x="2" y="6" width="20" height="13" rx="2"/><path d="M2 11h20"/>',
    "#cb-card": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    "#pin-section": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>',
    "#mfa-settings": '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4"/>',
    "#password-form": '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/>',
    "#security-section": ICONS.security,
    "#devices-settings": '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    "#notify-settings": ICONS.bell,
    "#delivery-mode-settings": '<path d="M2 6h11v10H2zM13 9h5l3 3v4h-8"/>',
    "#sponsor-settings": '<circle cx="12" cy="12" r="9"/><path d="M12 7v10M9 10h4.5a1.5 1.5 0 010 3H9"/>',
    "#pickup-settings": '<path d="M12 21s7-6 7-11a7 7 0 10-14 0c0 5 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>',
    "#address-settings": '<path d="M3 11l9-8 9 8M5 10v10h14V10"/>',
    "#links-settings": '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
    "#schat-section": '<path d="M4 5h16v11H9l-5 4z"/>'
  };
  const pillIcon = el => { const k = Object.keys(PILL).find(sel => el.matches(sel)); return `<svg class="pill-ico" viewBox="0 0 24 24" aria-hidden="true" style="fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round">${k ? PILL[k] : ICONS.more}</svg>`; };
  const CHEV = '<svg class="pill-chev" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg>';

  let openEl = null, signature = "", building = false;

  const isTrader = () => typeof currentUser !== "undefined" && !!currentUser;   // traders and buyers both use the hub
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
      if (chosen) return chosen.value === "light" ? "Light" : "Dark";
      return typeof themeLabel === "function" ? themeLabel() : "";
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
    const buyer = user.role !== "trader";
    const BUYER = { shop: ["Profile", "How you appear to traders and where we reach you."], delivery: ["Delivery & Location", "Your saved delivery addresses."] };
    const label = group => (buyer && BUYER[group.key] ? BUYER[group.key][0] : group.title);
    const note = key => (buyer && BUYER[key] ? BUYER[key][1] : DESC[key]);
    let n = 0;
    const idFor = el => { if (!el.dataset.shId) el.dataset.shId = "s" + (++n) + "-" + (el.id || "x"); return el.dataset.shId; };
    secs.forEach(el => { delete el.dataset.shId; });
    n = 0;
    const cards = [], rowsList = [];
    const groupOf = new Map();
    const rowOf = (key, title, ic, pills) => `<section class="more-row sh-rowgroup" aria-label="${esc(title)}"><div class="more-row-icon"><svg viewBox="0 0 24 24" aria-hidden="true" style="fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round">${ICONS[ic]}</svg></div><div class="more-row-copy"><h2>${esc(title)}</h2><p>${esc(note(key))}</p></div><div class="more-row-pills">${pills.join("")}</div></section>`;
    const pillOf = (el, id, group) => { const t = headingOf(el), v = statusOf(el), tag = recommended(el); const after = group === "account"; return `<button type="button" class="more-pill" data-sh-open="${id}"${group === "delivery" ? ' style="font-weight:700"' : ""}>${after ? "" : pillIcon(el)}<span>${esc(t)}</span>${v ? `<small class="sh-pill-val">${esc(v)}</small>` : ""}${tag ? `<em class="sh-pill-tag">${esc(tag)}</em>` : ""}${after ? pillIcon(el) : ""}${CHEV}</button>`; };
    GROUPS.forEach(group => {
      const rows = [], pills = [];
      group.items.forEach(sel => {
        const el = secs.find(s => s.matches(sel));
        if (!el || placed.has(el)) return;
        placed.add(el);
        groupOf.set(el, label(group));
        const id = idFor(el);
        if (headingOf(el)) pills.push(pillOf(el, id, group.key));
        if (group.key === "account") {
          const initials = ((user.first_name || "")[0] || "") + ((user.last_name || "")[0] || "");
          const avatar = user.profile_picture ? `<img class="sh-avatar" src="${esc(user.profile_picture)}" alt="">` : `<span class="sh-avatar sh-initials" aria-hidden="true">${esc(initials.toUpperCase())}</span>`;
          rows.push(`<button class="sh-row sh-row-big" type="button" data-sh-open="${id}">${avatar}<span class="sh-row-text">${esc(headingOf(el))}<small>${user.role === "trader" ? "Trader" : "Buyer"} account · ${esc(user.email || "")} · Account @ ${esc(user.id)}</small></span><span class="sh-chev" aria-hidden="true"></span></button>`);
        } else rows.push(rowHTML(el, id));
      });
      if (group.key === "account" && user.role === "trader") {
        const subRow = `<button class="sh-row" type="button" data-open-subscription><span class="sh-row-text">Subscription</span><span class="sh-chev" aria-hidden="true"></span></button>`;
        rows.push(subRow);
        pills.push(`<button type="button" class="more-pill" data-open-subscription><span>Subscription</span><svg class="pill-ico" viewBox="0 0 24 24" aria-hidden="true" style="fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round"><path d="M3 8l4 4 5-7 5 7 4-4-2 11H5z"/></svg>${CHEV}</button>`);
      }
      if (pills.length) rowsList.push(rowOf(group.key, label(group), group.icon, pills));
      if (rows.length) cards.push(`<section class="sh-card" aria-label="${esc(label(group))}"><h2 class="sh-card-head">${icon(group.icon)}<span>${esc(label(group))}</span></h2>${rows.join("")}</section>`);
    });
    const rest = secs.filter(el => !placed.has(el) && !el.classList.contains("profile-summary") && headingOf(el));
    rest.forEach(el => groupOf.set(el, "More settings"));
    if (rest.length) rowsList.push(rowOf("more", "More settings", "more", rest.map(el => pillOf(el, idFor(el), "more"))));
    if (rest.length) cards.push(`<section class="sh-card" aria-label="More settings"><h2 class="sh-card-head">${icon("more")}<span>More settings</span></h2>${rest.map(el => rowHTML(el, idFor(el))).join("")}</section>`);

    const hub = document.createElement("div");
    hub.className = "sh-hub";
    hub.innerHTML = `
      <div class="sh-bar" hidden><button class="sh-back" type="button" data-sh-back aria-label="Back to settings">${icon("back")}</button><h2 class="sh-bar-title"></h2></div>
      <div class="sh-home">
        <label class="sh-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></svg><input id="sh-search-input" type="search" autocomplete="off" placeholder="Search settings" aria-label="Search settings"><button type="button" id="sh-search-clear" aria-label="Clear" hidden>×</button></label>
        <div class="sh-results" id="sh-results" hidden></div>
        <div class="sh-grid">${cards.join("")}</div>
        <div class="sh-rowlist">${rowsList.join("")}
          ${user.is_admin ? `<section class="more-row sh-rowgroup sh-rowadmin" aria-label="Admin"><div class="more-row-icon"><svg viewBox="0 0 24 24" aria-hidden="true" style="fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/></svg></div><div class="more-row-copy"><h2>Admin</h2><p>Run the marketplace.</p></div><div class="more-row-pills"><button type="button" class="more-pill" data-page-link="admin"><span>Open admin</span>${CHEV}</button></div></section>` : ""}
          <section class="more-row sh-rowgroup sh-rowlogout" aria-label="Log out"><div class="more-row-icon"><svg viewBox="0 0 24 24" aria-hidden="true" style="fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round">${ICONS.out}</svg></div><div class="more-row-copy"><h2>Log out</h2><p>Sign out of your account on this device.</p></div><div class="more-row-pills"><button type="button" class="more-pill" data-logout><svg class="pill-ico" viewBox="0 0 24 24" aria-hidden="true" style="fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round">${ICONS.out}</svg><span>Log out</span>${CHEV}</button></div></section>
        </div>
        <div class="sh-foot">
          ${user.is_admin ? `<button class="sh-row sh-plain" type="button" data-page-link="admin"><span class="sh-row-text">🛠 Admin</span><span class="sh-chev" aria-hidden="true"></span></button>` : ""}
          <button class="sh-row sh-logout" type="button" data-logout>${icon("out")}<span class="sh-row-text">Log out</span></button>
        </div>
      </div>`;
    root.querySelector(":scope > .sh-hub")?.remove();
    root.prepend(hub);
    buildSearchIndex(secs, groupOf, user);
    if (searchQuery) { const i = hub.querySelector("#sh-search-input"); i.value = searchQuery; runSettingsSearch(searchQuery); }
  }

  /* ---------------------------------------------------------------- settings search
     Looks through every section's own heading, labels and buttons, so each setting can be found by the words on screen. */
  let searchQuery = "", searchIndex = [];
  const norm = t => String(t || "").replace(/\s+/g, " ").trim();
  function buildSearchIndex(secs, groupOf, user) {
    searchIndex = [];
    secs.forEach(el => {
      const id = el.dataset.shId, title = headingOf(el);
      if (!id || !title) return;
      const items = [];
      el.querySelectorAll("h3, h4, legend, label, button, summary, .help, .muted").forEach(node => {
        const text = norm(node.cloneNode(true).textContent).slice(0, 90);
        if (text.length > 2 && text.toLowerCase() !== title.toLowerCase() && !items.some(i => i.text === text)) items.push({ text, node });
      });
      searchIndex.push({ id, el, title, group: groupOf.get(el) || "Settings", items: items.slice(0, 60) });
    });
    if (user && user.role === "trader") searchIndex.push({ subscription: true, title: "Subscription", group: "Account", items: [], words: "subscription plan pro trial billing renew monthly yearly crown" });
    if (user && user.is_admin) searchIndex.push({ page: "admin", title: "Admin", group: "Settings", items: [], words: "admin panel staff" });
    searchIndex.push({ logout: true, title: "Log out", group: "Settings", items: [], words: "log out logout sign out" });
  }
  const hi = (text, tokens) => {
    const raw = String(text), flags = new Array(raw.length).fill(false), low = raw.toLowerCase();
    tokens.forEach(t => { let at = low.indexOf(t); while (at !== -1) { for (let k = at; k < at + t.length; k++) flags[k] = true; at = low.indexOf(t, at + t.length); } });
    let out = "", on = false;
    for (let k = 0; k < raw.length; k++) { if (flags[k] !== on) { out += on ? "</mark>" : "<mark>"; on = flags[k]; } out += esc(raw[k]); }
    return out + (on ? "</mark>" : "");
  };
  function runSettingsSearch(q) {
    searchQuery = q.trim();
    const home = root.querySelector(".sh-home"), box = root.querySelector("#sh-results");
    if (!home || !box) return;
    root.querySelector("#sh-search-clear").hidden = !q;
    const tokens = searchQuery.toLowerCase().split(/\s+/).filter(Boolean);
    home.classList.toggle("sh-searching", tokens.length > 0);
    box.hidden = !tokens.length;
    if (!tokens.length) return;
    const hits = [];
    searchIndex.forEach((entry, i) => {
      const t = entry.title.toLowerCase(), words = (entry.words || "").toLowerCase();
      const matchedItems = entry.items.filter(it => tokens.every(w => it.text.toLowerCase().includes(w)));
      const inTitle = tokens.every(w => t.includes(w) || words.includes(w) || entry.group.toLowerCase().includes(w));
      if (!inTitle && !matchedItems.length) return;
      hits.push({ entry, i, matchedItems: matchedItems.slice(0, 3), score: inTitle ? 2 : 1 });
    });
    hits.sort((a, b) => b.score - a.score);
    box.innerHTML = hits.length ? hits.slice(0, 20).map(h => {
      const e = h.entry, first = h.matchedItems[0];
      const attrs = e.subscription ? "data-open-subscription" : e.id ? `data-sh-open="${e.id}"${first ? ` data-sh-node="${e.items.indexOf(first)}"` : ""}` : e.logout ? "data-logout" : `data-page-link="${e.page}"`;
      return `<button type="button" class="sh-hit" ${attrs}><strong>${hi(e.title, tokens)}</strong><small>${esc(e.group)}${h.matchedItems.length ? " · " + h.matchedItems.map(m => hi(m.text, tokens)).join(" · ") : ""}</small></button>`;
    }).join("") : `<p class="sh-none">No setting matches “${esc(searchQuery)}”.</p>`;
  }
  root.addEventListener("input", event => { if (event.target.id === "sh-search-input") runSettingsSearch(event.target.value); });
  root.addEventListener("click", event => {
    if (event.target.closest("#sh-search-clear")) { const i = root.querySelector("#sh-search-input"); i.value = ""; runSettingsSearch(""); i.focus(); }
  });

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
      const keepEl = openEl && openEl.isConnected && openEl.parentElement === root ? openEl : null;
      const keepId = !keepEl && openEl ? openEl.id || null : null;       // the page was re-drawn: find the same section again by id
      signature = sig;
      buildHub();
      root.classList.add("sh-on");
      const target = keepEl || (keepId && root.querySelector(`:scope > #${CSS.escape(keepId)}`));
      if (target) showScreen(target);
      else { openEl = null; root.classList.remove("sh-in-screen"); sections().forEach(el => el.classList.remove("sh-open")); }   // never leave a section showing under the cards
    } finally { building = false; }
  }

  new MutationObserver(() => requestAnimationFrame(refresh)).observe(root, { childList: true });
  root.addEventListener("click", event => {
    const open = event.target.closest("[data-sh-open]");
    if (open) {
      const el = sections().find(s => s.dataset.shId === open.dataset.shOpen);
      if (el) {
        const entry = searchIndex.find(x => x.id === open.dataset.shOpen), nodeAt = open.dataset.shNode;
        showScreen(el);
        if (entry && nodeAt !== undefined && entry.items[+nodeAt]) {
          const node = entry.items[+nodeAt].node;
          setTimeout(() => { if (node.isConnected && node.offsetParent) { node.scrollIntoView({ block: "center", behavior: "smooth" }); node.classList.add("sh-flash"); setTimeout(() => node.classList.remove("sh-flash"), 1800); } }, 80);
        }
      }
      return;
    }
    if (event.target.closest("[data-sh-back]")) showHome();
  });
  /* choosing a theme changes the Display status text */
  root.addEventListener("change", event => { if (event.target.matches("[data-theme-choice], #theme-open")) setTimeout(() => { signature = ""; refresh(); }, 0); });
  /* a fresh Settings visit always starts on the cards */
  document.addEventListener("click", event => { if (event.target.closest("[data-page-link='settings'], button[data-page='settings'], a[data-page='settings']")) openEl = null; }, true);
  /* the round back arrow at the top left (same as the More tab): inside a settings screen it returns to the cards, otherwise it leaves Settings */
  const topBack = document.querySelector("[data-settings-back]");
  if (topBack) {
    const aim = () => { const trader = typeof currentUser !== "undefined" && currentUser && currentUser.role === "trader"; topBack.dataset.pageLink = trader ? "trader-dashboard" : "account"; };
    topBack.addEventListener("click", event => {
      aim();
      if (root.classList.contains("sh-in-screen")) { event.preventDefault(); event.stopImmediatePropagation(); showHome(); }
    }, true);
    new MutationObserver(aim).observe(root, { childList: true });
    aim();
  }
  refresh();
})();
