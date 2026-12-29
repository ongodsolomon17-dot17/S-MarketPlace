"use strict";
/* ============================================================================
   products.js — everything shoppers browse:
     • product cards (description limited to 2 lines)
     • the home screen: the personalised "For you" feed, category chips, search
     • the product detail block that opens when a shopper taps an image or description
     • trader shop pages
   ============================================================================ */

const PAGE_SIZE = 24;   // products loaded per page ("Load more" fetches the next page)

/* ----------------------------------------------------------------------------
   Product card
   Tapping the picture, name or description opens the full product block.
   ---------------------------------------------------------------------------- */
/** One slim row: the delivery icon first (paid or free), then the price-slash percentage. Details are in the tooltip and for screen readers. */
function deliveryFlagsHTML(product) {
  const fee = Number(product.delivery_fee) > 0;
  const text = fee ? (product.delivery_kind === "per_km" ? formatPrice(product.delivery_per_km) + " per km (your location)" : product.dynamic_delivery ? "Paid delivery" : (Number(product.delivery_fee) < 1 ? "Paid delivery" : formatPrice(product.delivery_fee) + " delivery")) : "Free delivery";
  return `<span class="delivery-flags ${fee ? "has-fee" : "is-free"}"><span class="delivery-tag ${fee ? "has-fee" : "is-free"}" title="${escapeHTML(text)}"><img class="delivery-icon" src="icons/delivery-${fee ? "paid" : "free"}.png" alt="" width="40" height="18"><span class="vh">${escapeHTML(text)}</span></span>${availabilityHTML(product)}</span>`;
}

function offChipHTML(product) {
  const off = product.original_price && Number(product.original_price) > Number(product.price) ? (product.discount_percent || discountPercent(product.original_price, product.price)) : 0;
  return off ? `<span class="off-chip" title="Price cut">-${off}%</span>` : "";
}

function availabilityHTML(product) {
  const vacation = Boolean(product.on_vacation);
  const available = Boolean(product.available) && !vacation;
  return `<span class="availability ${available ? "" : "sold-out"}">${vacation ? "On vacation" : stockLabel(product)}</span>`;
}

function productCardHTML(product) {
  const vacation = Boolean(product.on_vacation);
  const available = Boolean(product.available) && !vacation;
  const image = imageURL(product.image);
  const shopLink = `<button class="inline-store-link" type="button" data-open-store="${escapeHTML(product.trader_username || "")}">${escapeHTML(product.store_name || "Trader shop")}</button>`;
  return `
    <article class="product-card">
      <div class="product-image-wrap" data-open-product="${product.id}" role="button" tabindex="0" aria-label="View ${escapeHTML(product.name)}">
        ${offChipHTML(product)}
        ${likeButtonHTML(product, true)}
        ${product.is_hot ? '<img class="hot-badge" src="icons/hot-fire.png" alt="Hot" title="Hot right now" width="16" height="19">' : ""}
        ${image
          ? `<img class="product-image" src="${escapeHTML(image)}" alt="${escapeHTML(product.name)}" loading="lazy" data-hide-broken>`
          : '<div class="image-placeholder">✦<small>No photo</small></div>'}
        <button class="add-button" type="button" data-add-to-cart="${product.id}" aria-label="Add ${escapeHTML(product.name)} to cart" ${available ? "" : "disabled"}>+</button>
      </div>
      <div class="product-details">
        <p class="product-category">${escapeHTML(product.category)} · ${shopLink}</p>
        <h3 data-open-product="${product.id}">${escapeHTML(product.name)}</h3>
        <p class="product-description" data-open-product="${product.id}">${escapeHTML(product.description || "Tap to see the details.")}</p>
        <div class="product-bottom">
          ${priceHTML(product)}
          ${deliveryFlagsHTML(product)}
          <button class="small-add" type="button" data-add-to-cart="${product.id}" ${available ? "" : "disabled"}>${available ? "Add to bag" : vacation ? "On vacation" : "Sold out"}</button>
        </div>
        <div class="product-social">${ratingChipHTML(product)}${saveButtonHTML(product)}${shareButtonHTML(product)}</div>
      </div>
    </article>`;
}

