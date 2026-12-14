"use strict";
/* trader-links.js — a trader's public social/business links, the "Leaving Stech Mart?" warning,
   and the aggregated search-visibility numbers on the trader dashboard. */

const LINK_KINDS = [
  { kind: "instagram", label: "Instagram", placeholder: "@yourshop or https://instagram.com/yourshop" },
  { kind: "facebook", label: "Facebook", placeholder: "https://facebook.com/yourshop" },
  { kind: "tiktok", label: "TikTok", placeholder: "@yourshop or https://tiktok.com/@yourshop" },
  { kind: "whatsapp", label: "WhatsApp", placeholder: "+2348012345678 (with country code)" },
  { kind: "schat", label: "S-Chat", placeholder: "https://your S-Chat link" }
];
const LINK_ICONS = {
  instagram: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="17.3" cy="6.7" r="1.3" fill="currentColor"/></svg>',
  facebook: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M13.5 21v-8h2.7l.5-3.2h-3.2V7.7c0-.9.4-1.7 1.8-1.7h1.5V3.2C16.5 3.1 15.6 3 14.6 3 12.2 3 10.5 4.5 10.5 7.2v2.6H7.8V13h2.7v8z"/></svg>',
  tiktok: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M16.6 3h-3.2v11.6a2.6 2.6 0 1 1-2.6-2.6c.3 0 .5 0 .8.1V8.8a5.8 5.8 0 1 0 5 5.8V8.9a7 7 0 0 0 4 1.3V7a4.1 4.1 0 0 1-4-4z"/></svg>',
  whatsapp: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 2.5a9.4 9.4 0 0 0-8 14.3L2.6 21.5l4.8-1.3A9.4 9.4 0 1 0 12 2.5zm0 17a7.6 7.6 0 0 1-3.9-1.1l-.3-.2-2.8.8.8-2.7-.2-.3A7.6 7.6 0 1 1 12 19.5zm4.2-5.6c-.2-.1-1.4-.7-1.6-.8s-.4-.1-.5.1l-.7.9c-.1.2-.3.2-.5.1a6.2 6.2 0 0 1-3.1-2.7c-.2-.4.2-.4.6-1.2.1-.2 0-.3 0-.4l-.7-1.6c-.2-.4-.3-.4-.5-.4h-.4a.8.8 0 0 0-.6.3 2.5 2.5 0 0 0-.8 1.9c0 1.1.8 2.2.9 2.3s1.6 2.5 4 3.5c1.5.6 2 .7 2.7.6.4-.1 1.4-.6 1.6-1.1.2-.6.2-1 .1-1.1l-.5-.2z"/></svg>',
  schat: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 3C6.5 3 2 6.600 2 11c0 2.200 1.100 4.200 3 5.600V21l4.200-2.300c.9.200 1.800.3 2.800.3 5.500 0 10-3.600 10-8s-4.500-8-10-8z"/></svg>',
  website: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3 12h18M12 3c2.6 2.7 3.9 5.7 3.9 9s-1.3 6.3-3.9 9c-2.6-2.7-3.9-5.7-3.9-9S9.4 5.7 12 3z" fill="none" stroke="currentColor" stroke-width="2"/></svg>'
};

/* ---- Your own icon images ----
   Put the image files in frontend/icons/social/ and write their paths here.
   Leave a path as "" to keep the built-in icon. If a file is missing or fails to load,
   the built-in icon is shown instead, so nothing ever looks broken. */
const LINK_ICON_PATHS = {
  instagram: "",   // e.g. "icons/social/instagram.png"
  facebook: "",    // e.g. "icons/social/facebook.png"
  tiktok: "",      // e.g. "icons/social/tiktok.png"
  whatsapp: "",    // e.g. "icons/social/whatsapp.png"
  schat: "icons/social/schat.png",
  website: ""      // e.g. "icons/social/website.png"
};

