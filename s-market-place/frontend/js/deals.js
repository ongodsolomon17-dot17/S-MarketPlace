"use strict";
/* ============================================================================
   deals.js — FAST FINGER: short, time-limited price-slash deals.

   • Everyone can see the deals, each with a live countdown.
   • Buyers (and guests) can add a live deal to their cart and check out before the countdown ends.
   • Traders can post a deal (with how many are available), edit it, mark it "Sold", or delete it.
   • An ended or sold deal can be reactivated by its trader while it is still listed.
   • When the countdown reaches zero the deal shows "Ended". Ended and sold deals
     stay visible for 24 hours, then the SERVER deletes them (see backend/deal_service.py).
   ============================================================================ */

let dealTimer = null;   // the 1-second ticker that updates the countdowns (runs only while this screen is open)
let dealFilter = "all";         // "all" or "mine" (only offered to a trader who has posted a deal)
let dealsById = {};             // what is on screen, so "Edit" can fill the form
let editingDeal = null;         // the deal being edited or reactivated (null while posting a new one)
let reactivatingDeal = false;
let dealRenderTicket = 0;
let dealQuery = "";             // the search box on the Fast Finger screen
let dealCategory = "";          // the category chip that is switched on ("" = all)

/* ----------------------------------------------------------------------------
   The Fast Finger screen
   ---------------------------------------------------------------------------- */
/** One deal card. `deal.status` is "live", "ended" or "sold" (decided by the server). */
function dealCardHTML(deal) {
  const live = deal.status === "live";
  const isOwner = Boolean(currentUser && currentUser.role === "trader" && currentUser.id === deal.trader_id);
  const image = imageURL(deal.image);
  const label = deal.status === "sold" ? "Sold" : "Ended";
  // The countdown element carries the exact moment it ends (browser clock), so the ticker can just subtract.
  const endsAt = Date.now() + deal.seconds_left * 1000;

  // Everyone except the trader who posted it can add a live deal to their cart.
  const addButton = isOwner ? "" : `
    <button class="small-add" type="button" data-add-deal-to-cart="${deal.id}" ${live ? "" : "disabled"}>${live ? "Add to cart" : label}</button>`;

  const timer = live
    ? `<span class="deal-timer" data-deal-end="${endsAt}">⏱ ${formatCountdown(deal.seconds_left)}</span>`
    : `<span class="deal-timer is-over">${label}</span>`;

  const ownerButtons = isOwner ? `
    <div class="deal-owner-actions">
      <button class="outline-button" type="button" data-deal-edit="${deal.id}">Edit</button>
      ${live ? "" : `<button class="primary-button" type="button" data-deal-reactivate="${deal.id}">Reactivate</button>`}
      ${deal.status !== "sold" ? `<button class="outline-button" type="button" data-deal-sold="${deal.id}">Mark as sold</button>` : ""}
      <button class="remove-button" type="button" data-deal-delete="${deal.id}">Delete</button>
    </div>
    ${live ? "" : '<small class="muted">Removed 24 hours after it finished. Reactivate it before then.</small>'}` : "";

  return `
    <article class="product-card deal-card is-${deal.status}">
      <div class="product-image-wrap" data-open-deal="${deal.id}" role="button" tabindex="0" aria-label="Open ${escapeHTML(deal.title)}">
        ${image
          ? `<img class="product-image" src="${escapeHTML(image)}" alt="${escapeHTML(deal.title)}" loading="lazy" data-hide-broken>`
          : '<div class="image-placeholder"><img src="icons/fast-time.png" alt="" width="30" height="30"><small>Fast Finger</small></div>'}
        ${live ? `<span class="availability">${Number(deal.quantity)} left</span>` : ""}
        ${ribbonHTML(deal)}
        ${live ? "" : `<span class="deal-stamp">${label}</span>`}
      </div>
      <div class="product-details">
        <p class="product-category">${escapeHTML(deal.category || "General")} · <button class="inline-store-link" type="button" data-open-store="${escapeHTML(deal.trader_username)}">${escapeHTML(deal.store_name || "Trader shop")}</button></p>
        <h3 data-open-deal="${deal.id}" role="button" tabindex="0">${escapeHTML(deal.title)}</h3>
        <p class="product-description" data-open-deal="${deal.id}">${escapeHTML(deal.description || "A limited-time price slash.")}</p>
        <div class="product-bottom">${priceHTML(deal)}${addButton}</div>
        <div class="deal-timer-row">${timer}</div>
        ${ownerButtons}
      </div>
    </article>`;
}