/* ----------------------------------------------------------------------------
   Home screen state
   Two modes share the same grid:
     • feed mode    — nothing typed, no category chosen → the personalised "For you" feed
     • results mode — a search and/or a category → normal, relevance-ordered results
   ---------------------------------------------------------------------------- */
const home = {
  seed: newSeed(),   // a new seed reshuffles the feed; the same seed keeps "Load more" consistent
  offset: 0,         // how many products are already on screen
  category: "",      // "" = no category chosen
  view: "",          // "" = the usual feed/categories, "hot" = the Hot tab, "communities" = the Communities tab (coming soon)
  lastScope: "",     // which Hot heading (city / state / country) the grid ended on, so "Load more" continues under the right one
  query: "",         // text in the search box
  sort: "random",    // "random" (the default mix) or "new" (newest first)
  ticket: 0          // lets us ignore slow answers to outdated requests
};

function newSeed() {
  return Math.random().toString(36).slice(2, 10);
}

/** On the Shops tab the shop search bar takes the marketplace search box's place (and sticks with it). */
function placeShopSearch(on) {
  const label = document.querySelector("#trader-finder .list-search, #home-sticky > .list-search");
  const sticky = document.getElementById("home-sticky"), panel = document.getElementById("trader-finder-panel");
  if (!label || !sticky || !panel) return;
  if (on && label.parentElement !== sticky) sticky.appendChild(label);
  else if (!on && label.parentElement === sticky) panel.insertBefore(label, panel.firstChild);
  window.homeNavMeasure?.();
}

function isFeedMode() {
  return !home.category && !home.query && !home.view;
}

/** Update the heading above the grid and the highlighted category chip. */
function updateHomeHeading() {
  const eyebrow = document.getElementById("feed-eyebrow");
  const title = document.getElementById("feed-title");
  if (home.view === "hot" && !home.query) {
    eyebrow.textContent = "TRENDING NOW"; title.textContent = "Hot";
  } else if (home.view === "shops" && !home.query) {
    eyebrow.textContent = "FIND A SHOP"; title.textContent = "Shops";
  } else if (home.view === "communities" && !home.query) {
    eyebrow.textContent = "BY PLACE AND SHOP TYPE"; title.textContent = "Communities";
  } else if (isFeedMode()) {
    eyebrow.textContent = home.sort === "new" ? "JUST LISTED" : "PICKED FOR YOU";
    title.textContent = home.sort === "new" ? "New arrivals" : "For you";
  } else if (home.query) {
    eyebrow.textContent = "SEARCH RESULTS";
    title.textContent = `Results for “${home.query}”${home.category ? ` in ${home.category}` : ""}`;
  } else {
    eyebrow.textContent = "CATEGORY";
    title.textContent = home.category;
  }
  const specialView = Boolean(home.view) && !home.query;       // Hot and Communities have their own order: no Random/New, no reshuffle
  document.querySelectorAll("#refresh-feed-button, #nav-refresh-button").forEach(b => { b.hidden = Boolean(home.query); });
  document.querySelector(".home-sort").hidden = specialView;
  document.getElementById("open-categories").hidden = specialView && home.view === "shops";
  document.getElementById("home-sort-label").textContent = home.sort === "new" ? "New" : "Random";
  document.querySelectorAll("[data-home-sort]").forEach(option => {
    const active = option.dataset.homeSort === home.sort;
    option.classList.toggle("is-active", active);
    option.setAttribute("aria-checked", String(active));
  });
  document.querySelectorAll("#category-chips .chip").forEach(chip => {
    const active = chip.dataset.homeView !== undefined ? chip.dataset.homeView === home.view && !home.category
      : !home.view && chip.dataset.category === home.category;
    chip.classList.toggle("is-active", active);
  });
}

/**
 * Load the grid on the home screen. Pass `true` to add the next page below what is
 * already shown ("Load more"); otherwise the grid starts again from the top.
 */
let searchGeo = null;   // the shopper's GPS point for this visit only: kept in memory, never saved or put in a URL

/** Hashtag chips (tap one to search it). */
function hashtagChipsHTML(tags) {
  const list = (tags || []).filter(Boolean);
  return list.length ? `<p class="hashtag-row">${list.map(tag => `<button type="button" class="hashtag-chip" data-hashtag="${escapeHTML(tag)}">#${escapeHTML(tag)}</button>`).join("")}</p>` : "";
}

