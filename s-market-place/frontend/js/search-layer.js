"use strict";
/* ============================================================================
   search-layer.js — the full-screen, TikTok-style search.
     • opens from the search bar, the Search button or the Categories button
     • before searching: recent searches (kept on this device only), categories, "shops near me"
     • after searching: tabs — Products · Categories · Shops · Nearby
       Products use the very same product cards and grid as the home feed.
   It uses the existing search engine (/api/search) and the existing shop list (/api/traders).
   Also here: the Mart / Services switch in the header and the "Services — coming soon" page.
   ============================================================================ */

const SL_RECENT_KEY = "stechRecentSearches";
const SLI = {
  cat: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="3.5" width="7" height="7" rx="1.6"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.6"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.6"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.6"/></svg>',
  shop: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9l1.4-4.5h13.2L20 9M4 9h16M4 9a2.7 2.7 0 005.3 0 2.7 2.7 0 005.4 0A2.700 2.700 0 0020 9M5.500 12v7.500h13V12M10 19.500v-4.500h4v4.500"/></svg>',
  pin: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.500-5.700-6.500-11A6.500 6.500 0 0112 3.500 6.500 6.500 0 0118.500 10c0 5.300-6.500 11-6.500 11z"/><circle cx="12" cy="10" r="2.300"/></svg>',
  bag: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 8h14l-1 12H6L5 8zM9 8V6.500a3 3 0 016 0V8"/></svg>',
  clock: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M3.500 12a8.500 8.500 0 108.500-8.500c-2.600 0-4.900 1.200-6.500 3M3.500 4v3.500H7M12 8v4.500l3 1.800"/></svg>',
  search: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/></svg>',
  trash: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M4.500 7h15M9.500 7V4.500h5V7M6.500 7l.8 12.500h9.400L17.500 7M10 10.500v6M14 10.500v6"/></svg>',
  hot: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3c1 3.500-2 5-2 8a2 2 0 004 0c1.500 1 3 3 3 5.500A5 5 0 017 17c0-3 1.500-5 3-7 1-1.300 1.800-3.700 2-7z"/></svg>',
  spark: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.500l1.800 5 5 1.800-5 1.800-1.800 5-1.800-5-5-1.800 5-1.800z"/></svg>',
  shuffle: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M3.500 7h3.500c4 0 6 10 10 10h3.500M3.500 17H7c1.500 0 2.700-1.500 3.800-3.200M13.200 9.200C14 8 15.300 7 17 7h3.500M18 4.500L20.500 7 18 9.500M18 14.500l2.500 2.500-2.500 2.500"/></svg>',
  chev: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>',
  x: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M6.500 6.500l11 11M17.500 6.500l-11 11"/></svg>',
  star: '<svg class="sli sli-fill" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.500l2.600 5.400 5.900.8-4.300 4.100 1 5.900L12 16.900l-5.200 2.800 1-5.900-4.300-4.100 5.900-.8z"/></svg>',
  check: '<svg class="sli" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg>'
};
const SL = { sort: "hot", seed: 1, hideRelated: false, q: "", tab: "products", ticket: 0, offset: 0, products: [], hasMore: false, data: null, mode: "start", photo: null, category: "", visual: null };
const SL_TABS = [["products", "Products", "bag"], ["categories", "Categories", "cat"], ["shops", "Shops", "shop"], ["nearby", "Nearby", "pin"]];
const SL_SORTS = [["hot", "Hot", "hot"], ["new", "New", "spark"], ["random", "Random", "shuffle"]];

function slRecent() { try { return JSON.parse(localStorage.getItem(SL_RECENT_KEY) || "[]").filter(Boolean).slice(0, 8); } catch (_) { return []; } }
function slSaveRecent(list) { try { localStorage.setItem(SL_RECENT_KEY, JSON.stringify(list.slice(0, 8))); } catch (_) { /* private mode: fine */ } }
function slRemember(q) { if (q) slSaveRecent([q, ...slRecent().filter(x => x.toLowerCase() !== q.toLowerCase())]); }