/** Load and draw the deals (all, or only the trader's own), then start the countdown ticker. */
async function renderDeals() {
  const grid = document.getElementById("deals-grid");
  const ticket = ++dealRenderTicket;
  const trader = currentUser && currentUser.role === "trader";
  if (trader && !traderSubscriptionLoaded) await loadTraderSubscription();
  const canPostDeal = trader && traderHasProAccess();
  // Only traders see the posting action; the server also checks the subscription before saving.
  document.getElementById("deals-actions").innerHTML = trader
    ? '<button class="primary-button" type="button" data-open-deal-editor>Post a deal <span class="pro-badge" data-pro-badge="deals" hidden>✦ PRO</span></button>'
      + (canPostDeal ? "" : '<p class="pro-lock-note">Posting Fast Finger deals is a Pro feature. Choose a plan in your trader account centre.</p>')
    : "";
  updateTraderProIndicators();
  if (!trader) { dealFilter = "all"; document.getElementById("deal-filter").hidden = true; }
  grid.innerHTML = '<p class="muted">Loading deals…</p>';
  try {
    const query = new URLSearchParams();
    if (dealQuery) query.set("q", dealQuery);
    if (dealCategory) query.set("category", dealCategory);
    const [all, own] = await Promise.all([
      apiRequest("/api/deals" + (query.toString() ? `?${query}` : "")),
      trader ? apiRequest("/api/deals?mine=1") : Promise.resolve({ deals: [] })
    ]);
    if (ticket !== dealRenderTicket) return;               // a newer draw has started
    const hasOwn = own.deals.length > 0;
    document.getElementById("deal-filter").hidden = !hasOwn;
    if (!hasOwn) dealFilter = "all";
    document.querySelectorAll("[data-deal-filter]").forEach(tab => tab.setAttribute("aria-selected", String(tab.dataset.dealFilter === dealFilter)));
    const deals = dealFilter === "mine" ? own.deals : all.deals;
    dealsById = Object.fromEntries([...own.deals, ...deals].map(deal => [deal.id, deal]));
    grid.innerHTML = deals.length
      ? deals.map(dealCardHTML).join("")
      : (dealQuery || dealCategory
        ? `<div class="empty-state"><h2>No deals match.</h2><p>Try another word, or clear the category.</p><button class="outline-button" type="button" data-deal-clear>Show all deals</button></div>`
        : '<div class="empty-state"><h2>No deals right now.</h2><p>Check back soon: traders post limited-time price slashes here.</p></div>');
    if (activePage === "deals") startDealTimer();
    loadDealChips();   // the shopper may have left the screen while it loaded
  } catch (error) {
    if (ticket === dealRenderTicket) grid.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

/** Category chips: only categories that have a listed deal, each with its count. */
async function loadDealChips() {
  const row = document.getElementById("deal-category-chips");
  if (!row) return;
  try {
    const { categories } = await apiRequest("/api/deals/categories");
    row.hidden = !categories.length;
    row.innerHTML = [`<button type="button" class="chip${dealCategory ? "" : " is-active"}" data-deal-category="">All</button>`,
      ...categories.map(c => `<button type="button" class="chip${dealCategory.toLowerCase() === c.name.toLowerCase() ? " is-active" : ""}" data-deal-category="${escapeHTML(c.name)}">${escapeHTML(c.name)} <small>${c.count}</small></button>`)].join("");
  } catch { row.hidden = true; }
}

function runDealSearch() {
  dealQuery = document.getElementById("deal-search").value.trim();
  renderDeals();
}

document.addEventListener("click", event => {
  const t = event.target.closest?.("#deal-search-button, [data-deal-category], [data-deal-clear]");
  if (!t) return;
  if (t.id === "deal-search-button") { runDealSearch(); return; }
  if (t.dataset.dealClear !== undefined) { dealQuery = ""; dealCategory = ""; document.getElementById("deal-search").value = ""; renderDeals(); return; }
  dealCategory = t.dataset.dealCategory;
  renderDeals();
});
document.addEventListener("keydown", event => {
  if (event.key === "Enter" && event.target.id === "deal-search") { event.preventDefault(); runDealSearch(); }
});
let dealSearchTimer = 0;
document.addEventListener("input", event => {
  if (event.target.id !== "deal-search") return;
  clearTimeout(dealSearchTimer);
  dealSearchTimer = setTimeout(runDealSearch, 400);
});

/* ---- the small sort button: Me / All ---- */
function toggleDealFilterMenu(open) {
  const menu = document.getElementById("deal-filter-menu");
  const show = open === undefined ? menu.hidden : open;
  menu.hidden = !show;
  document.getElementById("deal-filter-button").setAttribute("aria-expanded", String(show));
}

document.addEventListener("click", event => {
  const t = event.target;
  if (!t.closest) return;
  const tab = t.closest("[data-deal-filter]");
  if (tab) { dealFilter = tab.dataset.dealFilter; toggleDealFilterMenu(false); renderDeals(); return; }
  if (t.closest("#deal-filter-button")) { toggleDealFilterMenu(); return; }
  toggleDealFilterMenu(false);
  const edit = t.closest("[data-deal-edit]");
  if (edit) { openDealEditor(dealsById[edit.dataset.dealEdit]); return; }
  const again = t.closest("[data-deal-reactivate]");
  if (again) openDealEditor(dealsById[again.dataset.dealReactivate], true);
});

/* ----------------------------------------------------------------------------
   Countdown ticker
   ---------------------------------------------------------------------------- */
function startDealTimer() {
  stopDealTimer();
  dealTimer = setInterval(tickDeals, 1000);
}

function stopDealTimer() {
  if (dealTimer) { clearInterval(dealTimer); dealTimer = null; }
}

/** Runs every second: refresh each visible countdown, and flip a card to "Ended" when it reaches zero. */
function tickDeals() {
  const now = Date.now();
  document.querySelectorAll("[data-deal-end]").forEach(element => {
    const secondsLeft = (Number(element.dataset.dealEnd) - now) / 1000;
    if (secondsLeft > 0) {
      element.textContent = `⏱ ${formatCountdown(secondsLeft)}`;
      element.classList.toggle("is-urgent", secondsLeft < 300);   // turns red in the last 5 minutes
    } else {
      markDealEnded(element);
    }
  });
}

/** The countdown hit zero while the shopper was watching: grey the card out and stamp it "Ended". */
function markDealEnded(timerElement) {
  const card = timerElement.closest(".deal-card");
  timerElement.removeAttribute("data-deal-end");
  timerElement.classList.remove("is-urgent");
  timerElement.classList.add("is-over");
  timerElement.textContent = "Ended";
  const detail = timerElement.closest("#deal-detail");
  if (detail) {                                             // the preview page: stop selling an ended deal
    detail.querySelectorAll("[data-add-deal-to-cart]").forEach(b => { b.disabled = true; b.textContent = "Ended"; });
    return;
  }
  if (!card) return;
  card.classList.replace("is-live", "is-ended");
  card.querySelector(".product-image-wrap")?.insertAdjacentHTML("beforeend", '<span class="deal-stamp">Ended</span>');
  // The trader who owns it now gets "Reactivate".
  const id = card.querySelector("[data-deal-edit]")?.dataset.dealEdit;
  const deal = id && dealsById[id];
  if (deal) {
    deal.status = "ended";
    deal.seconds_left = 0;
    card.outerHTML = dealCardHTML(deal);
  }
}

/* ----------------------------------------------------------------------------
   Posting, selling and deleting (traders only)
   ---------------------------------------------------------------------------- */
const dealPhoto = createPhotoPicker({
  url: "deal-image", file: "deal-image-file", preview: "deal-image-preview",
  extraFile: "deal-extra-files", extraPreview: "deal-extra-preview", extraCount: "deal-extra-count"
});

/** Fill the deal form's category list (the same categories products use) and show the "type it" box when asked. */
async function loadDealCategoryOptions(selected = "") {
  const select = document.getElementById("deal-category");
  try {
    const { categories } = await apiRequest("/api/categories");
    const names = categories.map(c => c.name);
    if (selected && !names.some(n => n.toLowerCase() === selected.toLowerCase())) names.push(selected);
    select.innerHTML = '<option value="">Choose a category…</option>'
      + names.map(n => `<option value="${escapeHTML(n)}">${escapeHTML(n)}</option>`).join("")
      + `<option value="${NEW_CATEGORY_VALUE}">➕ My category isn't listed — I'll type it</option>`;
    select.value = names.find(n => n.toLowerCase() === selected.toLowerCase()) || "";
  } catch (error) { console.error(error); }
  toggleDealCustomCategory();
}
function toggleDealCustomCategory() {
  const select = document.getElementById("deal-category"), custom = document.getElementById("deal-category-custom");
  const typing = select.value === NEW_CATEGORY_VALUE;
  custom.hidden = !typing;
  custom.required = typing;
  if (typing) custom.focus();
}
document.addEventListener("change", event => { if (event.target.id === "deal-category") toggleDealCustomCategory(); });

/** Open the pop-up: empty to post a new deal, or filled to edit / reactivate one. */
async function openDealEditor(deal = null, reactivate = false) {
  if (!currentUser || currentUser.role !== "trader") { showToast("Only traders can post deals."); return; }
  closeTraderCreatePanel();
  if (!deal || reactivate) {                               // starting a countdown needs an active plan
    if (traderSubscriptionUserId !== currentUser.id || !traderSubscriptionLoaded) await loadTraderSubscription();
    if (!traderHasProAccess()) { showSubscriptionUpgrade("post Fast Finger deals"); return; }
  }
  editingDeal = deal;
  reactivatingDeal = Boolean(deal && reactivate);
  const byId = id => document.getElementById(id);
  byId("deal-form").reset();
  byId("deal-feedback").textContent = "";
  if (deal) {
    byId("deal-title").value = deal.title;
    byId("deal-description").value = deal.description || "";
    byId("deal-original").value = deal.original_price;
    const percent = Math.round((1 - deal.price / deal.original_price) * 100);
    byId("deal-percent").value = Math.min(95, Math.max(1, percent));
    byId("deal-quantity").value = Math.max(1, Number(deal.quantity) || 1);
    // remember what was filled in, so unchanged prices and stock are left exactly as they are
    ["deal-original", "deal-percent", "deal-quantity"].forEach(id => { byId(id).dataset.was = byId(id).value; });
  }
  dealPhoto.load(deal ? deal.image : "", deal ? deal.extra_images || [] : []);
  await loadDealCategoryOptions(deal ? deal.category : "");
  byId("deal-title-heading").textContent = !deal ? "Post a deal" : reactivate ? "Reactivate deal" : "Edit deal";
  byId("deal-save").textContent = !deal ? "Post deal" : reactivate ? "Reactivate" : "Save changes";
  byId("deal-duration-field").hidden = Boolean(deal) && !reactivate;
  refreshSlashPreview("deal");
  byId("deal-overlay").hidden = false;
}

function closeDealEditor() {
  document.getElementById("deal-overlay").hidden = true;
  editingDeal = null;
  reactivatingDeal = false;
}

/** Post, edit or reactivate. The server works out the end time from the chosen duration. */
async function saveDeal(event) {
  event.preventDefault();
  const feedback = document.getElementById("deal-feedback");
  const byId = id => document.getElementById(id);
  const changed = id => byId(id).value !== byId(id).dataset.was;
  const deal = editingDeal, reactivate = reactivatingDeal;

  const chosen = byId("deal-category").value;
  const category = chosen === NEW_CATEGORY_VALUE ? byId("deal-category-custom").value.trim() : chosen;
  if (!category) { feedback.textContent = "Choose a category, or type your own."; return; }
  const data = {
    title: byId("deal-title").value.trim(),
    description: byId("deal-description").value.trim(),
    category
  };
  if (!deal || changed("deal-original") || changed("deal-percent")) {
    const slash = readSlash("deal");   // original price + percent off → the deal price
    if (slash.error) { feedback.textContent = slash.error; return; }
    data.original_price = slash.original;
    data.price = slash.price;
  }
  if (!deal || reactivate || changed("deal-quantity")) data.quantity = Number(byId("deal-quantity").value);   // how many can be bought at the deal price
  if (!deal || reactivate) data.duration_minutes = Number(byId("deal-duration").value);

  const button = byId("deal-save");
  button.disabled = true;
  try {
    Object.assign(data, await dealPhoto.save());            // upload the pictures first, then save their links (image + extra_images)
    const url = !deal ? "/api/trader/deals" : reactivate ? `/api/trader/deals/${deal.id}/reactivate` : `/api/trader/deals/${deal.id}`;
    const result = await apiRequest(url, { method: deal && !reactivate ? "PATCH" : "POST", body: JSON.stringify(data) });
    closeDealEditor();
    showToast(result.message);
    renderDeals();
  } catch (error) {
    feedback.textContent = error.message;
  }
  button.disabled = false;
}

/** Mark a deal as sold (the countdown stops and the deal shows "Sold"). */
async function markDealSold(id) {
  try {
    const result = await apiRequest(`/api/trader/deals/${id}/sold`, { method: "POST", body: JSON.stringify({}) });
    showToast(result.message);
  } catch (error) {
    showToast(error.message);
  }
  renderDeals();
}

/** Delete a deal right away. */
async function deleteDeal(id) {
  if (!(await confirmDanger({ title: "Delete this deal?", message: "Buyers will no longer be able to buy it." }))) return;
  try {
    const result = await apiRequest(`/api/trader/deals/${id}`, { method: "DELETE" });
    showToast(result.message);
  } catch (error) {
    showToast(error.message);
  }
  renderDeals();
}


/* ----------------------------------------------------------------------------
   One deal (the preview page): same layout as a product page
   ---------------------------------------------------------------------------- */
function dealDetailHTML(deal) {
  const live = deal.status === "live";
  const isOwner = Boolean(currentUser && currentUser.role === "trader" && currentUser.id === deal.trader_id);
  const label = deal.status === "sold" ? "Sold" : "Ended";
  const endsAt = Date.now() + deal.seconds_left * 1000;
  const timer = live ? `<span class="deal-timer" data-deal-end="${endsAt}">⏱ ${formatCountdown(deal.seconds_left)}</span>` : `<span class="deal-timer is-over">${label}</span>`;
  const media = galleryHTML({ name: deal.title, image: deal.image, extra_images: deal.extra_images });
  return `
    <div class="detail-media">${media}${ribbonHTML(deal)}${live ? "" : `<span class="deal-stamp">${label}</span>`}</div>
    <div class="detail-info">
      <p class="product-category">${escapeHTML(deal.category || "General")} · <button class="inline-store-link" type="button" data-open-store="${escapeHTML(deal.trader_username)}">${escapeHTML(deal.store_name || "Trader shop")}</button>${verifiedBadgeHTML(deal.trader_verified, true)}</p>
      <h1 class="detail-title">${escapeHTML(deal.title)}</h1>
      <div class="detail-price">${priceHTML(deal)}</div>
      <div class="deal-timer-row">${timer}</div>
      <span class="availability inline ${live ? "" : "sold-out"}">${live ? `${Number(deal.quantity)} left at this price` : label}</span>
      <p class="detail-description">${escapeHTML(deal.description || "A limited-time price slash.")}</p>
      <div class="hero-actions">
        ${isOwner ? "" : `<button class="primary-button" type="button" data-add-deal-to-cart="${deal.id}" ${live ? "" : "disabled"}>${live ? "Add to cart" : label}</button>`}
        <button class="outline-button" type="button" data-open-store="${escapeHTML(deal.trader_username)}">Visit shop →</button>
        <button class="outline-button" type="button" data-share-deal="${deal.id}" data-share-name="${escapeHTML(deal.title)}">↗ Share</button>
      </div>
      <p class="muted deal-detail-note">Fast Finger deals end when the timer runs out or the stock is gone.</p>
    </div>`;
}

async function openDeal(id) {
  id = Number(id);
  const holder = document.getElementById("deal-detail"), more = document.getElementById("related-deals");
  openDealId = id;
  showPage("deal");
  holder.innerHTML = '<p class="muted">Loading…</p>';
  more.innerHTML = "";
  try {
    const { deal, related } = await apiRequest(`/api/deals/${id}`);
    if (openDealId !== id) return;
    dealsById[deal.id] = deal;
    related.forEach(r => { dealsById[r.id] = r; });
    holder.innerHTML = dealDetailHTML(deal);
    more.innerHTML = related.length ? related.map(dealCardHTML).join("") : '<p class="muted">No other live deals right now.</p>';
    if (activePage === "deal") startDealTimer();
  } catch (error) {
    holder.innerHTML = `<div class="empty-state"><h2>Deal not available</h2><p>${escapeHTML(error.message)}</p><button class="outline-button" type="button" data-back>← Back</button></div>`;
  }
}

document.addEventListener("click", async event => {
  const share = event.target.closest?.("[data-share-deal]");
  if (!share) return;
  const link = `${location.origin}${location.pathname}?deal=${Number(share.dataset.shareDeal)}`;
  try {
    if (navigator.share) await navigator.share({ title: share.dataset.shareName, url: link });
    else { await navigator.clipboard.writeText(link); showToast("Link copied."); }
  } catch { /* the shopper closed the share sheet */ }
});