/** Shops that match a search, in geographic sections: nearest area, nearby areas, city, state, other states. */
function renderSearchShops(data) {
  const box = document.getElementById("search-shops");
  if (!box) return;
  if (!data || !data.shop_sections.length && !data.needs_location) { box.innerHTML = ""; return; }
  const where = data.location.known
    ? `<p class="search-where muted">📍 Using ${data.location.source === "gps" ? "your current location" : "your saved address"}${data.location.city ? ` (${escapeHTML(data.location.city)})` : ""}.</p>`
    : "";
  const ask = data.needs_location
    ? `<div class="search-locate"><p class="muted">Add your location to see the shops closest to you first.</p><button type="button" class="outline-button" data-use-my-location>📍 Use my location</button></div>`
    : "";
  const shopCard = shop => {
    const items = Number(shop.matched_products) || 0;
    const place = [shop.area, shop.city].filter(Boolean).join(", ");
    return `<article class="search-shop" data-open-store="${escapeHTML(shop.username)}" tabindex="0" role="link">
      <div class="search-shop-top"><span class="trader-avatar" aria-hidden="true">${shop.profile_image ? `<img src="${escapeHTML(shop.profile_image)}" alt="" class="avatar-image">` : escapeHTML((shop.store_name || "S").slice(0, 1).toUpperCase())}</span>
        <div><strong>${escapeHTML(shop.store_name)}${verifiedBadgeHTML(shop.is_verified, true)}</strong>
        <small class="muted">${escapeHTML(place) || "Location not set"}${shop.distance_km !== null ? ` · ${Number(shop.distance_km)} km` : ""}</small></div></div>
      <small>${items} matching ${items === 1 ? "item" : "items"}${shop.hashtags.length ? " · " + shop.hashtags.slice(0, 3).map(t => "#" + escapeHTML(t)).join(" ") : ""}</small>
      ${shop.sample.length ? `<div class="search-shop-thumbs">${shop.sample.map(p => p.image ? `<img src="${escapeHTML(p.image)}" alt="${escapeHTML(p.name)}" loading="lazy" data-remove-broken>` : "").join("")}</div>` : ""}
    </article>`;
  };
  box.innerHTML = `${where}${ask}${data.shop_sections.map(section => `
    <section class="search-section"><h3 class="search-section-title">${escapeHTML(section.title)}</h3>
      <div class="search-shop-row">${section.shops.map(shopCard).join("")}</div></section>`).join("")}`;
}

