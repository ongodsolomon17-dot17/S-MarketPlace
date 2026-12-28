"use strict";
/* ============================================================================
   social.js — likes, sharing (link or built-in chat) and the Activity center.
   ============================================================================ */

/* ----------------------------------------------------------------------------
   Likes
   ---------------------------------------------------------------------------- */
let likedIds = new Set();
let likesOwner = null;
let savedIds = new Set();          // private "Saved for later" list

/** Called whenever the signed-in person changes: fetch which hearts to fill. */
async function refreshMyLikes() {
  const owner = currentUser ? currentUser.id : null;
  if (owner === likesOwner) return;
  likesOwner = owner;
  likedIds = new Set(); savedIds = new Set();
  paintLikes(); paintSaved();
  if (!owner) return;
  try {
    const { product_ids } = await apiRequest("/api/likes/mine");
    if (likesOwner === owner) { likedIds = new Set(product_ids); paintLikes(); }
  } catch (_) { likesOwner = null; }          // try again next time
  try {
    const { product_ids } = await apiRequest("/api/saved/mine");
    if (likesOwner === owner) { savedIds = new Set(product_ids); paintSaved(); }
  } catch (_) { /* hearts still work; bookmarks fill in next time */ }
}

function paintSaved() {
  document.querySelectorAll("[data-save]").forEach(button => {
    const on = savedIds.has(Number(button.dataset.save));
    button.classList.toggle("is-on", on);
    button.setAttribute("aria-pressed", String(on));
    const label = button.querySelector("[data-save-label]"); if (label) label.textContent = on ? "Collected" : "Collect";
  });
}

function saveButtonHTML(product) {
  const on = savedIds.has(Number(product.id));
  return `<button type="button" class="social-button save-button${on ? " is-on" : ""}" data-save="${Number(product.id)}" aria-pressed="${on}" aria-label="Collect ${escapeHTML(product.name)}">
    <span class="si si-collect" data-save-icon aria-hidden="true"></span><span class="si-text" data-save-label>${on ? "Collected" : "Collect"}</span></button>`;
}

async function toggleSave(button) {
  if (!currentUser) { showToast("Log in to build your collection."); openAuth("login"); return; }
  const id = Number(button.dataset.save);
  button.disabled = true;
  try {
    const result = await apiRequest(`/api/products/${id}/save`, { method: savedIds.has(id) ? "DELETE" : "POST", body: JSON.stringify({}) });
    if (result.saved) { savedIds.add(id); showToast("Added to your Collection."); } else savedIds.delete(id);
    paintSaved();
  } catch (error) { showToast(error.message); }
  button.disabled = false;
}

function paintLikes() {
  document.querySelectorAll("[data-like]").forEach(button => {
    const on = likedIds.has(Number(button.dataset.like));
    button.classList.toggle("is-on", on);
    button.setAttribute("aria-pressed", String(on));
  });
}

function likeButtonHTML(product, overlay) {
  const on = likedIds.has(Number(product.id));
  return `<button type="button" class="social-button like-button${overlay ? " like-overlay" : ""}${on ? " is-on" : ""}" data-like="${Number(product.id)}" aria-pressed="${on}" aria-label="Like ${escapeHTML(product.name)}">
    <span class="si si-like" data-heart aria-hidden="true"></span><span data-like-count>${Number(product.like_count) || 0}</span></button>`;
}

/* one star and the product's own rating (from buyers who received it); "–" until someone rates it */
function ratingChipHTML(product) {
  const value = product.rating != null ? Number(product.rating).toFixed(1) : "–";
  const label = product.rating != null ? `Rated ${value} out of 5 by ${Number(product.rating_count) || 0} buyers` : "Not rated yet";
  return `<span class="rating-chip${product.rating != null ? "" : " is-unrated"}" title="${label}" aria-label="${label}"><svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M12 2.8l2.8 5.9 6.4.8-4.7 4.4 1.2 6.4L12 17.2 6.3 20.3l1.2-6.4L2.8 9.5l6.4-.8z" fill="currentColor"/></svg><b>${value}</b></span>`;
}

function shareButtonHTML(product) {
  return `<button type="button" class="social-button share-button" data-share-link="${Number(product.id)}" data-share-name="${escapeHTML(product.name)}" aria-label="Share ${escapeHTML(product.name)}"><img class="si-share" src="icons/social/share.png" alt="" aria-hidden="true"><span class="si-text">Share</span></button>`;
}