/** One compact shop line, used by the Shops / Nearby tabs and by "Find a trader's shop" on the home screen. */
function shopRowHTML(shop) {
  const name = shop.store_name || `${shop.first_name || ""} ${shop.last_name || ""}`.trim() || "Trader shop";
  const username = escapeHTML(shop.username || "");
  const initial = escapeHTML((shop.store_name || shop.first_name || "T").slice(0, 1).toUpperCase());
  const avatar = shop.profile_image ? `<img src="${escapeHTML(shop.profile_image)}" alt="" class="avatar-image" loading="lazy" data-hide-broken>` : initial;
  const place = [shop.area, shop.city].filter(Boolean).join(", ");
  const bits = [`@${username}`];
  if (place) bits.push(escapeHTML(place));
  if (shop.product_count !== undefined) bits.push(`${Number(shop.product_count) || 0} ${Number(shop.product_count) === 1 ? "item" : "items"}`);
  else if (shop.matched_products !== undefined) bits.push(`${Number(shop.matched_products) || 0} matching`);
  if (shop.rating) bits.push(`★ ${Number(shop.rating).toFixed(1)}`);
  const km = shop.distance_km !== null && shop.distance_km !== undefined ? `<span class="shop-row-km">${Number(shop.distance_km)} km</span>` : "";
  return `<button class="shop-row" type="button" data-open-store="${username}">
    <span class="trader-avatar shop-row-avatar" aria-hidden="true">${avatar}</span>
    <span class="shop-row-copy"><strong>${escapeHTML(name)}${verifiedBadgeHTML(shop.is_verified, true)}</strong><small>${bits.join(" · ")}</small></span>
    ${km}<span class="shop-row-go" aria-hidden="true">›</span></button>`;
}

/* ---------------------------------------------------------------- open / close */
function openSearchLayer(tab, query) {
  const layer = document.getElementById("search-layer");
  const input = document.getElementById("sl-input");
  SL.q = query !== undefined ? query : "";
  input.value = SL.q;
  layer.hidden = false;
  document.body.classList.add("sl-open");
  if (tab) { SL.tab = tab; SL.mode = "results"; slRun(); }
  else { SL.mode = "start"; slRender(); focusIfDesktop(input); if (!canAutoKeyboard()) setTimeout(() => input.focus(), 60); }
}
function closeSearchLayer() {
  const layer = document.getElementById("search-layer");
  if (!layer || layer.hidden) return;
  layer.hidden = true;
  document.body.classList.remove("sl-open");
  SL.ticket++;
}

/* ---------------------------------------------------------------- data */
async function slFetchSearch(append) {
  const ticket = ++SL.ticket;
  const q = SL.tab === "nearby" && !/near\s*me|nearby/i.test(SL.q) ? `${SL.q} shops near me`.trim() : SL.q;
  const data = await apiRequest("/api/search", { method: "POST", body: JSON.stringify({ q: q || "shops near me", category: SL.category || "", limit: PAGE_SIZE, offset: append ? SL.offset : 0, sort: SL.tab === "products" ? SL.sort : "", seed: SL.seed, ...(searchGeo || {}) }) });
  if (ticket !== SL.ticket) return null;
  return data;
}
function slShopsFrom(data) {
  const seen = new Set(), list = [];
  (data.shop_sections || []).forEach(section => section.shops.forEach(shop => { if (!seen.has(shop.username)) { seen.add(shop.username); list.push(shop); } }));
  return list;
}