/** One icon: your image when a path is set (falls back to the built-in SVG if it can't load). */
function linkIconHTML(kind) {
  const svg = LINK_ICONS[kind] || LINK_ICONS.website;
  const path = LINK_ICON_PATHS[kind];
  if (!path) return svg;
  return `<img class="social-icon-img" src="${escapeHTML(path)}" alt="" width="24" height="24" loading="lazy" decoding="async" data-icon-fallback="${escapeHTML(kind)}">`;
}
document.addEventListener("error", event => {
  const img = event.target;
  if (!img || img.tagName !== "IMG" || !img.dataset.iconFallback) return;
  const holder = document.createElement("span");
  holder.innerHTML = LINK_ICONS[img.dataset.iconFallback] || LINK_ICONS.website;
  img.replaceWith(holder.firstElementChild);
}, true);

/** Only https links with a real host are ever opened (the server checks too). Returns the URL, or null. */
function safeExternalUrl(raw) {
  try {
    const url = new URL(String(raw || ""));
    if (url.protocol !== "https:" || url.username || url.password || !url.hostname.includes(".")) return null;
    return url.href;
  } catch (error) { return null; }
}

/** The icon row on a public shop profile. */
function linksRowHTML(links) {
  const items = (links || []).map(link => {
    const url = safeExternalUrl(link.url);
    if (!url) return "";
    const label = link.kind === "website" ? `Website (${link.domain})` : (LINK_KINDS.find(k => k.kind === link.kind)?.label || "Link");
    return `<a class="social-link social-${escapeHTML(link.kind)}" href="${escapeHTML(url)}" data-external-link rel="noopener noreferrer nofollow" target="_blank" aria-label="${escapeHTML(label)}" title="${escapeHTML(label)}">${linkIconHTML(link.kind)}</a>`;
  }).join("");
  return items ? `<div class="social-links" aria-label="Shop links">${items}</div>` : "";
}

/** "Leaving Stech Mart?" before any external link opens. */
document.addEventListener("click", async event => {
  const anchor = event.target.closest?.("a[data-external-link]");
  if (!anchor) return;
  event.preventDefault();
  const url = safeExternalUrl(anchor.href);
  if (!url) { showToast("That link can't be opened."); return; }
  const domain = new URL(url).hostname.replace(/^www\./, "");
  const go = await uiDialog(`
    <div class="ui-icon warning" aria-hidden="true">!</div>
    <h2 id="ui-modal-title">Leaving Stech Mart?</h2>
    <p class="ui-message">You're about to visit an external website or social media platform. Stech Mart cannot control the content, transactions or services provided on that destination.</p>
    <p class="external-domain"><span class="muted">Destination</span> <strong>${escapeHTML(domain)}</strong></p>
    <p class="ui-error" role="alert"></p>
    <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok data-autofocus>Continue</button></div>`,
    () => true);
  if (go) window.open(url, "_blank", "noopener,noreferrer");
});