async function toggleLike(button) {
  if (!currentUser) { showToast("Log in to like products."); openAuth("login"); return; }
  const id = Number(button.dataset.like);
  button.disabled = true;
  try {
    const result = await apiRequest(`/api/products/${id}/like`, { method: likedIds.has(id) ? "DELETE" : "POST", body: JSON.stringify({}) });
    if (result.liked) likedIds.add(id); else likedIds.delete(id);
    document.querySelectorAll(`[data-like="${id}"] [data-like-count]`).forEach(count => { count.textContent = result.like_count; });
    paintLikes();
  } catch (error) {
    showToast(error.message);
  }
  button.disabled = false;
}

/* ----------------------------------------------------------------------------
   Sharing
   ---------------------------------------------------------------------------- */
const productLink = id => `${window.location.origin}${window.location.pathname}?product=${Number(id)}`;

async function shareProductLink(id, name) {
  const url = productLink(id);
  try {
    if (navigator.share) await navigator.share({ title: name, url });
    else {
      await navigator.clipboard.writeText(url);
      showToast("Product link copied.");
    }
  } catch (error) {
    if (error && error.name === "AbortError") return;           // the person closed the share sheet
    showToast("Could not share the link.");
    return;
  }
  apiRequest(`/api/products/${Number(id)}/share`, { method: "POST", body: JSON.stringify({}) }).catch(() => {});
}

/**
 * "Share in chat". The built-in chat is the default. Only when the product's trader chose their
 * own chat link are people sent there (with the usual warning).
 */
async function shareInChat(productId) {
  if (!currentUser) { showToast("Please log in to use chat."); openAuth("login"); return; }
  try {
    const { product } = await apiRequest(`/api/products/${Number(productId)}`);
    const mine = product.trader_id === currentUser.id;
    if (!mine) {
      const { shop } = await apiRequest(`/api/shops/${encodeURIComponent(product.trader_username)}`);
      if (shop.chat_mode === "external") {
        try { await navigator.clipboard.writeText(productLink(product.id)); showToast("Product link copied. Paste it into the chat."); } catch (_) { /* copying is a bonus */ }
        await leaveForExternalChat(shop.chat_url);
        return;
      }
    }
    const { conversations } = await apiRequest("/api/chat/conversations");
    const choice = await pickConversation(product, mine, conversations.filter(c => c.kind === "direct" && !c.blocked));
    if (!choice) return;
    let conversationId = choice.id;
    if (choice.seller) {
      conversationId = (await apiRequest("/api/chat/start", { method: "POST", body: JSON.stringify({ product_id: product.id }) })).conversation.id;
    }
    await apiRequest(`/api/chat/conversations/${conversationId}/share-product`, { method: "POST", body: JSON.stringify({ product_id: product.id }) });
    await window.openChatAt(conversationId);
    showToast("Shared in chat.");
  } catch (error) {
    showToast(error.message);
  }
}

/**
 * The trader's own chat link, after the usual warning. The button is a real link, because phones
 * block windows opened by script once the page has had to wait for the server.
 */
function leaveForExternalChat(link) {
  const check = validateChatLink(link);
  if (!check.ok) { showToast("This trader's chat link is not available right now."); return null; }
  return uiDialog(`
    <h2 id="ui-modal-title">Leaving STECH MART</h2>
    <p class="ui-message">You will chat on ${escapeHTML(check.host)}. The product link is ready to paste. Only share what you are comfortable sharing, and never send passwords or card details.</p>
    <div class="ui-actions">
      <button type="button" class="outline-button" data-ui-cancel>Cancel</button>
      <a class="primary-button" href="${escapeHTML(check.url)}" target="_blank" rel="noopener noreferrer" data-ui-ok>Open chat</a>
    </div>`);
}

/** Ask where to send the product. Resolves with {id} or {seller:true}, or null. */
function pickConversation(product, mine, conversations) {
  const seller = mine ? "" : `<button type="button" class="share-target" data-share-to="seller"><strong>${escapeHTML(product.store_name || product.trader_username)}</strong><small>Ask the seller about it</small></button>`;
  const others = conversations.map(c => `<button type="button" class="share-target" data-share-to="${c.id}"><strong>${escapeHTML(c.other.name)}</strong><small>${escapeHTML(c.last_preview || "Chat")}</small></button>`).join("");
  const html = `
    <h2 id="ui-modal-title">Share in chat</h2>
    <p class="ui-message">${escapeHTML(product.name)}</p>
    <div class="share-targets">${seller}${others || (mine ? '<p class="muted">You have no chats yet. Once someone messages you, you can share products with them.</p>' : "")}</div>
    <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button></div>`;
  return uiDialog(html);
}