async function slRun(append) {
  const body = document.getElementById("sl-body");
  SL.mode = "results";
  slTabs();
  document.getElementById("search-layer").classList.remove("is-start");
  document.getElementById("sl-clear").hidden = !document.getElementById("sl-input").value;
  if (!append) body.innerHTML = '<p class="muted sl-pad">Searching…</p>';
  try {
    if (SL.tab === "categories") { await slCategories(); return; }
    if (SL.tab === "products" && SL.visual) {                       // look-alikes of a photo: already found, nothing to fetch
      body.innerHTML = `<div class="sl-photo"><p class="sl-sub">📷 Products that look like your photo</p></div>` + (SL.visual.products.length
        ? `<div class="product-grid">${SL.visual.products.map(productCardHTML).join("")}</div>`
        : '<p class="muted sl-pad">No look-alikes yet. Try a closer, clearer picture, or type what you are looking for.</p>');
      return;
    }
    if (SL.tab === "shops" && !SL.q) {
      const t = ++SL.ticket;
      const shops = await apiRequest("/api/traders?q=");
      if (t !== SL.ticket) return;
      body.innerHTML = shops.length ? `<p class="sl-sub">${shops.length} shops</p><div class="shop-list">${shops.map(shopRowHTML).join("")}</div>` : '<p class="muted sl-pad">No shops yet.</p>';
      return;
    }
    const data = await slFetchSearch(append);
    if (!data) return;
    SL.data = data;
    if (SL.tab === "products") {
      if (!append) { SL.products = []; SL.offset = 0; }
      SL.products = SL.products.concat(data.products);
      SL.offset += data.products.length; SL.hasMore = data.has_more;
      if (!SL.products.length && !append && SL.photo && SL.photo.spare.length) {   // nothing for the full name: try the next, broader word
        SL.q = SL.photo.spare.shift(); document.getElementById("sl-input").value = SL.q; SL.category = ""; slRun(); return;
      }
      body.innerHTML = slPhotoBanner() + (SL.products.length
        ? `<div class="sl-resbar"><p class="sl-count">Results for <b>“${escapeHTML(SL.q || "everything")}”</b> <small>(${Number(data.total) || SL.products.length})</small></p>${slSortHTML()}</div><div class="product-grid">${SL.products.map(productCardHTML).join("")}</div>${slRelatedHTML(data)}${SL.hasMore ? `<div class="load-more-wrap"><button class="sl-morebtn" type="button" id="sl-more">${SLI.chev}<span>Show More Products</span></button></div>` : ""}`
        : `<p class="muted sl-pad">Nothing matched “${escapeHTML(SL.q)}”. Try different words, or look in <button class="link-button" type="button" data-sl-tab="shops">Shops</button>.</p>`);
    } else if (SL.tab === "shops") {
      const shops = slShopsFrom(data);
      body.innerHTML = shops.length ? `<p class="sl-sub">${shops.length} shops for “${escapeHTML(SL.q)}”</p><div class="shop-list">${shops.map(shopRowHTML).join("")}</div>` : '<p class="muted sl-pad">No shops matched. Try fewer words.</p>';
    } else {
      const shops = slShopsFrom(data).sort((a, b) => (a.distance_km ?? 1e9) - (b.distance_km ?? 1e9));
      const where = data.location && data.location.known ? `📍 Using ${data.location.source === "gps" ? "your current location" : "your saved address"}${data.location.city ? " (" + escapeHTML(data.location.city) + ")" : ""}` : "";
      const ask = data.needs_location || !(data.location && data.location.known)
        ? '<div class="sl-locate"><p class="muted">Allow your location to see the closest shops first. It stays in this tab and is never saved.</p><button type="button" class="outline-button" data-sl-locate>📍 Use my location</button></div>' : "";
      body.innerHTML = `${where ? `<p class="sl-sub">${where}</p>` : ""}${ask}${shops.length ? `<div class="shop-list">${shops.map(shopRowHTML).join("")}</div>` : '<p class="muted sl-pad">No nearby shops found yet.</p>'}`;
    }
  } catch (error) {
    if (!append) body.innerHTML = `<p class="muted sl-pad">${escapeHTML(error.message)}</p>`;
    else showToast(error.message);
  }
}

/* ---- "Shop by Category" picture tiles ----------------------------------------------------------------------
   Picture for a category: images/categories/<slug>.png  (slug = the name in lower case, "&" -> "and", other symbols -> "-",
   e.g. "Fashion & Apparel" -> fashion-and-apparel.png). No picture yet? the tile shows an emoji instead. */
const CAT_EMOJI = [[/fashion|cloth|apparel|wear|dress|shoe|bag/, "👗"], [/electronic|computer|laptop|gadget/, "💻"], [/beauty|care|cosmetic|makeup|perfume|fragrance/, "💄"], [/home|living|furniture|kitchen|decor/, "🛋️"],
  [/phone|mobile|accessor/, "📱"], [/food|grocer|drink|snack/, "🍎"], [/baby|kid|toy|child/, "🧸"], [/sport|fitness|gym/, "🏀"], [/book|stationery|school|office/, "📚"], [/health|pharma|medic/, "💊"], [/car|auto|vehicle|motor/, "🚗"], [/art|craft|gift/, "🎁"], [/jewel|watch/, "⌚"]];