document.addEventListener("click", event => {
  const chip = event.target.closest?.("[data-hashtag]");
  if (chip) {
    document.getElementById("market-search").value = "#" + chip.dataset.hashtag;
    showPage("home");
    runSearch();
    document.getElementById("marketplace")?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  const locate = event.target.closest?.("[data-use-my-location]");
  if (!locate) return;
  if (!navigator.geolocation) { showToast("This browser can't share your location."); return; }
  locate.disabled = true;
  navigator.geolocation.getCurrentPosition(
    position => { searchGeo = { lat: position.coords.latitude, lng: position.coords.longitude }; loadHome(); },
    () => { locate.disabled = false; showToast("We couldn't get your location. You can allow it in your browser, or save an address in your account."); },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
});

async function loadHome(appendMode) {
  const append = appendMode === true;   // event listeners pass an Event object, which must not count as "append"
  const grid = document.getElementById("market-products");
  const moreButton = document.getElementById("load-more-button");
  const ticket = ++home.ticket;

  if (!append) {
    home.offset = 0;
    grid.innerHTML = '<p class="muted">Finding products…</p>';
    moreButton.hidden = true;
    updateHomeHeading();
  }

  document.body.classList.toggle("comm-view", home.view === "communities" && !home.query);
  const shopsOn = home.view === "shops" && !home.query;
  document.body.classList.toggle("shops-view", shopsOn);
  placeShopSearch(shopsOn);
  if (shopsOn) {            // the old "Find a trader's shop" panel, now opened by the Shops chip
    if (append) return;
    grid.innerHTML = ""; renderSearchShops(null);
    traderFinderOpen = true; document.getElementById("trader-finder-panel").hidden = false; traderFinderLimit = 8;
    loadTraders(); focusIfDesktop(document.getElementById("trader-find-input"));
    return;
  }
  if (home.view === "communities" && !home.query) {
    if (append) return;
    renderSearchShops(null);
    if (typeof renderCommunities === "function") await renderCommunities(grid); else grid.innerHTML = communitiesSoonHTML();
    return;
  }
  try {
    let data;
    if (home.view === "hot" && !home.query) {
      data = await apiRequest(`/api/hot?limit=${PAGE_SIZE}&offset=${home.offset}`);
      if (ticket !== home.ticket) return;
      if (!append) { renderSearchShops(null); home.lastScope = ""; }
      const html = hotGridHTML(data);
      if (append) grid.insertAdjacentHTML("beforeend", html);
      else grid.innerHTML = html || '<div class="empty-state"><h2>Nothing is hot yet.</h2><p>When people start looking at, liking and buying products, the hottest ones show up here. Check back soon.</p></div>';
      home.offset += data.products.length;
      moreButton.hidden = !data.has_more;
      return;
    }
    if (home.query) {
      // A search: understands what AND where (shops near the shopper first); the position goes in the body, never in the URL.
      data = await apiRequest("/api/search", { method: "POST", body: JSON.stringify({
        q: home.query, category: home.category, limit: PAGE_SIZE, offset: home.offset, ...(searchGeo || {}) }) });
      if (ticket !== home.ticket) return;
      if (!append) renderSearchShops(data);
    } else {
      const url = isFeedMode() && home.sort === "random"
        ? `/api/feed?seed=${encodeURIComponent(home.seed)}&limit=${PAGE_SIZE}&offset=${home.offset}`
        : `/api/products?category=${encodeURIComponent(home.category)}&sort=${home.sort}&seed=${encodeURIComponent(home.seed)}&limit=${PAGE_SIZE}&offset=${home.offset}`;
      data = await apiRequest(url);
      if (ticket !== home.ticket) return;   // the shopper searched for something else meanwhile
      if (!append) renderSearchShops(null);
    }

    const html = data.products.map(productCardHTML).join("");
    if (append) {
      grid.insertAdjacentHTML("beforeend", html);
    } else if (html) {
      grid.innerHTML = html;
    } else {
      grid.innerHTML = isFeedMode()
        ? `<div class="empty-state"><h2>No products yet.</h2><p>Be the first to sell on STECH MART.</p>
           <button class="primary-button" type="button" data-open-auth="trader">Open a trader shop</button></div>`
        : '<p class="muted">Nothing matched. Try different words or another category.</p>';
    }
    home.offset += data.products.length;
    moreButton.hidden = !data.has_more;
  } catch (error) {
    if (ticket !== home.ticket) return;
    if (append) showToast(error.message);
    else grid.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

/** Hot products under "Hot in <your city>", then "<your state>", then "<your country>" headings (the server sends them in that order). */
function hotGridHTML(data) {
  const places = data.places || {};
  const heading = scope => ({ city: `🔥 Hot in ${places.city || "your city"}`, state: `🔥 Hot in ${places.state || "your state"}`, country: places.city || places.state ? `🔥 Hot across ${places.country || "your country"}` : `🔥 Hot in ${places.country || "your country"}` })[scope];
  let html = "";
  data.products.forEach(product => {
    const scope = product.hot_scope || "country";
    if (scope !== home.lastScope) { html += `<h3 class="hot-scope">${escapeHTML(heading(scope))}</h3>`; home.lastScope = scope; }
    html += productCardHTML(product);
  });
  return html;
}

function communitiesSoonHTML() {
  return `<div class="soon-card communities-soon"><span class="soon-badge">COMING SOON</span><h2>Communities</h2>
    <p>Find traders by category, right where you are: state, city and neighbourhood. Browse shops and products from your own area. We are building it now.</p>
    <div class="soon-grid"><div><span>🏘</span>Your state &amp; city</div><div><span>🧴</span>Perfumes, fashion, electronics…</div><div><span>📍</span>Shops near you</div></div></div>`;
}

/** The Hot / Communities chips. */
function selectHomeView(view) {
  home.view = view; home.category = ""; home.query = ""; home.sort = "random";
  if (view === "communities" && typeof comm !== "undefined") { comm.screen = "main"; comm.q = ""; comm.offset = 0; }
  home.seed = newSeed();
  loadHome();
}

/** The sort button above the products: Random or New. */
function setHomeSort(sort) {
  home.sort = sort === "new" ? "new" : "random";
  loadHome();
}

function toggleHomeSortMenu(open) {
  const menu = document.getElementById("home-sort-menu");
  const show = open === undefined ? menu.hidden : open;
  menu.hidden = !show;
  document.getElementById("home-sort-button").setAttribute("aria-expanded", String(show));
}

document.addEventListener("click", event => {
  const t = event.target;
  if (!t.closest) return;
  const option = t.closest("[data-home-sort]");
  if (option) { toggleHomeSortMenu(false); setHomeSort(option.dataset.homeSort); return; }
  if (t.closest("#home-sort-button")) { toggleHomeSortMenu(); return; }
  toggleHomeSortMenu(false);
});

/**
 * Draw the category chips: "For you", then up to 4 you looked at lately (newest first), then up to 5 the
 * marketplace views most, then an x that forgets the recent ones.
 */
let knownCategories = [];
let chipTicket = 0;
async function loadCategoryChips() {
  const row = document.getElementById("category-chips");
  const ticket = ++chipTicket;
  try {
    const [{ categories }, tabs] = await Promise.all([apiRequest("/api/categories?used=1"), apiRequest("/api/categories/tabs")]);
    if (ticket !== chipTicket) return;
    knownCategories = categories.map(category => category.name);
    const counts = Object.fromEntries(categories.map(category => [category.name, category.product_count]));
    const chip = (name, recent) => `<button class="chip${recent ? " is-recent" : ""}${home.category === name ? " is-active" : ""}" type="button" data-category="${escapeHTML(name)}">${escapeHTML(name)} <small>${Number(counts[name]) || 0}</small></button>`;
    row.innerHTML = `<button class="chip${home.category || home.view ? "" : " is-active"}" type="button" data-category="">For you</button>`
      + `<button class="chip${home.view === "hot" ? " is-active" : ""}" type="button" data-home-view="hot">Hot</button>`
      + `<button class="chip${home.view === "communities" ? " is-active" : ""}" type="button" data-home-view="communities">Communities</button>`
      + `<button class="chip${home.view === "shops" ? " is-active" : ""}" type="button" data-home-view="shops">Shops</button>`
      + tabs.recent.map(name => chip(name, true)).join("")
      + tabs.popular.map(name => chip(name, false)).join("")
      + (tabs.recent.length ? '<button class="chip-clear" type="button" data-clear-category-tabs aria-label="Clear recently viewed categories" title="Clear recent categories">×</button>' : "");
    updateHomeHeading();
  } catch (error) {
    console.error(error);
  }
}

async function clearCategoryTabs() {
  try {
    await apiRequest("/api/categories/tabs", { method: "DELETE" });
    home.category = "";
    await loadCategoryChips();
    loadHome();
  } catch (error) {
    showToast(error.message);
  }
}

document.addEventListener("click", event => {
  if (event.target.closest?.("[data-clear-category-tabs]")) clearCategoryTabs();
});

/** A chip was tapped: filter by that category ("" goes back to the feed). */
async function selectCategory(name) {
  home.view = "";
  home.category = name;
  loadHome();
  if (name) {
    await trackInteraction("category", { category: name });   // teaches the feed and the tabs what they like
    loadCategoryChips();
  }
}

/** The Search button (or Enter) was pressed. */
function runSearch() {
  home.query = document.getElementById("market-search").value.trim();
  // Searching for a category counts as looking at it.
  const wanted = home.query.toLowerCase();
  const match = wanted.length > 2 && knownCategories.find(name => name.toLowerCase().includes(wanted));
  if (match) Promise.resolve(trackInteraction("category", { category: match })).then(loadCategoryChips);
  loadHome();
  loadTraders();
}

/** Reshuffle the feed with a fresh seed. */
function refreshFeed() {
  document.querySelectorAll("#refresh-feed-button, #nav-refresh-button").forEach(b => { b.classList.remove("is-spinning"); void b.offsetWidth; b.classList.add("is-spinning"); });
  if (home.view === "shops" && !home.query) { traderFinderLimit = 8; loadTraders(); return; }
  if (!home.view) home.seed = newSeed();            // Hot and Communities have their own order: they just reload
  loadHome();
}

/* ----------------------------------------------------------------------------
   Trader shops
   ---------------------------------------------------------------------------- */
/** The finder stays closed until tapped; then it lists shops and can be searched by name or @username. */
let traderFinderOpen = false;
let traderFinderLimit = 8;
async function loadTraders() {
  if (!traderFinderOpen) return;
  const query = (document.getElementById("trader-find-input")?.value || "").trim();
  const target = document.getElementById("trader-results");
  try {
    const traders = await apiRequest(`/api/traders?q=${encodeURIComponent(query)}`);
    // Small one-line rows (like a contacts list) so a big marketplace stays easy to scan; 8 at a time.
    const shown = traders.slice(0, traderFinderLimit);
    target.innerHTML = traders.length
      ? `<div class="shop-list">${shown.map(shopRowHTML).join("")}</div>${traders.length > shown.length ? `<button type="button" class="outline-button shop-list-more" data-more-traders>Show more (${traders.length - shown.length})</button>` : ""}`
      : '<p class="muted">No trader shops matched that search yet.</p>';
  } catch (error) {
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

(function setUpTraderFinder() {
  const toggle = document.getElementById("trader-finder-toggle");
  const panel = document.getElementById("trader-finder-panel");
  const input = document.getElementById("trader-find-input");
  if (!toggle || !panel || !input) return;
  let timer;
  toggle.addEventListener("click", () => {
    traderFinderOpen = !traderFinderOpen;
    panel.hidden = !traderFinderOpen;
    toggle.setAttribute("aria-expanded", String(traderFinderOpen));
    if (traderFinderOpen) { loadTraders(); focusIfDesktop(input); }
  });
  input.addEventListener("input", () => { clearTimeout(timer); traderFinderLimit = 8; timer = setTimeout(loadTraders, 250); });
  document.addEventListener("click", event => { if (event.target.closest?.("[data-more-traders]")) { traderFinderLimit += 8; loadTraders(); } });
})();

/* ----------------------------------------------------------------------------
   Product detail block
   Opens when a shopper taps a product's picture, name or description. The full
   description shows here, and other items are listed underneath.
   ---------------------------------------------------------------------------- */
let returnTo = { page: "home", scroll: 0 };   // where the Back button goes

function productDetailHTML(product) {
  const vacation = Boolean(product.on_vacation);
  const available = Boolean(product.available) && !vacation;
  return `
    <div class="detail-media">${galleryHTML(product)}</div>
    <div class="detail-info">
      <p class="product-category">${escapeHTML(product.category)} · <button class="inline-store-link" type="button" data-open-store="${escapeHTML(product.trader_username || "")}">${escapeHTML(product.store_name || "Trader shop")}</button>${verifiedBadgeHTML(product.trader_verified, true)}</p>
      <h1 class="detail-title">${escapeHTML(product.name)}</h1>
      <div class="detail-price">${priceHTML(product)}</div>
      <p class="delivery-tag ${Number(product.delivery_fee) > 0 ? "has-fee" : "is-free"}">${Number(product.delivery_fee) > 0 ? (product.delivery_kind === "per_km" ? "🚚 " + formatPrice(product.delivery_per_km) + " per km (your location)" : product.dynamic_delivery ? "🚚 Paid delivery · price shown at checkout from your location" : (Number(product.delivery_fee) < 1 ? "🚚 Paid delivery" : "🚚 Delivery " + formatPrice(product.delivery_fee))) : "🚚 Free delivery"}</p>
      ${vacation ? '<p class="vacation-note">🌴 This shop is on vacation and not taking new orders right now.</p>' : ""}<span class="availability inline ${available ? "" : "sold-out"}">${vacation ? "On vacation" : stockLabel(product)}</span>
      ${foldableDescription(product.description || "The trader has not added a description yet.")}
      ${hashtagChipsHTML(product.hashtags)}
      <div class="hero-actions">
        <button class="primary-button" type="button" data-add-to-cart="${product.id}" ${available ? "" : "disabled"}>${available ? "Add to bag" : vacation ? "On vacation" : "Sold out"}</button>
        <button class="outline-button" type="button" data-open-store="${escapeHTML(product.trader_username || "")}">Visit shop →</button>
        <button class="outline-button" type="button" data-share-product="${Number(product.id)}">💬 Share in chat</button>
        ${available || vacation ? "" : `<button class="outline-button" type="button" data-notify-me="${Number(product.id)}">🔔 Tell me when it is back</button>`}
      </div>
      <p class="report-link"><button class="text-button" type="button" data-report-product="${Number(product.id)}">⚑ Report this product</button></p>
      <div class="product-social is-detail">${likeButtonHTML(product)}${saveButtonHTML(product)}${ratingButtonHTML(product)}${shareButtonHTML(product)}</div>
    </div>`;
}

/** How many product cards fit side by side in this grid on this screen. */
function cardsPerRow(grid) {
  const columns = getComputedStyle(grid).gridTemplateColumns.split(" ").filter(size => size.endsWith("px")).length;
  return Math.min(12, Math.max(1, columns || 2));
}

/** Open the product block for `id`, then list related items below it. */
async function openProduct(id) {
  // Opening another product from the product screen (a related item): remember the first one too.
  if (activePage === "product" && openProductId !== null && String(openProductId) !== String(id) && !navRestoring) pushNav(currentNavEntry());
  openProductId = id;
  showPage("product");
  const detail = document.getElementById("product-detail");
  const related = document.getElementById("related-products");
  detail.innerHTML = '<p class="muted">Loading…</p>';
  related.innerHTML = "";
  try {
    const { product } = await apiRequest(`/api/products/${encodeURIComponent(id)}`);
    detail.innerHTML = productDetailHTML(product);
    Promise.resolve(trackInteraction("view", { product_id: product.id })).then(loadCategoryChips);   // feeds the "For you" mix and the tabs
    const more = await apiRequest(`/api/products/${encodeURIComponent(id)}/related?limit=12&row=${cardsPerRow(related)}`);
    if (String(openProductId) !== String(id)) return;       // they opened something else meanwhile
    related.innerHTML = more.products.map(productCardHTML).join("") || '<p class="muted">No other items yet.</p>';
  } catch (error) {
    detail.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

/** Back button on the product block: return to the list at the same scroll position. */
function closeProduct() {
  goBack("home");
}


/* A description shown in 2 lines, with a small arrow to unfold the rest and fold it back. The arrow only appears when the text is longer than 2 lines. */
function foldableDescription(text) {
  return `<div class="fold-desc"><p class="detail-description is-folded">${escapeHTML(text)}</p>
    <button type="button" class="desc-toggle" data-fold-toggle aria-expanded="false" aria-label="Show full description" title="Show full description" hidden>▾</button></div>`;
}
function refreshFoldToggles(root = document) {
  root.querySelectorAll(".fold-desc").forEach(box => {
    const p = box.querySelector(".detail-description"), btn = box.querySelector("[data-fold-toggle]");
    if (!p || !btn || btn.dataset.checked === "1") return;
    if (!p.classList.contains("is-folded")) return;
    btn.hidden = p.scrollHeight <= p.clientHeight + 1;
    btn.dataset.checked = btn.hidden ? "" : "1";
  });
}
new MutationObserver(() => requestAnimationFrame(() => refreshFoldToggles())).observe(document.documentElement, { childList: true, subtree: true });
window.addEventListener("resize", () => document.querySelectorAll("[data-fold-toggle]").forEach(b => { b.dataset.checked = ""; }));
document.addEventListener("click", event => {
  const btn = event.target.closest?.("[data-fold-toggle]");
  if (!btn) return;
  const p = btn.parentElement.querySelector(".detail-description");
  const open = p.classList.toggle("is-folded") === false;
  btn.setAttribute("aria-expanded", String(open));
  btn.textContent = open ? "▴" : "▾";
  const label = open ? "Fold description" : "Show full description";
  btn.setAttribute("aria-label", label); btn.title = label;
});

/* A product opened from search results counts as a "click from search" for its shop (a counter only; nothing about the shopper). */
document.addEventListener("click", event => {
  if (!home.query) return;
  const card = event.target.closest?.("#market-products [data-open-product]");
  if (!card) return;
  const id = Number(card.dataset.openProduct);
  if (id) apiRequest("/api/discovery/click", { method: "POST", body: JSON.stringify({ product_id: id }) }).catch(() => {});
});