/* ----------------------------------------------------------------------------
   Activity center
   ---------------------------------------------------------------------------- */
const ACTIVITY = {
  order: ["🧾", "Order"], received: ["📦", "Received"], dispute: ["⚠", "Problem reported"], rating_given: ["★", "Your rating"],
  like: ["♥", "Like"], share: ["↗", "Share"], follow: ["＋", "Follow"],
  product_added: ["▣", "New listing"], product_deleted: ["🗑", "Deleted listing"], deal: ["⏱", "Fast Finger deal"], sale: ["🏷", "Sale"],
  like_received: ["♥", "New like"], share_received: ["↗", "Product shared"], follower: ["👤", "New follower"], rating_received: ["★", "New rating"], payout: ["🏦", "Payout"]
};
const activity = { group: "all", offset: 0, ticket: 0 };

function activityRowHTML(item) {
  const [icon, label] = ACTIVITY[item.kind] || ["•", "Activity"];
  const target = item.kind === "order" ? 'data-page-link="orders"' : item.product_id ? `data-open-product="${Number(item.product_id)}"` : "";
  const tag = target ? "button" : "div";
  return `
    <${tag} class="activity-row" ${target} ${target ? 'type="button"' : ""}>
      <span class="activity-icon" aria-hidden="true">${icon}</span>
      <span class="activity-copy">
        <small>${label} · ${escapeHTML(formatDate(item.at))}</small>
        <strong>${escapeHTML(item.subject)}</strong>
        <span>${escapeHTML(item.detail)}</span>
      </span>
      ${item.amount !== null && item.amount !== undefined ? `<span class="activity-amount">${formatPrice(item.amount)}</span>` : ""}
    </${tag}>`;
}

async function loadActivity(append = false) {
  const list = document.getElementById("activity-list");
  const tabs = document.getElementById("activity-tabs");
  const more = document.getElementById("activity-more");
  const ticket = ++activity.ticket;
  if (!currentUser) {
    tabs.hidden = true;
    more.hidden = true;
    list.innerHTML = '<div class="empty-state"><h2>Log in to see your activity.</h2><button class="primary-button" type="button" data-open-auth="login">Log in</button></div>';
    return;
  }
  const trader = currentUser.role === "trader";
  tabs.hidden = !trader;
  if (!trader) activity.group = "all";
  tabs.querySelectorAll("[data-activity-group]").forEach(tab => tab.setAttribute("aria-selected", String(tab.dataset.activityGroup === activity.group)));
  if (!append) {
    activity.offset = 0;
    more.hidden = true;
    list.innerHTML = '<p class="muted">Loading your activity…</p>';
  }
  try {
    const data = await apiRequest(`/api/activity?group=${activity.group}&offset=${activity.offset}&limit=30`);
    if (ticket !== activity.ticket) return;
    const html = data.items.map(activityRowHTML).join("");
    if (append) list.insertAdjacentHTML("beforeend", html);
    else list.innerHTML = html || '<div class="empty-state"><h2>Nothing here yet.</h2><p>Your orders, likes, shares and other actions will appear here.</p></div>';
    activity.offset += data.items.length;
    more.hidden = !data.has_more;
  } catch (error) {
    if (ticket !== activity.ticket) return;
    if (append) showToast(error.message);
    else list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

document.addEventListener("click", event => {
  const t = event.target;
  if (!t.closest) return;
  const like = t.closest("[data-like]");
  if (like) { toggleLike(like); return; }
  const save = t.closest("[data-save]");
  if (save) { toggleSave(save); return; }
  const share = t.closest("[data-share-link]");
  if (share) { shareProductLink(share.dataset.shareLink, share.dataset.shareName); return; }
  const inChat = t.closest("[data-share-product]");
  if (inChat) { shareInChat(inChat.dataset.shareProduct); return; }
  const to = t.closest("[data-share-to]");
  if (to) { finishUiModal(to.dataset.shareTo === "seller" ? { seller: true } : { id: Number(to.dataset.shareTo) }); return; }
  const tab = t.closest("[data-activity-group]");
  if (tab) { activity.group = tab.dataset.activityGroup; loadActivity(); return; }
  if (t.closest("#activity-more")) loadActivity(true);
});
