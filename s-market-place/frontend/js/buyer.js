"use strict";
/* ============================================================================
   buyer.js — the buyer's side: Alerts tab with its unread count, the account
   screen, liked products and followed shops.
   ============================================================================ */

const NOTICE_TARGET = { orders: "orders", messages: "chat", "trader-dashboard": "account" };
const NOTICE_ICON = { orders: "📦", messages: "💬", "trader-dashboard": "🏪" };

function showUnreadCount(count) {
  const badge = document.getElementById("nav-notif-count");      // (no bell in the bottom bar any more; the Account screen shows the count)
  if (badge) { badge.textContent = count > 99 ? "99+" : String(count); badge.hidden = !count; }
  const account = document.querySelector('.bottom-nav [data-page-link="account"]');
  if (account) account.classList.toggle("has-unread", count > 0);
}

/** The bell is for buyers (traders have notifications in their account centre). */
async function refreshNotificationBadge() {
  const buyer = Boolean(currentUser && currentUser.role === "buyer");
  if (!buyer) { showUnreadCount(0); return; }
  try {
    const { unread } = await apiRequest("/api/notifications");
    showUnreadCount(unread);
  } catch (_) { /* try again at the next tick */ }
}

async function loadNotificationsPage() {
  const target = document.getElementById("notifications-content");
  if (!currentUser) { target.innerHTML = guestPromptHTML(); return; }
  target.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const { notifications, unread } = await apiRequest("/api/notifications");
    showUnreadCount(unread);
    target.innerHTML = notifications.length ? (unread ? '<button type="button" class="text-button" data-mark-notifications-read>Mark all as read</button>' : "") + notifications.map(note => `
      <button type="button" class="notice-card${note.is_read ? "" : " is-new"}" data-notice-link="${escapeHTML(NOTICE_TARGET[note.link] || "")}">
        <span class="notice-icon" aria-hidden="true">${NOTICE_ICON[note.link] || "🔔"}</span>
        <span class="notice-copy"><strong>${escapeHTML(note.title)}</strong><span>${escapeHTML(note.body)}</span><small>${escapeHTML(formatDate(note.created_at))}</small></span>
      </button>`).join("")
      : '<div class="empty-state"><h2>You are all caught up.</h2><p>Updates about your orders, messages and reports appear here.</p></div>';
  } catch (error) {
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

let likedLoaded = 0;
document.addEventListener("click", async event => {
  const more = event.target.closest?.("[data-liked-more]");
  if (!more) return;
  more.disabled = true;
  try {
    const { products, has_more } = await apiRequest(`/api/likes/products?offset=${likedLoaded}`);
    likedLoaded += products.length;
    more.insertAdjacentHTML("beforebegin", products.map(productCardHTML).join(""));
    if (has_more) more.disabled = false; else more.remove();
  } catch (error) { showToast(error.message); more.disabled = false; }
});

async function loadLikedPage() {
  const target = document.getElementById("liked-content");
  if (!currentUser) { target.innerHTML = guestPromptHTML(); return; }
  target.innerHTML = skeletonHTML(3);
  try {
    const { products, has_more } = await apiRequest("/api/likes/products");
    likedLoaded = products.length;
    target.innerHTML = products.length ? products.map(productCardHTML).join("") + (has_more ? '<button type="button" class="outline-button load-more" data-liked-more>Load more</button>' : "")
      : '<div class="empty-state"><h2>No likes yet.</h2><p>Tap the heart on a product to keep it here.</p><button class="primary-button" type="button" data-page-link="home">Browse products</button></div>';
  } catch (error) {
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

async function loadSavedPage() {
  const target = document.getElementById("saved-content");
  if (!currentUser) { target.innerHTML = guestPromptHTML(); return; }
  target.innerHTML = skeletonHTML(3);
  try {
    const { products, has_more } = await apiRequest("/api/saved/products");
    savedLoaded = products.length;
    target.innerHTML = products.length ? products.map(productCardHTML).join("") + (has_more ? '<button type="button" class="outline-button load-more" data-saved-more>Load more</button>' : "")
      : '<div class="empty-state"><h2>Your collection is empty.</h2><p>Tap Collect on a product to keep it here. Only you can see this list.</p><button class="primary-button" type="button" data-page-link="home">Browse products</button></div>';
  } catch (error) {
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

let savedLoaded = 0;
document.addEventListener("click", async event => {
  const more = event.target.closest?.("[data-saved-more]");
  if (!more) return;
  more.disabled = true;
  try {
    const { products, has_more } = await apiRequest(`/api/saved/products?offset=${savedLoaded}`);
    savedLoaded += products.length;
    more.insertAdjacentHTML("beforebegin", products.map(productCardHTML).join(""));
    if (has_more) more.disabled = false; else more.remove();
  } catch (error) { showToast(error.message); more.disabled = false; }
});

async function loadFollowingPage() {
  const target = document.getElementById("following-content");
  if (!currentUser) { target.innerHTML = guestPromptHTML(); return; }
  target.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const { shops } = await apiRequest("/api/following");
    target.innerHTML = shops.length ? shops.map(shop => {
      const name = shop.store_name || `${shop.first_name} ${shop.last_name}`;
      return `<button type="button" class="follow-row" data-follow-open="${escapeHTML(shop.username)}">
        <span class="follow-avatar">${shop.profile_image ? `<img src="${escapeHTML(shop.profile_image)}" alt="">` : escapeHTML(name.slice(0, 1).toUpperCase())}</span>
        <span class="notice-copy"><strong>${escapeHTML(name)}${verifiedBadgeHTML(shop.is_verified, true)}</strong><small>@${escapeHTML(shop.username)} · ${Number(shop.product_count)} on sale</small></span></button>`;
    }).join("") : '<div class="empty-state"><h2>You follow no shops yet.</h2><p>Open a shop and tap Follow.</p></div>';
  } catch (error) {
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

/* ---- the buyer's account screen ---- */
function accountTileHTML(page, icon, title, note, count) {
  return `<button type="button" class="account-tile" data-page-link="${page}">
    <span class="account-tile-icon" aria-hidden="true">${icon}</span>
    <strong>${title}</strong><small${count ? ` data-account-note="${count}"` : ""}>${note}</small></button>`;
}

function buyerAccountHTML(user) {
  const hour = new Date().getHours();
  const hello = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  return `
    <div class="account-hero">
      ${avatarHTML(user)}
      <div><p>${hello},</p><h2>${escapeHTML(user.first_name)} 👋</h2><small>@${escapeHTML(user.username)} · Buyer account</small></div>
    </div>
    <div class="account-stats">
      <button type="button" data-page-link="orders"><strong data-account-stat="on_the_way">–</strong><span>On the way</span></button>
      <button type="button" data-page-link="orders"><strong data-account-stat="delivered">–</strong><span>Delivered</span></button>
      <button type="button" data-page-link="liked"><strong data-account-stat="liked">–</strong><span>Liked</span></button>
      <button type="button" data-page-link="following"><strong data-account-stat="following">–</strong><span>Following</span></button>
    </div>
    <div class="account-tiles">
      ${accountTileHTML("orders", "📦", "My orders", "Track and confirm")}
      ${accountTileHTML("notifications", "🔔", "Notifications", "Your latest updates", "unread")}
      <button type="button" class="account-tile" data-account-chat><span class="account-tile-icon" aria-hidden="true">💬</span><strong>Messages</strong><small>Chat with shops</small></button>
      ${accountTileHTML("liked", "♥", "Liked products", "Products you hearted")}
      ${accountTileHTML("saved", "🔖", "Collection", "Products you collected")}
      ${accountTileHTML("wishlist", "🎁", "Wishlist", "Coming soon")}
      ${accountTileHTML("following", "🏪", "Followed shops", "Shops you love")}
      ${accountTileHTML("cart", "🛒", "My cart", "Ready to check out")}
      ${accountTileHTML("activity", "◷", "Activity center", "What you've done")}
      ${accountTileHTML("settings", "⚙", "Settings", "Profile and security")}
      ${user.is_admin ? accountTileHTML("admin", "🛠", "Admin", "Run the marketplace") : ""}
    </div>
    <button class="text-button account-logout" type="button" data-logout>Log out</button>`;
}

async function fillAccountNumbers() {
  try {
    const summary = await apiRequest("/api/account/summary");
    document.querySelectorAll("[data-account-stat]").forEach(node => { node.textContent = summary[node.dataset.accountStat]; });
    const note = document.querySelector('[data-account-note="unread"]');
    if (note && summary.unread) note.textContent = `${summary.unread} new`;
    showUnreadCount(summary.unread);
  } catch (_) { /* the tiles still work without the numbers */ }
}

document.addEventListener("click", event => {
  const t = event.target;
  if (!t.closest) return;
  const notice = t.closest("[data-notice-link]");
  if (notice) {
    if (notice.dataset.noticeLink === "chat") window.openChatPage();
    else if (notice.dataset.noticeLink) showPage(notice.dataset.noticeLink);
    return;
  }
  if (t.closest("[data-account-chat]")) { window.openChatPage(); return; }
  const shop = t.closest("[data-follow-open]");
  if (shop) openStore(shop.dataset.followOpen);
});

setInterval(() => { if (!document.hidden && currentUser) refreshNotificationBadge(); }, 60000);