function categorySlug(name) { return String(name).toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, ""); }
function categoryEmoji(name) { const n = String(name).toLowerCase(); const hit = CAT_EMOJI.find(([re]) => re.test(n)); return hit ? hit[1] : "🛍️"; }
function categoryTileHTML(c) {
  const name = c.name || c;
  return `<button type="button" class="cat-tile" data-sl-category="${escapeHTML(name)}"><span class="cat-art"><i class="cat-emoji" aria-hidden="true">${categoryEmoji(name)}</i><img src="images/categories/${categorySlug(name)}.png" alt="" loading="lazy" data-hide-broken></span><b>${escapeHTML(name)}</b></button>`;
}
/** Three rows of tiles: 3 across on a phone, 4 on a tablet, 5 on a computer. */
function categoryTopCount() { const w = (document.getElementById("sl-body") || document.body).clientWidth || innerWidth; return (w < 560 ? 4 : w < 900 ? 5 : 6) * 2; }
let slCategoryList = null;
async function slLoadCategories() {
  if (!slCategoryList) { try { slCategoryList = ((await apiRequest("/api/categories?used=1")).categories || []).slice().sort((a, b) => (Number(b.product_count) || 0) - (Number(a.product_count) || 0)); } catch (_) { slCategoryList = []; } setTimeout(() => { slCategoryList = null; }, 120000); }
  return slCategoryList;
}