/* ---------------------------------------------------------------- Settings: edit the links */
async function loadLinksSettings(message = "") {
  const box = document.getElementById("links-settings");
  if (!box) return;
  const body = box.querySelector(".fold-body");
  try {
    const { links } = await apiRequest("/api/trader/links");
    const byKind = kind => links.filter(l => l.kind === kind);
    const websites = byKind("website");
    body.innerHTML = `<p class="muted">Shown with their icons on your public shop page. Only secure https:// links are accepted. Leave a box empty to remove that link.</p>
      <form id="links-form" novalidate>
        ${LINK_KINDS.map(k => `<label class="loc-field" for="link-${k.kind}">${linkIconHTML(k.kind)} ${k.label}<input id="link-${k.kind}" data-link-kind="${k.kind}" type="text" maxlength="300" autocomplete="off" placeholder="${escapeHTML(k.placeholder)}" value="${escapeHTML(byKind(k.kind)[0]?.url || "")}"></label>`).join("")}
        ${[0, 1].map(i => `<label class="loc-field" for="link-website-${i}">${linkIconHTML("website")} Website ${i + 1}<input id="link-website-${i}" data-link-kind="website" type="text" maxlength="300" autocomplete="off" placeholder="https://yourbusiness.com" value="${escapeHTML(websites[i]?.url || "")}"></label>`).join("")}
        <p class="form-feedback" id="links-feedback" role="status">${escapeHTML(message)}</p>
        <button type="submit" class="primary-button">Save links</button>
      </form>`;
  } catch (error) { body.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

document.addEventListener("submit", async event => {
  const form = event.target.closest?.("#links-form");
  if (!form) return;
  event.preventDefault();
  const feedback = document.getElementById("links-feedback");
  const links = [...form.querySelectorAll("[data-link-kind]")].map(i => ({ kind: i.dataset.linkKind, url: i.value.trim() })).filter(l => l.url);
  const button = form.querySelector("[type=submit]");
  button.disabled = true; feedback.textContent = "Saving…";
  try {
    const result = await apiRequest("/api/trader/links", { method: "PUT", body: JSON.stringify({ links }) });
    loadLinksSettings(result.message);
  } catch (error) { feedback.textContent = error.message; }
  button.disabled = false;
});

/* ---------------------------------------------------------------- Dashboard: search visibility */
let visibilityDays = 30;
async function loadSearchVisibility() {
  const box = document.getElementById("search-visibility");
  if (!box || !currentUser || currentUser.role !== "trader") return;
  const body = box.querySelector("[data-visibility-body]");
  try {
    const d = await apiRequest(`/api/trader/search-analytics?days=${visibilityDays}`);
    const t = d.totals, n = v => Number(v).toLocaleString();
    const ctr = t.product_impressions ? Math.round(t.product_clicks / t.product_impressions * 100) : 0;
    const max = Math.max(1, ...d.series.map(s => s.shop_impressions + s.product_impressions));
    body.innerHTML = `
      <div class="vis-range" role="group" aria-label="Time range">${[7, 30, 90].map(x => `<button type="button" class="chip ${x === visibilityDays ? "is-active" : ""}" data-vis-days="${x}">${x} days</button>`).join("")}</div>
      <div class="adm-stats">
        <div><span>Shop shown in search</span><b>${n(t.shop_impressions)}</b></div>
        <div><span>Products shown in search</span><b>${n(t.product_impressions)}</b></div>
        <div><span>Product clicks from search</span><b>${n(t.product_clicks)}</b><small class="muted">${ctr}% of times shown</small></div>
        <div><span>Shop profile visits</span><b>${n(t.shop_visits)}</b></div>
        <div><span>Found through hashtags</span><b>${n(t.via_hashtag)}</b></div>
        <div><span>Found through location search</span><b>${n(t.via_geo)}</b></div>
      </div>
      ${d.series.length ? `<div class="vis-bars" role="img" aria-label="Search appearances per day">${d.series.map(s => `<span title="${escapeHTML(s.day)}: ${s.shop_impressions + s.product_impressions} appearances" style="height:${Math.max(4, Math.round((s.shop_impressions + s.product_impressions) / max * 100))}%"></span>`).join("")}</div>` : '<p class="muted">Nothing yet. Numbers appear when shoppers find you in search.</p>'}
      ${d.top_products.length ? `<h3>Most shown products</h3><ul class="vis-top">${d.top_products.map(p => `<li><span>${escapeHTML(p.name)}</span><span class="muted">${n(p.impressions)} shown · ${n(p.clicks)} clicks</span></li>`).join("")}</ul>` : ""}
      <p class="muted">Totals only. Stech Mart never shows who searched or where they were.</p>`;
  } catch (error) { body.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}
document.addEventListener("click", event => {
  const b = event.target.closest?.("[data-vis-days]");
  if (b) { visibilityDays = Number(b.dataset.visDays); loadSearchVisibility(); }
});