async function slCategories() {
  const body = document.getElementById("sl-body");
  const { categories } = await apiRequest("/api/categories?used=1");
  const want = SL.q.toLowerCase();
  const list = categories.filter(c => !want || want.split(/\s+/).every(w => c.name.toLowerCase().includes(w)));
  const all = list.length ? list : categories;
  body.innerHTML = `<p class="sl-sub">${list.length || !SL.q ? "Pick a category to see its products" : `No category matches “${escapeHTML(SL.q)}”. Showing all.`}</p>
    <div class="cat-grid">${all.map(categoryTileHTML).join("")}</div>`;
}
/* ---------------------------------------------------------------- views */
function slTabs() {
  const tabs = document.getElementById("sl-tabs");
  tabs.hidden = false;
  tabs.innerHTML = SL_TABS.map(([key, label, icon]) => `<button type="button" role="tab" class="${SL.tab === key ? "is-on" : ""}" aria-selected="${SL.tab === key}" data-sl-tab="${key}">${SLI[icon]}<span>${label}</span></button>`).join("");
}
function slStars(shop) {
  return shop.rating ? `<span class="sl-rate">${SLI.star}<b>${Number(shop.rating).toFixed(1)}</b> <small>(${slShort(shop.rating_count)})</small></span>` : '<span class="sl-rate sl-new">New shop</span>';
}
function slShort(n) { n = Number(n) || 0; return n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1).replace(/\.0$/, "")}k` : String(n); }
function slShopCard(shop) {
  const name = shop.store_name || shop.first_name || "Shop", place = [shop.area, shop.city].filter(Boolean).join(", ");
  const cover = shop.banner_image ? `<img src="${escapeHTML(shop.banner_image)}" alt="" loading="lazy" data-hide-broken>` : "";
  const avatar = shop.profile_image ? `<img src="${escapeHTML(shop.profile_image)}" alt="" loading="lazy" data-hide-broken>` : SLI.shop;
  return `<button type="button" class="sl-shopcard" data-open-store="${escapeHTML(shop.username || "")}"><span class="sl-cover"><i aria-hidden="true">${escapeHTML(String(name).slice(0, 1).toUpperCase())}</i>${cover}${place ? `<em class="sl-where">${SLI.pin}<span>${escapeHTML(place)}</span></em>` : ""}</span>
    <span class="sl-shopfoot"><span class="sl-shopav">${avatar}</span><span class="sl-shoptext"><strong>${escapeHTML(name)}${verifiedBadgeHTML(shop.is_verified, true)}</strong>${slStars(shop)}</span></span></button>`;
}
async function slNearbyStrip() {
  const holder = document.getElementById("sl-nearby"); if (!holder) return;
  let shops = [], title = "Nearby Shops", tab = "nearby";
  try {
    if (searchGeo) {
      const d = await apiRequest("/api/search", { method: "POST", body: JSON.stringify({ q: "shops near me", limit: 1, ...searchGeo }) });
      shops = slShopsFrom(d).sort((x, y) => (x.distance_km ?? 1e9) - (y.distance_km ?? 1e9));
    }
    if (!shops.length) {
      title = "Shops to explore"; tab = "shops";
      shops = (await apiRequest("/api/traders?q=")).filter(x => Number(x.product_count) > 0).sort((x, y) => Number(y.product_count) - Number(x.product_count));
    }
  } catch (_) { return; }
  if (!shops.length || document.getElementById("sl-input").value.trim() || !document.getElementById("sl-nearby")) return;
  holder.innerHTML = `<div class="cat-head"><h4>${SLI.pin}${title}</h4><button type="button" class="cat-viewall" data-sl-tab="${tab}">See All →</button></div><div class="sl-strip">${shops.slice(0, 8).map(slShopCard).join("")}</div>`;
}
function slSortHTML() {
  const cur = SL_SORTS.find(x => x[0] === SL.sort) || SL_SORTS[0];
  return `<div class="sl-sort"><button type="button" class="sl-sortbtn${SL.sort === "hot" ? " is-hot" : ""}" id="sl-sort-btn" aria-haspopup="true" aria-expanded="false">${SLI[cur[2]]}<span>${cur[1]}</span>${SLI.chev}</button>
    <div class="sl-sortmenu" id="sl-sort-menu" role="menu" hidden>${SL_SORTS.map(([k, l, i]) => `<button type="button" role="menuitemradio" aria-checked="${k === SL.sort}" class="${k === SL.sort ? "is-on" : ""}" data-sl-sort="${k}">${SLI[i]}<span>${l}</span>${k === SL.sort ? SLI.check : ""}</button>`).join("")}</div></div>`;
}
function slRelatedHTML(data) {
  if (SL.hideRelated) return "";
  const shops = slShopsFrom(data).slice(0, 8); if (!shops.length) return "";
  return `<section class="sl-related"><div class="cat-head"><h4>${SLI.shop}Related Shops</h4><button type="button" class="sl-xbtn" data-sl-hide-related aria-label="Hide related shops">${SLI.x}</button></div><div class="sl-strip">${shops.map(slShopCard).join("")}</div></section>`;
}
async function slRender() {
  const body = document.getElementById("sl-body");
  const typed = document.getElementById("sl-input").value.trim();
  document.getElementById("sl-clear").hidden = !document.getElementById("sl-input").value;
  document.getElementById("sl-tabs").hidden = true;
  document.getElementById("search-layer").classList.toggle("is-start", !typed);
  const recent = slRecent();
  const cats = (typeof knownCategories !== "undefined" ? knownCategories : []).slice(0, 12);
  if (typed) {
    const hits = [...new Set([...cats.filter(c => c.toLowerCase().includes(typed.toLowerCase())), ...recent.filter(r => r.toLowerCase().includes(typed.toLowerCase()))])].slice(0, 6);
    body.innerHTML = hits.map(h => `<button class="sl-line" type="button" data-sl-q="${escapeHTML(h)}"><span>⌕</span><span>${escapeHTML(h)}</span></button>`).join("")
      + `<button class="sl-line" type="button" data-sl-q="${escapeHTML(typed)}"><span>⌕</span><span>Search “${escapeHTML(typed)}”</span></button>`
      + `<button class="sl-line" type="button" data-sl-q="${escapeHTML(typed)} near me"><span>⌖</span><span>${escapeHTML(typed)} <b>near me</b></span></button>`;
    return;
  }
  document.getElementById("search-layer").classList.add("is-start");
  body.innerHTML = `<div class="sl-jumpwrap"><h4 class="sl-h">Jump to</h4>
    <div class="sl-jump"><button type="button" class="is-primary" data-sl-tab="categories">${SLI.cat}<span>Categories</span></button><button type="button" data-sl-tab="shops">${SLI.shop}<span>Shops</span></button><button type="button" data-sl-tab="nearby">${SLI.pin}<span>Nearby</span></button></div></div>
    ${recent.length ? `<section class="sl-recentcard"><div class="sl-rhead"><h4>${SLI.clock}Recent Searches</h4><button type="button" id="sl-clear-recent">${SLI.trash}<span>Clear</span></button></div>
      <div class="sl-rchips">${recent.map(r => `<span class="sl-rchip"><button type="button" data-sl-q="${escapeHTML(r)}">${SLI.search}<span>${escapeHTML(r)}</span></button><button type="button" class="sl-x" data-sl-forget="${escapeHTML(r)}" aria-label="Remove ${escapeHTML(r)}">${SLI.x}</button></span>`).join("")}</div></section>` : ""}
    <div id="sl-shop-cats"></div><div id="sl-nearby"></div>`;
  const top = await slLoadCategories();
  const holder = document.getElementById("sl-shop-cats");
  if (holder && top.length && !document.getElementById("sl-input").value.trim()) {
    holder.innerHTML = `<div class="cat-head"><h4>${SLI.cat}Categories</h4><button type="button" class="cat-viewall" data-sl-tab="categories">View All →</button></div>
      <div class="cat-grid">${top.slice(0, categoryTopCount()).map(categoryTileHTML).join("")}</div>`;
  }
  slNearbyStrip();
}
function slPhotoBanner() {
  const p = SL.photo; if (!p) return "";
  const chip = (w, on) => `<button type="button" class="chip${on ? " active" : ""}" data-sl-photo-q="${escapeHTML(w)}">${escapeHTML(w)}</button>`;
  const cat = p.category ? `<button type="button" class="chip${SL.category ? " active" : ""}" data-sl-photo-cat="${escapeHTML(p.category)}">In ${escapeHTML(p.category)}${SL.category ? " ✓" : ""}</button>` : "";
  return `<div class="sl-photo"><p class="sl-sub">📷 Identified as <b>${escapeHTML(p.name)}</b></p><div class="sl-chips">${cat}${p.keywords.map(w => chip(w, w === SL.q)).join("")}</div></div>`;
}
let photoConfig = null;
async function photoSearchStart(file) {
  const bitmap = await new Promise((ok, no) => { const url = URL.createObjectURL(file), img = new Image(); img.onload = () => { URL.revokeObjectURL(url); ok(img); }; img.onerror = () => { URL.revokeObjectURL(url); no(new Error("That file is not a picture.")); }; img.src = url; });
  const k = Math.min(1, 768 / Math.max(bitmap.naturalWidth, bitmap.naturalHeight)), c = document.createElement("canvas");
  c.width = Math.round(bitmap.naturalWidth * k); c.height = Math.round(bitmap.naturalHeight * k);
  c.getContext("2d").drawImage(bitmap, 0, 0, c.width, c.height);
  const blob = await new Promise(r => c.toBlob(r, "image/jpeg", 0.85));
  const form = new FormData(); form.append("image", blob, "photo.jpg");
  return (await apiRequest("/api/photo-search", { method: "POST", body: form })).result;
}
function slSubmit(q, keepPhoto) {
  SL.hideRelated = false; SL.seed = 1 + Math.floor(Math.random() * 1e6);
  if (!keepPhoto) { SL.photo = null; SL.category = ""; SL.visual = null; }
  q = String(q || "").trim();
  document.getElementById("sl-input").value = q;
  if (q) slRemember(q);
  SL.q = q;
  SL.tab = /near\s*me|nearby/i.test(q) ? "nearby" : (SL.mode === "results" && SL.tab !== "nearby" ? SL.tab : "products");
  slRun();
}

/* ---------------------------------------------------------------- events */
document.addEventListener("click", event => {
  const t = event.target.closest ? event.target : null;
  if (!t) return;
  let el;
  if ((el = t.closest("[data-open-search]"))) { openSearchLayer(el.dataset.openSearch || undefined); return; }
  // Opening a product or a shop from inside the layer: close it, the normal handlers then open the page.
  if (!document.getElementById("search-layer").hidden && t.closest("[data-open-product], [data-open-store]") && !t.closest("[data-add-to-cart]")) closeSearchLayer();
  if (t.closest("#sl-back")) { closeSearchLayer(); return; }
  if (t.closest("#sl-go")) { slSubmit(document.getElementById("sl-input").value); return; }
  if (t.closest("#sl-clear")) { const i = document.getElementById("sl-input"); i.value = ""; SL.mode = "start"; SL.visual = null; SL.photo = null; slRender(); i.focus(); return; }
  if ((el = t.closest("[data-sl-photo-q]"))) { SL.category = ""; slSubmit(el.dataset.slPhotoQ, true); return; }
  if ((el = t.closest("[data-sl-photo-cat]"))) { SL.category = SL.category ? "" : el.dataset.slPhotoCat; slRun(); return; }
  if ((el = t.closest("[data-sl-q]"))) { slSubmit(el.dataset.slQ); return; }
  if ((el = t.closest("[data-sl-tab]"))) { SL.tab = el.dataset.slTab; SL.mode = "results"; slRun(); return; }
  if ((el = t.closest("[data-sl-category]"))) { closeSearchLayer(); showPage("home"); selectCategory(el.dataset.slCategory); document.getElementById("marketplace")?.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
  if ((el = t.closest("[data-sl-forget]"))) { slSaveRecent(slRecent().filter(x => x !== el.dataset.slForget)); slRender(); return; }
  if (t.closest("#sl-clear-recent")) { slSaveRecent([]); slRender(); return; }
  if ((el = t.closest("[data-sl-sort]"))) { SL.sort = el.dataset.slSort; SL.seed = 1 + Math.floor(Math.random() * 1e6); slRun(); return; }
  if (t.closest("#sl-sort-btn")) { const m = document.getElementById("sl-sort-menu"), b = document.getElementById("sl-sort-btn"); m.hidden = !m.hidden; b.setAttribute("aria-expanded", String(!m.hidden)); return; }
  if (!t.closest(".sl-sort")) { const m = document.getElementById("sl-sort-menu"); if (m && !m.hidden) { m.hidden = true; document.getElementById("sl-sort-btn")?.setAttribute("aria-expanded", "false"); } }
  if (t.closest("[data-sl-hide-related]")) { SL.hideRelated = true; t.closest(".sl-related")?.remove(); return; }
  if (t.closest("#sl-more")) { t.closest("#sl-more").disabled = true; slRun(true); return; }
  if ((el = t.closest("[data-sl-locate]"))) {
    if (!navigator.geolocation) { showToast("This browser can't share your location."); return; }
    el.disabled = true;
    navigator.geolocation.getCurrentPosition(
      p => { searchGeo = { lat: p.coords.latitude, lng: p.coords.longitude }; slRun(); },
      () => { el.disabled = false; showToast("We couldn't get your location. You can allow it in your browser, or save an address in your account."); },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
    return;
  }
  if ((el = t.closest("[data-mode]"))) { setMode(el.dataset.mode); return; }
  if (t.closest("#wishlist-notify")) { logInterest("wishlist", "notify"); showToast("Thanks! We'll let you know when Wishlist is ready."); t.closest("#wishlist-notify").disabled = true; return; }
  if (t.closest("#services-notify")) { logInterest("services", "notify"); showToast("Thanks! We'll let you know when Services is ready."); t.closest("#services-notify").disabled = true; }
});
document.getElementById("sl-input").addEventListener("input", () => { SL.mode = "start"; slRender(); });
document.getElementById("sl-input").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); slSubmit(e.target.value); } });
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !document.getElementById("search-layer").hidden) closeSearchLayer();
  const tag = (e.target.tagName || "").toLowerCase();
  if (e.key === "/" && !["input", "textarea", "select"].includes(tag) && !e.target.isContentEditable && document.getElementById("search-layer").hidden && activePage === "home") { e.preventDefault(); openSearchLayer(); }
});

/* ---------------------------------------------------------------- Mart / Services switch + coming-soon page */
function setMode(mode) { if (mode === "services") showPage("services"); else showPage("home"); }
function syncModeSwitch(page) {
  document.querySelectorAll(".mode-btn").forEach(b => {
    const on = b.dataset.mode === (page === "services" ? "services" : "mart");
    b.classList.toggle("is-on", on); b.setAttribute("aria-pressed", String(on));
  });
}
function logInterest(kind, action) {
  // Counts only. No account, no location, no search words are sent.
  apiRequest(`/api/interest/${kind}`, { method: "POST", body: JSON.stringify({ action }) }).catch(() => {});
}
function onWishlistOpen() { logInterest("wishlist", "view"); const b = document.getElementById("wishlist-notify"); if (b) b.disabled = false; }
function onServicesOpen() { logInterest("services", "view"); const b = document.getElementById("services-notify"); if (b) b.disabled = false; }

/* ---------------------------------------------------------------- admin: interest chart */
async function loadAdminInterest(pane) {
  pane = pane || document.getElementById("admin-pane-interest");
  pane.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const d = await apiRequest("/api/admin/interest?days=30");
    const n = d.series.length, max = Math.max(5, ...d.series.map(s => Math.max(s.services, s.wishlist)));
    const W = 720, H = 220, pl = 34, pb = 24, bw = (W - pl) / n, plot = H - pb - 10;
    const bars = d.series.map((s, i) => {
      const x = pl + i * bw, h1 = s.services / max * plot, h2 = s.wishlist / max * plot;
      return `<rect x="${x + 1}" y="${H - pb - h1}" width="${Math.max(1, bw / 2 - 1.5)}" height="${h1}" rx="2" fill="var(--tl-blue-bright)"><title>${s.day}: Services ${s.services}</title></rect>`
        + `<rect x="${x + bw / 2}" y="${H - pb - h2}" width="${Math.max(1, bw / 2 - 1.5)}" height="${h2}" rx="2" fill="var(--tl-gold)"><title>${s.day}: Wishlist ${s.wishlist}</title></rect>`
        + (i % 5 === 0 || i === n - 1 ? `<text x="${x + bw / 2}" y="${H - 7}" font-size="9" text-anchor="middle" fill="var(--tl-muted)">${s.day.slice(5)}</text>` : "");
    }).join("");
    const grid = [0, .5, 1].map(f => `<line x1="${pl}" x2="${W}" y1="${H - pb - f * plot}" y2="${H - pb - f * plot}" stroke="var(--tl-line)"/><text x="0" y="${H - pb - f * plot + 3}" font-size="9" fill="var(--tl-muted)">${Math.round(max * f)}</text>`).join("");
    const tot = d.totals;
    pane.innerHTML = `<section class="panel-list"><h2>Coming-soon interest</h2><p class="muted">How many times people opened Services and Wishlist in the last ${d.days} days. Totals only: no names, no locations.</p>
      <div class="interest-stats"><div><strong>${tot.services.views}</strong><small>Services opens</small></div><div><strong>${tot.services.notifies}</strong><small>Services “tell me” taps</small></div><div><strong>${tot.wishlist.views}</strong><small>Wishlist opens</small></div><div><strong>${tot.wishlist.notifies}</strong><small>Wishlist “tell me” taps</small></div></div>
      <svg viewBox="0 0 ${W} ${H}" class="interest-chart" role="img" aria-label="Opens per day">${grid}${bars}</svg>
      <p class="interest-legend"><span><i style="background:var(--tl-blue-bright)"></i>Services</span><span><i style="background:var(--tl-gold)"></i>Wishlist</span></p></section>`;
  } catch (error) { pane.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

document.addEventListener("DOMContentLoaded", () => { if (window.Staff) window.Staff.register("interest", pane => loadAdminInterest(pane)); });

/* Icon buttons: if the PNG exists it replaces the built-in drawing; if not, the drawing stays. */
(function () {
  const settle = img => { const b = img.closest(".icon-btn"); if (!b) return; if (img.complete && img.naturalWidth > 0) b.classList.add("has-img"); else if (img.complete) img.remove(); };
  const photoInput = document.createElement("input");
  photoInput.type = "file"; photoInput.accept = "image/*"; photoInput.hidden = true; document.body.appendChild(photoInput);
  document.addEventListener("click", async e => {
    const button = e.target.closest?.("#photo-search-button, #sl-photo"); if (!button) return;
    try { photoConfig = await apiRequest("/api/photo-search/config"); } catch (error) { photoConfig = { enabled: false }; }
    if (!photoConfig.enabled) { showToast("Photo search is coming soon. You will be able to snap or choose a picture to find similar products."); return; }
    if (typeof currentUser === "undefined" || !currentUser) { showToast("Please sign in to search by photo."); return; }
    photoInput.value = ""; photoInput.click();
  });
  photoInput.addEventListener("change", async () => {
    const file = photoInput.files && photoInput.files[0]; if (!file) return;
    showToast("Looking at your photo…");
    try {
      const r = await photoSearchStart(file);
      if (r.mode === "visual") {                                      // the shop's look-alike engine answered with products
        SL.photo = null; SL.category = ""; SL.visual = { products: r.products || [] };
        openSearchLayer("products", ""); return;
      }
      if (!r.is_product) { showToast("We could not see a product in that photo. Try a closer, clearer picture."); return; }
      const words = [r.name, ...r.keywords.filter(w => w.toLowerCase() !== r.name.toLowerCase())];
      openSearchLayer("products", r.name);
      SL.photo = { name: r.name, category: r.category, keywords: words.slice(0, 5), spare: words.slice(1, 4) };
      SL.category = ""; slRun();
    } catch (error) { showToast(error.message); }
  });
  document.addEventListener("load", e => { if (e.target.matches?.("img[data-icon-img]")) settle(e.target); }, true);
  document.addEventListener("error", e => { if (e.target.matches?.("img[data-icon-img]")) e.target.remove(); }, true);
  document.addEventListener("DOMContentLoaded", () => document.querySelectorAll("img[data-icon-img]").forEach(settle));
})();
