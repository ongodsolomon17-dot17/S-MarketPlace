"use strict";
/* ============================================================================
   chat.js — the built-in chat (members).
   Inbox · conversation · text, pictures, voice notes · reply / edit / delete · read receipts ·
   typing + online · search · unread counters · product and order chats · offers (price negotiation) ·
   block / report · privacy settings · translation · smart replies · AI assistant.
   Calls are in chat-calls.js. "Real time" = a light check every second or two (GET /api/chat/sync).
   Every piece of text from the server is escaped; media addresses must be https.
   ============================================================================ */
(function () {
  const $ = (id) => document.getElementById(id);
  const S = {
    meId: null, config: null, settings: null, conversations: [], unreadTotal: 0, activeId: null, active: null,
    messages: [], hasMore: false, receipts: null, presence: null, typing: false, lastEvent: null, nextSync: 0, syncing: false,
    replyTo: null, editing: null, filter: "all", search: "", suggestions: [], translations: new Map(), autoTranslate: false,
    recorder: null, lastTypingPost: 0, listLoaded: false, lastWake: Date.now(),
  };
  window.ChatState = S;

  /* ---------------------------------------------------------------- helpers */
  const safeMedia = (url) => (/^https:\/\//i.test(String(url || "")) || /^http:\/\/(localhost|127\.0\.0\.1)[:/]/i.test(String(url || ""))) ? String(url) : "";
  const money = (n) => formatPrice(n);
  const hhmm = (iso) => { try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch (_) { return ""; } };
  function dayLabel(iso) {
    const d = new Date(iso), t = new Date();
    const same = (a, b) => a.toDateString() === b.toDateString();
    if (same(d, t)) return "Today";
    const y = new Date(t); y.setDate(t.getDate() - 1);
    return same(d, y) ? "Yesterday" : d.toLocaleDateString([], { day: "numeric", month: "short", year: d.getFullYear() === t.getFullYear() ? undefined : "numeric" });
  }
  function shortTime(iso) {
    const d = new Date(iso), t = new Date();
    return d.toDateString() === t.toDateString() ? hhmm(iso) : d.toLocaleDateString([], { day: "numeric", month: "short" });
  }
  const initial = (name) => escapeHTML(String(name || "?").trim().slice(0, 1).toUpperCase());
  function avatarHTML(other) {
    const img = other && safeMedia(other.profile_image);
    const dot = other && other.online ? '<i class="cm-online" title="Online"></i>' : "";
    if (other && other.role === "support") return `<span class="cm-avatar cm-avatar-support" aria-hidden="true">S${dot}</span>`;
    return `<span class="cm-avatar" aria-hidden="true">${img ? `<img src="${escapeHTML(img)}" alt="">` : initial(other && other.name)}${dot}</span>`;
  }
  const api = (url, options) => apiRequest(url, options);
  const post = (url, body) => api(url, { method: "POST", body: JSON.stringify(body || {}) });
  const toast = (text) => showToast(text);

  /* ---------------------------------------------------------------- the header button + unread badge */
  function setBadge(total) {
    S.unreadTotal = total;
    const badge = $("chat-count");
    if (badge) { badge.textContent = total > 99 ? "99+" : String(total); badge.hidden = total <= 0; }
    document.title = (total > 0 ? `(${total}) ` : "") + document.title.replace(/^\(\d+\+?\)\s/, "");
  }

  /* ---------------------------------------------------------------- opening the chat from anywhere */
  async function ensureLoggedIn() {
    if (currentUser) return true;
    toast("Please log in to use chat.");
    openAuth("login");
    return false;
  }

  async function openChatPage() {
    if (!(await ensureLoggedIn())) return;
    showPage("chat");
    S.activeId = null; S.active = null; S.messages = [];
    renderShell();
    if ($("chat-main")) { document.body.classList.remove("chat-thread-open"); $("chat-shell").classList.remove("thread-open"); renderEmptyMain(); }
    await Promise.all([loadConfig(), loadSettings(), loadConversations()]);
    renderList();
  }

  async function startConversation(payload) {
    if (!(await ensureLoggedIn())) return;
    try {
      const { conversation } = await post("/api/chat/start", payload);
      await openChatPage();
      await openConversation(conversation.id);
    } catch (error) { toast(error.message); }
  }
  window.openChatPage = openChatPage;
  window.openChatAt = async (conversationId) => { await openChatPage(); await openConversation(Number(conversationId)); };
  window.startChatWithShop = (username) => startConversation({ trader: username });
  window.startChatAboutProduct = (productId) => startConversation({ product_id: Number(productId) });
  window.startChatAboutOrder = (itemId) => startConversation({ order_item_id: Number(itemId) });
  window.openSupportChat = async function () {
    if (!(await ensureLoggedIn())) return;
    try {
      const { conversation } = await post("/api/chat/support", {});
      await openChatPage();
      await openConversation(conversation.id);
    } catch (error) { toast(error.message); }
  };
  window.chatIsBuiltIn = true;

  /* ---------------------------------------------------------------- data loading */
  async function loadConfig() { if (!S.config) { try { S.config = await api("/api/chat/config"); } catch (_) { S.config = { ai: false, languages: {}, ice_servers: [] }; } } }
  async function loadSettings() { try { S.settings = (await api("/api/chat/settings")).settings; } catch (_) { S.settings = S.settings || { show_online: true, read_receipts: true, allow_new_chats: true, smart_replies: true, translate_to: "" }; } }
  async function loadConversations(more) {
    try {
      const q = new URLSearchParams({ limit: 40 });
      if (S.filter !== "all") q.set("filter", S.filter);
      const older = (S.conversations || []).filter((c) => c.last_message_id);
      if (more && older.length) q.set("before", Math.min(...older.map((c) => c.last_message_id)));
      const data = await api("/api/chat/conversations?" + q.toString());
      if (more) { const seen = new Set(S.conversations.map((c) => c.id)); S.conversations = S.conversations.concat(data.conversations.filter((c) => !seen.has(c.id))); S.listHasMore = data.has_more; }
      else {
        /* keep the older pages the person already opened, only refresh the newest ones */
        const floor = data.conversations.length ? Math.min(...data.conversations.map((c) => c.last_message_id || 0)) : Infinity;
        const keep = data.has_more ? (S.conversations || []).filter((c) => c.last_message_id && c.last_message_id < floor && !data.conversations.some((n) => n.id === c.id)) : [];
        S.conversations = data.conversations.concat(keep); S.listHasMore = data.has_more || keep.length > 0 && S.listHasMore;
      }
      S.listLoaded = true; setBadge(data.unread_total);
    } catch (error) { S.conversations = S.conversations || []; }
  }

  /* ---------------------------------------------------------------- shell */
  function renderShell() {
    const root = $("chat-root");
    if (!root || root.dataset.ready) return;
    root.dataset.ready = "1";
    root.innerHTML = `
      <div class="chat-shell" id="chat-shell">
        <aside class="chat-side" aria-label="Conversations">
          <header class="chat-side-head">
            <button type="button" class="management-back-button page-back-button chat-leave" data-page-link="home" aria-label="Back">←</button>
            <h1>Messages</h1>
            <div class="chat-side-actions">
              <button type="button" class="cm-icon-btn" id="chat-assistant-btn" aria-label="AI assistant" title="AI assistant"><img src="icons/botf.png" height="35" width="35" alt="✨"></button>
              <button type="button" class="cm-icon-btn" id="chat-settings-btn" aria-label="Chat settings" title="Chat settings"><img src="icons/settings.png" height="20" width="20" alt="⚙️"></button>
            </div>
          </header>
          <label class="list-search chat-search"><span aria-hidden="true">⌕</span><input id="chat-search" type="search" placeholder="Search chats and messages" autocomplete="off" aria-label="Search chats and messages"></label>
          <div class="chat-tabs" role="tablist"><button type="button" role="tab" data-chat-filter="all" aria-selected="true">All</button><button type="button" role="tab" data-chat-filter="unread" aria-selected="false">Unread <span class="cm-pill" id="chat-unread-pill" hidden>0</span></button><button type="button" role="tab" data-chat-filter="reply" aria-selected="false">Needs reply</button></div>
          <div class="chat-list" id="chat-list" role="list"></div>
        </aside>
        <section class="chat-main" id="chat-main" aria-live="off"></section>
      </div>`;
    renderEmptyMain();
  }
  function renderEmptyMain() {
    const main = $("chat-main");
    if (main) main.innerHTML = `<div class="chat-empty">
                                  <div class="chat-empty-icon" aria-hidden="true">
                                    <img src="icons/chat-icon (2).png" alt="🗨️" height="35" width="35">
                                  </div><h2>Your messages</h2><p>Pick a conversation, or tap “Message” on a shop or a product to start one. Need help? Use <button type="button" class="link-button" data-open-support>Support</button> in the About tab.</p>
                                </div>`;
  }

  /* ---------------------------------------------------------------- the list */
  function convRowHTML(c) {
    const name = c.other ? c.other.name : "Chat";
    const sub = c.product ? `<span class="cm-tag">🛍 ${escapeHTML(c.product.name)}</span>` : c.order ? `<span class="cm-tag">📦 Order #${c.order.order_id}</span>` : "";
    return `<button type="button" role="listitem" class="chat-row${c.id === S.activeId ? " is-active" : ""}${c.unread ? " has-unread" : ""}" data-open-conversation="${c.id}">
      <span class="chat-row-pic">${avatarHTML(c.other)}${c.product && c.product.image ? `<img class="chat-row-thumb" src="${escapeHTML(c.product.image)}" alt="" loading="lazy" data-hide-broken>` : ""}</span>
      <span class="chat-row-copy"><span class="chat-row-top"><strong>${escapeHTML(name)}${c.other && c.other.is_verified && c.other.role !== "support" ? verifiedBadgeHTML(true, true) : ""}</strong><time>${escapeHTML(shortTime(c.last_message_at))}</time></span>
        <span class="chat-row-bottom"><span class="chat-row-preview">${escapeHTML(c.last_preview || "")}</span>${c.unread ? `<span class="cm-badge">${c.unread > 99 ? "99+" : c.unread}</span>` : ""}</span>${sub}</span></button>`;
  }
  function renderList() {
    const list = $("chat-list");
    if (!list) return;
    const pill = $("chat-unread-pill");
    if (pill) { pill.textContent = S.unreadTotal; pill.hidden = S.unreadTotal <= 0; }
    if (S.search.length >= 2) return;                    // search results are showing
    const sorted = S.filter === "all" ? [...S.conversations].sort((a, b) => (b.unread > 0) - (a.unread > 0)) : S.conversations;   // unread chats float to the top
    list.innerHTML = S.conversations.length ? sorted.map(convRowHTML).join("") + (S.listHasMore ? '<button type="button" class="outline-button load-more" data-chat-more>Load older chats</button>' : "")
      : `<div class="chat-list-empty"><p>${S.filter === "unread" ? "No unread messages." : S.filter === "reply" ? "Nobody is waiting for your reply. 🎉" : "No conversations yet."}</p>${S.filter === "all" ? '<p class="muted">Open a shop or product and tap Message, or ask the STECH MART team for help.</p><button type="button" class="outline-button" data-open-support>Contact support</button>' : ""}</div>`;
  }

  let searchTimer = 0;
  async function runSearch(query) {
    S.search = query.trim();
    const list = $("chat-list");
    if (S.search.length < 2) { renderList(); return; }
    try {
      const { conversations, messages } = await api("/api/chat/search?q=" + encodeURIComponent(S.search));
      if (S.search !== query.trim()) return;
      list.innerHTML = (conversations.length ? `<p class="chat-list-heading">Chats</p>${conversations.map(convRowHTML).join("")}` : "") +
        (messages.length ? `<p class="chat-list-heading">Messages</p>${messages.map((m) => `<button type="button" class="chat-row" data-open-conversation="${m.conversation_id}" data-highlight="${m.id}"><span class="chat-row-copy"><span class="chat-row-top"><strong>${escapeHTML(m.other_name)}</strong><time>${escapeHTML(shortTime(m.created_at))}</time></span><span class="chat-row-preview">${escapeHTML(m.body)}</span></span></button>`).join("")}` : "") +
        (!conversations.length && !messages.length ? '<div class="chat-list-empty"><p>Nothing found.</p></div>' : "");
    } catch (error) { list.innerHTML = `<div class="chat-list-empty"><p>${escapeHTML(error.message)}</p></div>`; }
  }

  /* ---------------------------------------------------------------- opening a conversation */
  async function openConversation(id, options = {}) {
    try {
      const data = await api(`/api/chat/conversations/${id}`);
      S.activeId = id; S.active = data.conversation; S.messages = data.messages; S.hasMore = data.has_more; S.receipts = data.receipts;
      S.presence = data.conversation.other; S.typing = false; S.replyTo = null; S.editing = null; S.suggestions = [];
      document.body.classList.add("chat-thread-open");
      $("chat-shell").classList.add("thread-open");
      renderThread();
      scrollToBottom(true);
      if (!options.highlight) holdBottom();
      if (options.highlight) await ensureAndHighlight(options.highlight);
      markRead();
      loadSuggestions();
      autoTranslateVisible();
      renderList();
      const input = $("chat-input"); if (input && window.matchMedia("(min-width: 900px)").matches) input.focus({ preventScroll: true });   // plain focus() made the whole page jump
    } catch (error) { toast(error.message); }
  }

  async function ensureAndHighlight(messageId) {
    for (let page = 0; page < 6 && !S.messages.some((m) => m.id === messageId) && S.hasMore; page++) await loadOlder(true);
    const node = document.querySelector(`[data-message-id="${messageId}"]`);
    if (node) { node.scrollIntoView({ block: "center" }); node.classList.add("cm-flash"); setTimeout(() => node.classList.remove("cm-flash"), 1800); }
  }

  async function loadOlder(silent) {
    if (!S.messages.length || !S.hasMore) return;
    if (S.loadingOlder) return;
    S.loadingOlder = true;
    const first = S.messages[0].id, box = $("chat-scroll"), conv = S.activeId;
    try {
      const data = await api(`/api/chat/conversations/${conv}?before=${first}`);
      if (conv !== S.activeId) return;                         // the person moved to another chat meanwhile
      const height = box ? box.scrollHeight : 0, top = box ? box.scrollTop : 0;   // measured right before the change, not before the request
      S.messages = [...data.messages, ...S.messages]; S.hasMore = data.has_more;
      renderMessages();
      if (box && !silent) box.scrollTop = top + (box.scrollHeight - height);       // keep the same message under the thumb
    } catch (error) { if (!silent) toast(error.message); }
    finally { S.loadingOlder = false; }
  }

  function closeThread() {
    S.activeId = null; S.active = null; S.messages = [];
    document.body.classList.remove("chat-thread-open");
    const shell = $("chat-shell"); if (shell) shell.classList.remove("thread-open");
    renderEmptyMain(); renderList();
  }

  /* ---------------------------------------------------------------- the thread */
  function statusLine() {
    const c = S.active; if (!c) return "";
    if (c.kind === "support") return "The STECH MART team";
    if (S.typing) return '<span class="cm-typing-text">typing…</span>';
    const p = S.presence || c.other || {};
    if (p.online) return '<span class="cm-online-text">Online</span>';
    if (p.last_seen) { return "Last seen " + escapeHTML(shortTime(p.last_seen)); }
    return "";
  }
  /* the order and product cards above the messages can be cleared (per person, per conversation, remembered on this device) */
  function ctxKey(kind) {
    const c = S.active; if (!c) return "";
    const id = kind === "order" ? c.order && c.order.order_id : c.product && c.product.id;
    return `chatCtxHide:${S.meId}:${S.activeId}:${kind}:${id}`;
  }
  function ctxHidden(kind) { try { return localStorage.getItem(ctxKey(kind)) === "1"; } catch (_) { return false; } }
  const ctxX = (kind) => `<button type="button" class="cm-context-x" data-ctx-dismiss="${kind}" aria-label="Clear this card" title="Clear">×</button>`;
  function contextBarHTML() {
    const c = S.active; if (!c) return "";
    let html = "";
    if (c.order && !ctxHidden("order")) {
      const o = c.order;
      html += `<div class="cm-context cm-order" data-ctx-kind="order">${ctxX("order")}<div class="cm-context-main"><strong>📦 Order #${o.order_id} · ${escapeHTML(o.product_name)} × ${o.quantity}</strong>
        <span>${money(o.total)} · <b>${escapeHTML(o.payment_status)}</b> · ${escapeHTML(o.escrow)} · Delivery: <b>${escapeHTML(o.delivery)}</b></span>
        ${o.reference ? `<span class="muted">Transaction ref: ${escapeHTML(o.reference)}</span>` : ""}</div></div>`;
    }
    if (c.product && !ctxHidden("product")) {
      const p = c.product, img = safeMedia(p.image);
      html += `<div class="cm-context cm-product" data-ctx-kind="product">${ctxX("product")}${img ? `<img src="${escapeHTML(img)}" alt="">` : ""}<div class="cm-context-main"><strong>${escapeHTML(p.name)}</strong><span>${money(p.price)} · ${p.available ? "In stock" : "Unavailable"} · ${escapeHTML(p.store_name)}</span></div>
        <span class="cm-context-actions"><button type="button" class="outline-button" data-open-product="${p.id}">View</button>${c.can_offer ? `<button type="button" class="outline-button" id="chat-offer-btn" title="${c.my_role === "trader" ? "Make a special offer for this buyer" : "Make an offer"}">${c.my_role === "trader" ? "Special offer" : "Make offer"}</button>` : ""}</span></div>`;
    }
    return html;
  }

  function renderThread() {
    const c = S.active, main = $("chat-main");
    if (!c || !main) return;
    const direct = c.kind === "direct";
    main.innerHTML = `
      <header class="chat-head">
        <button type="button" class="cm-icon-btn chat-back" id="chat-back" aria-label="Back to conversations">←</button>
        ${avatarHTML(c.other)}
        <div class="chat-head-copy"><strong>${escapeHTML(c.other.name)}${c.other.is_verified && direct ? verifiedBadgeHTML(true, true) : ""}</strong><span id="chat-head-status">${statusLine()}</span></div>
        <div class="chat-head-actions">
          ${direct ? `<button type="button" class="cm-icon-btn" data-call="voice" aria-label="Voice call" title="Voice call"><img src="icons/phone-call.png" height="20" width="20" alt="📞"></button><button type="button" class="cm-icon-btn" data-call="video" aria-label="Video call" title="Video call"><img src="icons/video-call.png" height="20" width="20" alt="📹"></button>` : ""}
          ${direct ? `<button type="button" class="cm-icon-btn" id="chat-menu-btn" aria-label="More options" aria-haspopup="menu"><img src="icons/menu.png" height="20" width="20" alt="⋮"></button>` : ""}
        </div>
      </header>
      <div class="chat-context" id="chat-context">${contextBarHTML()}</div>
      <div class="chat-scroll" id="chat-scroll" tabindex="0"><div id="chat-messages" role="log" aria-live="polite"></div><div class="chat-jump-wrap"><button type="button" class="chat-jump" id="chat-jump" aria-label="Back to the latest message" title="Latest message">↓<span class="chat-jump-dot" aria-hidden="true"></span></button></div></div>
      <div class="chat-suggest" id="chat-suggest" hidden></div>
      <div class="chat-composer-wrap">
        <div class="chat-reply-bar" id="chat-reply-bar" hidden></div>
        ${c.blocked ? `<div class="chat-blocked">You blocked this person. <button type="button" class="link-button" data-unblock="${c.other.id}">Unblock</button></div>` : c.status === "closed" && c.kind === "support" ? '<div class="chat-blocked">This conversation was closed. Send a message to reopen it.</div>' : ""}
        <form class="chat-composer" id="chat-composer" autocomplete="off">
          <label class="cm-icon-btn cm-attach" title="Send a picture" aria-label="Send a picture"><span aria-hidden="true"><img src="icons/camera.png" height="20" width="20" alt="📷"></span><input type="file" id="chat-file" accept="image/jpeg,image/png,image/webp" hidden></label>
          ${typeof currentUser !== "undefined" && currentUser && currentUser.role === "trader" && c.kind === "direct" && !c.blocked ? '<button type="button" class="cm-icon-btn" id="chat-quick-btn" aria-label="Quick replies" title="Quick replies" aria-haspopup="true">⚡</button>' : ""}
          <textarea id="chat-input" rows="1" maxlength="2000" placeholder="Type a message" aria-label="Message" ${c.blocked ? "disabled" : ""}></textarea>
          <button type="button" class="cm-icon-btn" id="chat-mic" aria-label="Record a voice message" title="Voice message"><img src="icons/microphone.png" height="20" width="20" alt="🎤"></button>
          <button type="submit" class="cm-send" id="chat-send" aria-label="Send" hidden>➤</button>
        </form>
      </div>`;
    renderMessages();
    const scroll = $("chat-scroll");
    S.settling = true; S.userScrolled = false;                // set false again by holdBottom when the thread has settled
    const markUser = () => { S.userScrolled = true; };
    ["wheel", "touchmove", "keydown", "pointerdown"].forEach(name => scroll.addEventListener(name, markUser, { passive: true }));
    scroll.addEventListener("scroll", () => {
      const away = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight;
      const jump = $("chat-jump"); if (jump) { jump.classList.toggle("is-on", away > 320); if (away < 40) jump.dataset.new = "0", jump.classList.remove("has-new"); }
      // "load earlier" only when the PERSON scrolled up to the top (a chat that has just opened sits at the top for a moment)
      if (S.userScrolled && !S.settling && scroll.scrollTop < 60) loadOlder();
    }, { passive: true });
  }

  function tickHTML(m) {
    if (!m.mine || m.pending) return m.pending ? '<span class="cm-tick"><img src="icons/clock.png" height="5" width="5" alt="🕓"></span>' : "";
    const r = S.receipts || {};
    if (r.read_id != null && m.id <= r.read_id) return '<span class="cm-tick is-read" title="Read">✓✓</span>';
    if (r.delivered_id != null && m.id <= r.delivered_id) return '<span class="cm-tick" title="Delivered">✓✓</span>';
    return '<span class="cm-tick" title="Sent">✓</span>';
  }

  function offerHTML(m) {
    const o = m.offer, c = S.active;
    if (!o) return `<p class="cm-text">${escapeHTML(m.body)}</p>`;
    const mineOffer = o.made_by === S.meId;
    const special = o.made_by === o.trader_id && o.status !== "countered";           // the trader priced this for one buyer
    const iAmBuyer = o.buyer_id === S.meId;
    const canCounter = iAmBuyer && !o.buyer_countered;                                // a buyer may counter only once
    const label = { pending: "Waiting for a reply", accepted: special ? "Ready to buy" : "Accepted", declined: "Declined", countered: "Counter-offer made", withdrawn: "Withdrawn", expired: "Expired", used: "Bought" }[o.status] || o.status;
    const until = o.expires_at ? new Date(o.expires_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
    let actions = "";
    if (o.status === "pending" && !mineOffer) actions = `<div class="cm-offer-actions"><button type="button" class="primary-button" data-offer-respond="${o.id}" data-action="accept">Accept</button>${!iAmBuyer || canCounter ? `<button type="button" class="outline-button" data-offer-counter="${o.id}">Counter${iAmBuyer ? " (once)" : ""}</button>` : ""}<button type="button" class="outline-button" data-offer-respond="${o.id}" data-action="decline">Decline</button></div>`;
    else if ((o.status === "pending" || o.status === "accepted") && mineOffer && !iAmBuyer) actions = `<div class="cm-offer-actions"><button type="button" class="outline-button" data-offer-withdraw="${o.id}">Withdraw</button></div>`;
    else if (o.status === "pending" && mineOffer) actions = `<div class="cm-offer-actions"><button type="button" class="outline-button" data-offer-withdraw="${o.id}">Withdraw</button></div>`;
    else if (o.status === "accepted" && iAmBuyer) actions = `<div class="cm-offer-actions"><button type="button" class="primary-button" data-offer-buy="${o.id}" data-qty="${o.quantity}">Buy at ${money(o.amount)}</button>${special && canCounter ? `<button type="button" class="outline-button" data-offer-counter="${o.id}">Counter (once)</button>` : ""}${special ? `<button type="button" class="outline-button" data-offer-respond="${o.id}" data-action="decline">Decline</button>` : ""}</div>`;
    const title = special ? (iAmBuyer ? "🎁 Special offer · only for you" : "🎁 Your special offer") : `💰 ${mineOffer ? "Your offer" : "Offer"}`;
    return `<div class="cm-offer cm-offer-${o.status}${special ? " cm-offer-special" : ""}"><span class="cm-offer-title">${title}</span>
      <strong class="cm-offer-price">${money(o.amount)} <small>× ${o.quantity}</small></strong>
      ${o.product_name ? `<span class="cm-offer-list">${escapeHTML(o.product_name)} · list price <s>${money(o.list_price)}</s></span>` : ""}
      <span class="cm-offer-list">🚚 ${Number(o.delivery_fee) > 0 ? "Delivery " + money(o.delivery_fee) : "Free delivery"}</span>
      <span class="cm-offer-status">${escapeHTML(label)}${o.status === "accepted" && until ? ` · valid until ${escapeHTML(until)}` : ""}</span>${actions}</div>`;
  }

  /** A product someone sent into the chat: tap it to open the product. */
  function sharedProductHTML(p) {
    const image = p.image ? imageURL(String(p.image)) : "";
    return `<button type="button" class="cm-shared" data-open-product="${Number(p.id)}">
      ${image ? `<img src="${escapeHTML(image)}" alt="" loading="lazy">` : '<span class="cm-shared-blank" aria-hidden="true">▧</span>'}
      <span><strong>${escapeHTML(p.name)}</strong><b>${money(p.price)}</b><small>${escapeHTML(p.store_name || "")} · View product</small></span></button>`;
  }

  function bubbleHTML(m, prev) {
    const day = !prev || dayLabel(prev.created_at) !== dayLabel(m.created_at) ? `<div class="cm-day"><span>${escapeHTML(dayLabel(m.created_at))}</span></div>` : "";
    if (m.kind === "system" || m.kind === "call") return `${day}<div class="cm-system" data-message-id="${m.id}"><span>${m.kind === "call" ? "📞 " : ""}${escapeHTML(m.body)}</span><time>${escapeHTML(hhmm(m.created_at))}</time></div>`;
    let body;
    if (m.deleted) body = '<p class="cm-text cm-deleted">🚫 This message was deleted</p>';
    else if (m.kind === "image") { const src = safeMedia(m.file_url); body = (src ? `<img class="cm-image" src="${escapeHTML(src)}" alt="Picture" loading="lazy" data-view-image="${escapeHTML(src)}">` : "") + (m.body ? `<p class="cm-text">${escapeHTML(m.body)}</p>` : ""); }
    else if (m.kind === "voice") { const src = safeMedia(m.file_url); body = `<div class="cm-voice">🎤 <audio controls preload="none" ${src ? `src="${escapeHTML(src)}"` : ""}></audio><span>${Math.floor(m.duration / 60)}:${String(m.duration % 60).padStart(2, "0")}</span></div>`; }
    else if (m.kind === "offer") body = offerHTML(m);
    else if (m.meta && m.meta.shared_product) body = sharedProductHTML(m.meta.shared_product);
    else {
      body = `<p class="cm-text">${escapeHTML(m.body)}</p>`;
      if (m.safety === "off_platform") body += '<p class="cm-safety" role="note"><b>Stay protected.</b> Pay only inside STECH MART. Money sent outside cannot be protected by escrow or recovered.</p>';
      const tr = S.translations.get(m.id);
      if (tr) body += `<p class="cm-translation" lang="">🌐 ${escapeHTML(tr)}</p>`;
      else if (!m.mine && S.config && S.config.ai) body += `<button type="button" class="cm-translate" data-translate="${m.id}">Translate</button>`;
    }
    const reply = m.reply_to ? `<button type="button" class="cm-quote" data-jump="${m.reply_to.id}"><b>${m.reply_to.sender_id === S.meId ? "You" : escapeHTML(S.active ? S.active.other.name : "")}</b><span>${escapeHTML(m.reply_to.body)}</span></button>` : "";
    const who = m.is_staff && !m.mine ? '<span class="cm-staff">STECH MART Support</span>' : "";
    const menu = !m.deleted && m.id > 0 ? `<button type="button" class="cm-more" data-message-menu="${m.id}" aria-label="Message options" aria-haspopup="menu">⋯</button>` : "";
    return `${day}<div class="cm-row ${m.mine ? "is-mine" : "is-theirs"}" data-message-id="${m.id}"><div class="cm-bubble${m.flagged ? " is-flagged" : ""}">${who}${reply}${body}
      <span class="cm-meta">${m.edited && !m.deleted ? "edited · " : ""}${escapeHTML(hhmm(m.created_at))} ${tickHTML(m)}</span></div>${menu}</div>`;
  }

  /** Draw the messages. Skipped when nothing changed, and held back while a menu is open or a voice message is playing
      (so a new message never cuts off someone who is listening); it is drawn as soon as they finish. */
  function renderMessages(force) {
    const box = $("chat-messages"); if (!box) return;
    const html = (S.hasMore ? '<button type="button" class="cm-older" data-load-older>Load earlier messages</button>' : "") + S.messages.map((m, i) => bubbleHTML(m, S.messages[i - 1])).join("");
    if (!force && box.dataset.sig === html) return;
    if (!force && (box.querySelector(".cm-menu") || [...box.querySelectorAll("audio")].some((a) => !a.paused))) { S.dirty = true; return; }
    box.innerHTML = html; box.dataset.sig = html; S.dirty = false;
  }
  function scrollToBottom(force) {
    const box = $("chat-scroll"); if (!box) return;
    const near = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
    if (force || near) requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
  }
  /* When a thread opens, pictures, suggestions and translations settle in over the next second. Without this the view
     landed in the middle, then jumped down (or up) as each one arrived. Hold the bottom until things settle, and
     let go the moment the person scrolls themselves. */
  function holdBottom(ms = 1400) {
    const box = $("chat-scroll"); if (!box) return;
    let stopped = false;
    const stick = () => { if (!stopped) box.scrollTop = box.scrollHeight; };
    const stop = () => { stopped = true; box.removeEventListener("wheel", stop); box.removeEventListener("touchstart", stop); box.removeEventListener("load", onLoad, true); };
    const onLoad = () => stick();
    box.addEventListener("wheel", stop, { passive: true }); box.addEventListener("touchstart", stop, { passive: true });
    box.addEventListener("load", onLoad, true);               // images do not bubble: catch them on the way down
    S.settling = true;
    [0, 120, 350, 800].forEach(t => setTimeout(stick, t));
    setTimeout(() => { stop(); S.settling = false; }, ms);
  }
  function upsertMessage(m) {
    const i = S.messages.findIndex((x) => x.id === m.id);
    if (i >= 0) S.messages[i] = m; else { S.messages.push(m); S.messages.sort((a, b) => a.id - b.id); }
  }

  /* ---------------------------------------------------------------- read, typing, suggestions */
  async function markRead() {
    if (!S.activeId || !S.messages.length || document.hidden) return;
    const last = S.messages[S.messages.length - 1].id; if (last < 1) return;
    try { await post(`/api/chat/conversations/${S.activeId}/read`, { up_to_id: last }); const c = S.conversations.find((x) => x.id === S.activeId); if (c) c.unread = 0; renderList(); } catch (_) { /* ignore */ }
  }
  function postTyping() {
    const now = Date.now();
    if (!S.activeId || now - S.lastTypingPost < 3000) return;
    S.lastTypingPost = now;
    post(`/api/chat/conversations/${S.activeId}/typing`).catch(() => {});
  }
  async function loadSuggestions() {
    const bar = $("chat-suggest"); if (!bar || !S.activeId) return;
    const id = S.activeId, last = S.messages[S.messages.length - 1];
    if (!last || last.mine || last.kind !== "text" || last.deleted) { bar.hidden = true; return; }
    try {
      const { suggestions } = await api(`/api/chat/conversations/${id}/suggestions`);
      if (id !== S.activeId) return;
      bar.innerHTML = suggestions.map((s) => `<button type="button" class="cm-chip" data-suggest="${escapeHTML(s)}">${escapeHTML(s)}</button>`).join("");
      bar.hidden = !suggestions.length;
    } catch (_) { bar.hidden = true; }
  }

  /* ---------------------------------------------------------------- automatic translation */
  async function translateOne(id, lang) {
    try { const { text } = await post(`/api/chat/messages/${id}/translate`, { target: lang }); S.translations.set(id, text); renderMessages(); } catch (error) { toast(error.message); }
  }
  async function autoTranslateVisible() {
    const lang = S.settings && S.settings.translate_to;
    if (!lang || !S.config || !S.config.ai) return;
    const todo = S.messages.filter((m) => !m.mine && m.kind === "text" && !m.deleted && !S.translations.has(m.id)).slice(-12);
    for (const m of todo) { try { const { text } = await post(`/api/chat/messages/${m.id}/translate`, { target: lang }); S.translations.set(m.id, text); } catch (_) { break; } }
    renderMessages();
  }

  /* ---------------------------------------------------------------- sending */
  /* Quick replies (traders): tap one and its text is placed in the message box, ready to edit and send. */
  let quickCache = null;
  async function toggleQuickReplies() {
    const box = $("chat-suggest");
    if (!box) return;
    if (!box.hidden && box.dataset.mode === "quick") { box.hidden = true; box.dataset.mode = ""; return; }
    box.dataset.mode = "quick"; box.hidden = false; box.innerHTML = '<span class="muted">Loading…</span>';
    try { if (!quickCache) quickCache = (await api("/api/trader/quick-replies")).replies; } catch (_) { box.innerHTML = '<span class="muted">Quick replies could not load.</span>'; return; }
    box.innerHTML = quickCache.length
      ? quickCache.map(r => `<button type="button" class="cm-chip" data-quick-reply="${r.id}" title="${escapeHTML(r.body)}">${escapeHTML(r.title)}</button>`).join("")
      : '<span class="muted">No quick replies yet.</span> <button type="button" class="cm-chip" data-quick-add>＋ Add one</button>';
  }
  function useQuickReply(id) {
    const r = (quickCache || []).find(x => String(x.id) === String(id)); const input = $("chat-input");
    if (!r || !input) return;
    input.value = (input.value ? input.value + " " : "") + r.body; autosize(); focusIfDesktop(input);
    const box = $("chat-suggest"); box.hidden = true; box.dataset.mode = "";
  }
  window.resetQuickRepliesCache = () => { quickCache = null; };
  function autosize() { const t = $("chat-input"); if (!t) return; t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 140) + "px"; $("chat-send").hidden = !t.value.trim(); $("chat-mic").hidden = !!t.value.trim(); }

  async function sendText() {
    const input = $("chat-input"); if (!input || !S.activeId) return;
    const text = input.value.trim(); if (!text) return;
    if (S.editing) return saveEdit(text);
    const temp = { id: -Date.now(), conversation_id: S.activeId, mine: true, kind: "text", body: text, created_at: new Date().toISOString(), pending: true, reply_to: S.replyTo ? { id: S.replyTo.id, sender_id: S.replyTo.mine ? S.meId : 0, body: S.replyTo.body || "", kind: "text" } : null };
    const replyId = S.replyTo ? S.replyTo.id : null;
    input.value = ""; autosize(); S.replyTo = null; renderReplyBar();
    S.messages.push(temp); renderMessages(); scrollToBottom(true);
    try {
      const { message } = await post(`/api/chat/conversations/${S.activeId}/messages`, { body: text, reply_to_id: replyId });
      S.messages = S.messages.filter((m) => m.id !== temp.id); upsertMessage(message); renderMessages(); scrollToBottom(true);
      const c = S.conversations.find((x) => x.id === S.activeId); if (c) { c.last_preview = text.slice(0, 80); }
      S.suggestions = []; const bar = $("chat-suggest"); if (bar) bar.hidden = true;
      loadConversations().then(renderList);
    } catch (error) {
      S.messages = S.messages.filter((m) => m.id !== temp.id); renderMessages();
      input.value = text; autosize();
      toast(error.message);
    }
  }
  async function saveEdit(text) {
    const id = S.editing.id;
    try { const { message } = await api(`/api/chat/messages/${id}`, { method: "PATCH", body: JSON.stringify({ body: text }) }); upsertMessage(message); S.editing = null; $("chat-input").value = ""; autosize(); renderReplyBar(); renderMessages(); }
    catch (error) { toast(error.message); }
  }
  function renderReplyBar() {
    const bar = $("chat-reply-bar"); if (!bar) return;
    const m = S.editing || S.replyTo;
    if (!m) { bar.hidden = true; bar.innerHTML = ""; return; }
    bar.hidden = false;
    bar.innerHTML = `<div><b>${S.editing ? "Edit message" : "Reply to " + (m.mine ? "yourself" : escapeHTML(S.active.other.name))}</b><span>${escapeHTML((m.body || (m.kind === "image" ? "📷 Photo" : "🎤 Voice message")).slice(0, 90))}</span></div><button type="button" class="cm-icon-btn" data-cancel-reply aria-label="Cancel">✕</button>`;
  }

  async function sendFile(kind, file, extra = {}) {
    if (!S.activeId) return;
    const form = new FormData(); form.append("file", file, file.name || (kind === "voice" ? "voice.webm" : "photo.jpg")); form.append("kind", kind);
    Object.entries(extra).forEach(([k, v]) => form.append(k, v));
    if (S.replyTo) form.append("reply_to_id", S.replyTo.id);
    const temp = { id: -Date.now(), conversation_id: S.activeId, mine: true, kind: "text", body: kind === "image" ? "Sending picture…" : "Sending voice message…", created_at: new Date().toISOString(), pending: true };
    S.messages.push(temp); renderMessages(); scrollToBottom(true); S.replyTo = null; renderReplyBar();
    try {
      const { message } = await api(`/api/chat/conversations/${S.activeId}/messages`, { method: "POST", body: form });
      S.messages = S.messages.filter((m) => m.id !== temp.id); upsertMessage(message); renderMessages(); scrollToBottom(true); loadConversations().then(renderList);
    } catch (error) { S.messages = S.messages.filter((m) => m.id !== temp.id); renderMessages(); toast(error.message); }
  }

  async function pickPicture(file) {
    if (!file) return;
    if (!/^image\/(jpeg|png|webp)$/.test(file.type)) { toast("Only JPEG, PNG or WebP pictures can be sent."); return; }
    if (file.size > 5 * 1024 * 1024) { toast("Pictures can be 5 MB at most."); return; }
    let chosen = file, url = URL.createObjectURL(file);
    const picker = document.createElement("input");                       // "Replace": pick a different picture without leaving this pop-up
    picker.type = "file"; picker.accept = "image/jpeg,image/png,image/webp"; picker.hidden = true; document.body.appendChild(picker);
    const onClick = (e) => { if (e.target.closest("#cm-replace")) picker.click(); };
    picker.addEventListener("change", () => {
      const f = picker.files[0]; picker.value = ""; if (!f) return;
      if (!/^image\/(jpeg|png|webp)$/.test(f.type)) { toast("Only JPEG, PNG or WebP pictures can be sent."); return; }
      if (f.size > 5 * 1024 * 1024) { toast("Pictures can be 5 MB at most."); return; }
      chosen = f; URL.revokeObjectURL(url); url = URL.createObjectURL(f);
      const img = document.querySelector("#ui-modal .cm-preview"); if (img) img.src = url;
    });
    document.addEventListener("click", onClick);
    const caption = await uiDialog(`<h2 id="ui-modal-title">Send this picture?</h2><div class="cm-preview-wrap"><img class="cm-preview" src="${url}" alt="Preview"><button type="button" class="cm-replace" id="cm-replace">Replace</button></div><input id="cm-caption" class="cm-caption" maxlength="300" placeholder="Add a caption (optional)" aria-label="Caption"><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok data-autofocus>Send</button></div>`, () => $("cm-caption").value.trim());
    document.removeEventListener("click", onClick); picker.remove();
    URL.revokeObjectURL(url);
    if (caption !== null) await sendFile("image", chosen, { body: caption });
  }

  /* ---------------------------------------------------------------- voice notes */
  async function toggleRecording() {
    if (S.recorder) return finishRecording(true);
    if (!navigator.mediaDevices || !window.MediaRecorder) { toast("Voice messages are not supported on this browser."); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (_) { toast("Allow the microphone to send voice messages."); return; }
    const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
    const rec = new MediaRecorder(stream, type ? { mimeType: type } : undefined), chunks = [];
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    S.recorder = { rec, stream, chunks, started: Date.now(), cancelled: false, type: rec.mimeType || type };
    rec.start(250);
    const bar = $("chat-reply-bar"); bar.hidden = false;
    bar.innerHTML = `<div class="cm-rec"><i class="cm-rec-dot"></i><b id="cm-rec-time">0:00</b><span>Recording…</span></div><button type="button" class="outline-button" data-rec-cancel>Cancel</button><button type="button" class="primary-button" data-rec-send>Send</button>`;
    S.recorder.timer = setInterval(() => { const s = Math.floor((Date.now() - S.recorder.started) / 1000); const t = $("cm-rec-time"); if (t) t.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; if (s >= 120) finishRecording(true); }, 500);
  }
  function finishRecording(send) {
    const r = S.recorder; if (!r) return; S.recorder = null;
    clearInterval(r.timer);
    r.rec.onstop = () => {
      r.stream.getTracks().forEach((t) => t.stop());
      renderReplyBar();
      const seconds = Math.max(1, Math.round((Date.now() - r.started) / 1000));
      if (send && r.chunks.length) sendFile("voice", new Blob(r.chunks, { type: r.type || "audio/webm" }), { duration: seconds });
    };
    try { r.rec.stop(); } catch (_) { r.stream.getTracks().forEach((t) => t.stop()); }
  }

  /* ---------------------------------------------------------------- offers */
  async function offerDialog(existingOfferId, product) {
    const c = S.active;
    // A counter-offer is about the product of the offer being answered, which may not be the pinned one.
    const countered = existingOfferId && S.messages.map((m) => m.offer).find((o) => o && o.id === Number(existingOfferId));
    const p = countered ? { name: countered.product_name, price: countered.list_price } : (product || (c && c.product)); if (!p) return;
    const html = `<div class="ui-icon" aria-hidden="true">💰</div><h2 id="ui-modal-title">${existingOfferId ? "Counter-offer" : "Make an offer"}</h2>
      <p class="ui-message">${escapeHTML(p.name)} · list price <strong>${money(p.price)}</strong></p>
      <label class="payout-label" for="offer-amount">Price for each (₦)</label><input id="offer-amount" class="payout-amount" type="number" inputmode="decimal" min="1" max="${p.price}" step="0.01" data-autofocus placeholder="${Math.round(p.price * 0.85)}">
      <label class="payout-label" for="offer-qty">How many</label><input id="offer-qty" class="payout-amount" type="number" inputmode="numeric" min="1" max="100" value="1">
      <p class="ui-error" role="alert"></p><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Send offer</button></div>`;
    const values = await uiDialog(html, () => {
      const amount = Number($("offer-amount").value), quantity = Math.round(Number($("offer-qty").value));
      if (!(amount > 0)) { setDialogError("Enter the price you would pay for each."); return undefined; }
      if (amount > p.price) { setDialogError("An offer must be lower than the list price."); return undefined; }
      if (!(quantity >= 1)) { setDialogError("Enter how many you want."); return undefined; }
      return { amount, quantity };
    });
    if (!values) return;
    try {
      if (existingOfferId) await post(`/api/chat/offers/${existingOfferId}/respond`, { action: "counter", ...values });
      else await post(`/api/chat/conversations/${S.activeId}/offers`, product ? { ...values, product_id: product.id } : values);
      await syncNow();
    } catch (error) { toast(error.message); }
  }
  /* The TRADER prices the pinned product for this one buyer: price, quantity, delivery and how long it lasts. */
  async function traderOfferDialog(product) {
    const c = S.active, p = product || (c && c.product); if (!p) { toast("Open a product in this chat first."); return; }
    const html = `<div class="ui-icon" aria-hidden="true">🎁</div><h2 id="ui-modal-title">Special offer for ${escapeHTML(c.other.name)}</h2>
      <p class="ui-message">${escapeHTML(p.name)} · list price <strong>${money(p.price)}</strong>. Only this buyer can use it.</p>
      <label class="payout-label" for="so-amount">Price for each (₦)</label><input id="so-amount" class="payout-amount" type="number" inputmode="decimal" min="1" max="${p.price}" step="0.01" data-autofocus placeholder="${Math.round(p.price * 0.85)}">
      <label class="payout-label" for="so-qty">Quantity allowed</label><input id="so-qty" class="payout-amount" type="number" inputmode="numeric" min="1" max="100" value="1">
      <label class="payout-label" for="so-delivery">Delivery</label><select id="so-delivery" class="payout-amount"><option value="default">Same as the product</option><option value="free">Free delivery</option><option value="fee">Delivery fee…</option></select>
      <div id="so-fee-wrap" hidden><label class="payout-label" for="so-fee">Delivery fee (₦)</label><input id="so-fee" class="payout-amount" type="number" inputmode="numeric" min="1" max="1000000" step="1"></div>
      <label class="payout-label" for="so-hours">The offer lasts</label><select id="so-hours" class="payout-amount"><option value="6">6 hours</option><option value="24">24 hours</option><option value="48" selected>2 days</option><option value="72">3 days</option><option value="168">7 days</option><option value="336">14 days</option></select>
      <p class="ui-error" role="alert"></p><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Send offer</button></div>`;
    const values = await uiDialog(html, () => {
      const amount = Number($("so-amount").value), quantity = Math.round(Number($("so-qty").value)), delivery = $("so-delivery").value;
      if (!(amount > 0)) { setDialogError("Enter the special price for each."); return undefined; }
      if (amount > p.price) { setDialogError("The special price cannot be higher than the list price."); return undefined; }
      if (!(quantity >= 1)) { setDialogError("Enter how many this buyer may buy."); return undefined; }
      const out = { amount, quantity, delivery, hours: Number($("so-hours").value), product_id: p.id };
      if (delivery === "fee") { out.delivery_fee = Number($("so-fee").value); if (!(out.delivery_fee > 0)) { setDialogError("Enter the delivery fee."); return undefined; } }
      return out;
    });
    if (!values) return;
    try { await post(`/api/chat/conversations/${S.activeId}/trader-offer`, values); await syncNow(); toast("Special offer sent."); } catch (error) { toast(error.message); }
  }
  document.addEventListener("change", (event) => { if (event.target.id === "so-delivery") $("so-fee-wrap").hidden = event.target.value !== "fee"; });

  async function respondOffer(id, action) {
    if (action === "decline" && !(await confirmDanger({ title: "Decline this offer?", message: "The other person will be told.", tone: "warn" }))) return;
    try { await post(`/api/chat/offers/${id}/respond`, { action }); await syncNow(); } catch (error) { toast(error.message); }
  }
  async function buyAtOffer(id, qty) {
    try {
      if (typeof addOfferToCart !== "function") throw new Error("The cart is not ready.");
      addOfferToCart(id, qty); toast("Added to your cart at the agreed price."); showPage("cart");
    } catch (error) { toast(error.message); }
  }


  /* Keep the open conversation exactly as tall as the visible screen (so the keyboard never pushes the message box away). */
  (function () {
    const vv = window.visualViewport; if (!vv) return;
    const sync = () => {
      if (document.body.classList.contains("chat-thread-open") && window.scrollY) window.scrollTo(0, 0);
      const root = document.documentElement.style;
      root.setProperty("--vv-h", vv.height + "px"); root.setProperty("--vv-top", vv.offsetTop + "px");
      if (document.body.classList.contains("chat-thread-open")) { const box = $("chat-scroll"); if (box && vv.height < innerHeight - 80 && box.scrollHeight - box.scrollTop - box.clientHeight < 400) box.scrollTop = box.scrollHeight; window.scrollTo(0, 0); }
    };
    vv.addEventListener("resize", sync); vv.addEventListener("scroll", sync); sync();
    new MutationObserver(() => requestAnimationFrame(sync)).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  })();

  /* Press and hold a message (or the product card inside it) to open the same menu as the three dots. */
  (function () {
    let timer = null, start = null, fired = null;
    const clear = () => { clearTimeout(timer); timer = null; };
    document.addEventListener("pointerdown", (event) => {
      if (event.button > 0 && event.pointerType === "mouse") return;
      const bubble = event.target.closest && event.target.closest("#chat-messages .cm-bubble");
      if (!bubble || event.target.closest("a, button.cm-more, audio, input, textarea, [data-offer-respond], [data-offer-counter], [data-offer-withdraw], [data-offer-buy]")) return;
      const row = bubble.closest(".cm-row"), id = row && Number(row.dataset.messageId); if (!id) return;
      start = [event.clientX, event.clientY];
      timer = setTimeout(() => { timer = null; fired = row; setTimeout(() => { fired = null; }, 700); if (navigator.vibrate) navigator.vibrate(10); openMessageMenu(id, bubble); }, 450);
    });
    document.addEventListener("pointermove", (event) => { if (timer && start && Math.hypot(event.clientX - start[0], event.clientY - start[1]) > 8) clear(); });
    ["pointerup", "pointercancel", "pointerleave", "scroll"].forEach((name) => document.addEventListener(name, clear, true));
    document.addEventListener("contextmenu", (event) => { if (event.target.closest && event.target.closest("#chat-messages .cm-bubble")) event.preventDefault(); });
    document.addEventListener("click", (event) => {         // the tap that ends a long press must not also open the product
      if (fired && event.target.closest && !event.target.closest(".cm-menu") && fired.contains(event.target)) { event.stopPropagation(); event.preventDefault(); }
      fired = null;
    }, true);
  })();

  /* ---------------------------------------------------------------- message menu, block, report */
  function openMessageMenu(id, anchor) {
    document.querySelectorAll(".cm-menu").forEach((n) => n.remove());
    const m = S.messages.find((x) => x.id === id); if (!m) return;
    const items = [["reply", "↩ Reply"]];
    if (m.kind === "text") items.push(["copy", "⧉ Copy"]);
    if (m.mine && m.kind === "text" && !(m.meta && m.meta.shared_product) && Date.now() - new Date(m.created_at) < 15 * 60 * 1000) items.push(["edit", "✎ Edit"]);
    if (m.kind === "text" && !m.mine && S.config && S.config.ai) items.push(["translate", "🌐 Translate"]);
    if (m.meta && m.meta.shared_product && S.active && S.active.kind === "direct" && !S.active.order && !S.active.blocked && !m.deleted)
      items.push(["offer", S.active.my_role === "trader" ? "🎁 Make a special offer" : "💰 Make an offer"]);
    if (m.mine) items.push(["delete", "🗑 Delete for everyone"]); else if (S.active && S.active.kind === "direct") items.push(["report", "⚑ Report"]);
    const menu = document.createElement("div"); menu.className = "cm-menu"; menu.setAttribute("role", "menu");
    menu.innerHTML = items.map(([k, label]) => `<button type="button" role="menuitem" data-menu-action="${k}" data-id="${id}">${label}</button>`).join("");
    anchor.closest(".cm-row").appendChild(menu);
    menu._t = Date.now();
    // keep the menu fully visible: open upward when there is no room below
    const box = $("chat-messages"), mr = menu.getBoundingClientRect(), br = box ? box.getBoundingClientRect() : { top: 0, bottom: innerHeight };
    if (mr.bottom > br.bottom - 4) {
      const ar = anchor.getBoundingClientRect();
      if (ar.top - mr.height > br.top + 4) { menu.style.top = "auto"; menu.style.bottom = "calc(100% - 8px)"; }
      else menu.scrollIntoView({ block: "nearest" });
    }
    setTimeout(() => document.addEventListener("click", () => { menu.remove(); if (S.dirty) renderMessages(); }, { once: true }), 0);
  }
  async function menuAction(action, id) {
    const m = S.messages.find((x) => x.id === id); if (!m) return;
    if (action === "reply") { S.replyTo = m; S.editing = null; renderReplyBar(); focusChatInput($("chat-input")); }
    else if (action === "copy") { try { await navigator.clipboard.writeText(m.body); toast("Copied."); } catch (_) { toast("Could not copy."); } }
    else if (action === "edit") { S.editing = m; S.replyTo = null; $("chat-input").value = m.body; autosize(); renderReplyBar(); focusChatInput($("chat-input")); }
    else if (action === "translate") translateOne(id, (S.settings && S.settings.translate_to) || "en");
    else if (action === "delete") { if (await confirmDanger({ title: "Delete this message?", message: "It will be deleted for everyone in this chat." })) { try { await api(`/api/chat/messages/${id}`, { method: "DELETE" }); await syncNow(); } catch (error) { toast(error.message); } } }
    else if (action === "report") reportDialog(id);
    else if (action === "offer" && m.meta && m.meta.shared_product) {
      const sp = m.meta.shared_product, product = { id: Number(sp.id), name: sp.name, price: Number(sp.price) };
      if (S.active && S.active.my_role === "trader") traderOfferDialog(product); else offerDialog(null, product);
    }
  }
  async function reportDialog(messageId) {
    const c = S.active; if (!c) return;
    const reasons = { spam: "Spam", scam: "Scam or fraud", harassment: "Harassment or abuse", inappropriate: "Inappropriate content", fake: "Fake or misleading", other: "Something else" };
    const values = await uiDialog(`<div class="ui-icon danger" aria-hidden="true">⚑</div><h2 id="ui-modal-title">Report this ${messageId ? "message" : "chat"}</h2><p class="ui-message">The team will review it. They can read this chat only because you reported it.</p>
      <select id="rp-reason" class="cm-select" aria-label="Reason">${Object.entries(reasons).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      <textarea id="rp-details" class="order-message-text" rows="3" maxlength="500" placeholder="Tell us what happened (optional)"></textarea><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button is-danger" data-ui-ok>Send report</button></div>`,
      () => ({ reason: $("rp-reason").value, details: $("rp-details").value.trim() }));
    if (!values) return;
    try { const r = await post("/api/chat/report", { conversation_id: c.id, message_id: messageId || null, ...values }); toast(r.message); } catch (error) { toast(error.message); }
  }
  function openHeadMenu(anchor) {
    document.querySelectorAll(".cm-menu").forEach((n) => n.remove());
    const c = S.active; if (!c) return;
    const menu = document.createElement("div"); menu.className = "cm-menu cm-menu-head"; menu.setAttribute("role", "menu");
    menu.innerHTML = `${c.blocked ? `<button type="button" role="menuitem" data-head-action="unblock">Unblock</button>` : `<button type="button" role="menuitem" data-head-action="block">Block</button>`}<button type="button" role="menuitem" data-head-action="report">Report</button><button type="button" role="menuitem" data-head-action="translate">${S.autoTranslate ? "Stop translating" : "Translate this chat"}</button><button type="button" role="menuitem" data-head-action="delete">Delete chat</button>`;
    anchor.parentElement.appendChild(menu);
    setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }), 0);
  }
  async function headAction(action) {
    const c = S.active; if (!c) return;
    if (action === "block") { if (await confirmDanger({ title: `Block ${c.other.name}?`, message: "They will no longer be able to message or call you. You can unblock them anytime in chat settings." })) { try { await post("/api/chat/blocks", { user_id: c.other.id }); c.blocked = true; renderThread(); toast("Blocked."); } catch (e) { toast(e.message); } } }
    else if (action === "unblock") { try { await api(`/api/chat/blocks/${c.other.id}`, { method: "DELETE" }); c.blocked = false; renderThread(); toast("Unblocked."); } catch (e) { toast(e.message); } }
    else if (action === "report") reportDialog(null);
    else if (action === "translate") { if (!S.config.ai) { toast("Translation is not set up yet."); return; } const lang = (S.settings && S.settings.translate_to) || "en"; S.autoTranslate = !S.autoTranslate; if (S.autoTranslate) { S.settings.translate_to = S.settings.translate_to || "en"; autoTranslateVisible(); } else S.translations.clear(); renderMessages(); }
    else if (action === "delete") { if (await confirmDanger({ title: "Delete this chat?", message: "It is removed from your list only. The other person keeps their copy." })) { try { await api(`/api/chat/conversations/${c.id}`, { method: "DELETE" }); closeThread(); await loadConversations(); renderList(); } catch (e) { toast(e.message); } } }
  }

  /* Replying (menu or swipe) opens the keyboard right away, on phones too. It is called inside the tap/swipe itself, which is what
     lets iOS and Android show the keyboard. */
  function focusChatInput(input) {
    if (!input) return;
    try { input.focus({ preventScroll: true }); } catch (_) { input.focus(); }
    setTimeout(() => { if (document.activeElement !== input) { try { input.focus({ preventScroll: true }); } catch (_) {} } }, 80);
  }

  /* ---------------------------------------------------------------- settings + AI assistant */
  async function openSettings() {
    openUiSheet("Chat settings", "Privacy and controls", '<p class="muted" style="padding:16px">Loading…</p>');   // show the sheet on the first tap, fill it when the data arrives
    await Promise.all([loadConfig(), loadSettings()]);
    let blocked = []; try { blocked = (await api("/api/chat/blocks")).blocked; } catch (_) { /* ignore */ }
    const s = S.settings, langs = (S.config && S.config.languages) || {};
    const toggle = (key, label, hint) => `<label class="cm-toggle"><span><strong>${label}</strong><small>${hint}</small></span><input type="checkbox" data-setting="${key}" ${s[key] ? "checked" : ""}></label>`;
    openUiSheet("Chat settings", "Privacy and controls", `
      <section class="sheet-card"><h3>Privacy</h3>
        ${toggle("show_online", "Show when I'm online", "If off, you also can't see when others are online.")}
        ${toggle("read_receipts", "Read receipts", "If off, others can't see when you read their messages (and you can't see theirs).")}
        ${currentUser.role === "trader" ? toggle("allow_new_chats", "Accept new chats", "Turn off to stop new buyers starting a chat. Existing chats continue.") : ""}
      </section>
      <section class="sheet-card"><h3>Smart features</h3>
        ${toggle("smart_replies", "Suggested replies", "Show quick reply buttons under new messages.")}
        <label class="cm-field"><span><strong>Translate messages to</strong><small>${S.config && S.config.ai ? "Messages from others are translated automatically." : "Translation needs the AI service, which is not set up yet."}</small></span>
          <select id="chat-translate-to" class="cm-select" ${S.config && S.config.ai ? "" : "disabled"}><option value="">Off</option>${Object.entries(langs).map(([k, v]) => `<option value="${k}" ${s.translate_to === k ? "selected" : ""}>${escapeHTML(v)}</option>`).join("")}</select></label>
      </section>
      <section class="sheet-card"><h3>Blocked people</h3>${blocked.length ? blocked.map((b) => `<div class="cm-blocked-row"><span>${escapeHTML(b.name)}</span><button type="button" class="outline-button" data-unblock-sheet="${b.id}">Unblock</button></div>`).join("") : '<p class="muted">You have not blocked anyone.</p>'}</section>`);
  }
  async function saveSetting(patch) {
    try { const { settings } = await api("/api/chat/settings", { method: "PUT", body: JSON.stringify(patch) }); S.settings = settings; toast("Saved."); if (patch.translate_to !== undefined) { S.translations.clear(); S.autoTranslate = !!settings.translate_to; autoTranslateVisible(); } } catch (error) { toast(error.message); await loadSettings(); }
  }
  function openAssistant() {
    const turns = [];
    openUiSheet("STECH MART assistant", "AI helper", `<div class="cm-ai" id="cm-ai"><div class="cm-ai-log" id="cm-ai-log" role="log" aria-live="polite"><div class="cm-bubble cm-ai-hello">Hi! Ask me how STECH MART works: offers, payments and escrow, delivery, safety… I can't see your account or take actions.</div></div>
      <form class="cm-ai-form" id="cm-ai-form"><input id="cm-ai-input" maxlength="500" placeholder="Ask a question" aria-label="Ask a question" autocomplete="off"><button type="submit" class="primary-button">Ask</button></form></div>`);
    $("cm-ai-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const input = $("cm-ai-input"), log = $("cm-ai-log"), text = input.value.trim(); if (!text) return;
      input.value = ""; turns.push({ role: "user", content: text });
      log.insertAdjacentHTML("beforeend", `<div class="cm-row is-mine"><div class="cm-bubble"><p class="cm-text">${escapeHTML(text)}</p></div></div><div class="cm-row is-theirs" id="cm-ai-wait"><div class="cm-bubble">…</div></div>`);
      log.scrollTop = log.scrollHeight;
      try { const { reply } = await post("/api/chat/assistant", { messages: turns }); turns.push({ role: "assistant", content: reply }); $("cm-ai-wait").outerHTML = `<div class="cm-row is-theirs"><div class="cm-bubble"><p class="cm-text">${escapeHTML(reply)}</p></div></div>`; }
      catch (error) { turns.pop(); $("cm-ai-wait").outerHTML = `<div class="cm-system"><span>${escapeHTML(error.message)}</span></div>`; }
      log.scrollTop = log.scrollHeight;
    });
  }

  /* ---------------------------------------------------------------- real-time sync */
  async function syncNow() { S.nextSync = 0; await doSync(); }
  async function doSync() {
    if (S.syncing || !currentUser) return;
    S.syncing = true;
    try {
      const q = new URLSearchParams(); if (S.lastEvent != null) q.set("since", S.lastEvent); if (S.activeId) q.set("active", S.activeId);
      const d = await api("/api/chat/sync?" + q.toString());
      const first = S.lastEvent == null; if (!first && (d.events.length || d.messages.length)) S.lastActivity = Date.now(); S.lastEvent = d.last_event_id;
      setBadge(d.unread_total);
      if (first) { await loadConversations(); renderList(); }
      let listDirty = false;
      for (const m of d.messages) {
        if (m.conversation_id === S.activeId) { upsertMessage(m); }
        listDirty = true;
        if (m.kind === "offer" || m.kind === "system") { /* context (order status, offer state) may have changed */ if (m.conversation_id === S.activeId) refreshContext(); }
      }
      for (const e of d.events) { if (e.type === "read" && e.conversation_id === S.activeId && S.receipts) S.receipts.read_id = Math.max(S.receipts.read_id || 0, e.payload.last_read_id); else if (e.type === "call" && window.ChatCalls) window.ChatCalls.handle(e); }
      if (S.activeId) {
        S.typing = d.typing && d.typing.length > 0;
        if (d.receipts) S.receipts = d.receipts; if (d.presence) S.presence = d.presence;
        const st = $("chat-head-status"); if (st) st.innerHTML = statusLine();
        if (d.messages.some((m) => m.conversation_id === S.activeId)) { const box = $("chat-scroll"), wasNear = !box || box.scrollHeight - box.scrollTop - box.clientHeight < 140; renderMessages(); scrollToBottom(wasNear);
          if (!wasNear) { const jump = $("chat-jump"); if (jump) jump.classList.add("has-new"); }       // reading older messages: do not yank the view, just point at the new one
          markRead(); loadSuggestions(); autoTranslateVisible(); }
        else renderMessages();
      }
      if (listDirty) { await loadConversations(); renderList(); }
    } catch (error) { if (error.status === 401) S.lastEvent = null; }
    finally { S.syncing = false; }
  }
  async function refreshContext() {
    try { const data = await api(`/api/chat/conversations/${S.activeId}?before=999999999`); S.active = data.conversation; const ctx = $("chat-context"); if (ctx) ctx.innerHTML = contextBarHTML(); } catch (_) { /* ignore */ }
  }

  function resetFor(user) { S.meId = user ? user.id : null; S.lastEvent = null; S.conversations = []; S.activeId = null; S.active = null; S.messages = []; S.settings = null; S.config = null; setBadge(0); const btn = $("header-chat-button"); if (btn) btn.hidden = !user; }
  setInterval(() => {
    if ((currentUser ? currentUser.id : null) !== S.meId) resetFor(currentUser);
    if (!currentUser) return;
    const now = Date.now();
    if (now - S.lastWake > 60000 && !document.hidden) { S.lastWake = now; }
    S.lastWake = now;
    const onChat = activePage === "chat", calling = window.ChatCalls && window.ChatCalls.busy();
    /* Poll gently: fast only while a call or an open conversation is active, and back off when nothing changes. */
    const idleFor = now - (S.lastActivity || now);
    const base = calling ? 800 : document.hidden ? 45000 : onChat ? 2500 : 10000;
    const wait = calling ? base : Math.min(base * (idleFor > 120000 ? 4 : idleFor > 30000 ? 2 : 1), 60000);
    if (!S.syncing && now - S.nextSync >= wait) { S.nextSync = now; doSync(); }
  }, 500);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { S.nextSync = 0; S.lastActivity = Date.now(); markRead(); } });
  ["pointerdown", "keydown"].forEach((name) => document.addEventListener(name, () => { S.lastActivity = Date.now(); }, { passive: true }));


  /* ---------------------------------------------------------------- touch gestures: swipe a message right to reply; swipe a header card sideways to clear it */
  function clearContext(kind) {
    try { localStorage.setItem(ctxKey(kind), "1"); } catch (_) {}
    const box = $("chat-context"); if (box) box.innerHTML = contextBarHTML();
  }
  let sw = null, swipedAt = 0;
  document.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "mouse" || !event.isPrimary || !event.target.closest) return;
    if (event.target.closest("button, a, audio, video, input, textarea, select, .cm-menu")) return;
    const row = event.target.closest("#chat-messages .cm-row[data-message-id]");
    const card = row ? null : event.target.closest("#chat-context .cm-context");
    const el = row || card; if (!el) return;
    sw = { el, row: !!row, x: event.clientX, y: event.clientY, dx: 0, axis: null, id: row ? Number(row.dataset.messageId) : 0, kind: card ? card.dataset.ctxKind : "" };
  }, { passive: true });
  document.addEventListener("pointermove", (event) => {
    if (!sw || !event.isPrimary) return;
    const rawX = event.clientX - sw.x, rawY = event.clientY - sw.y;
    if (!sw.axis) {
      if (Math.abs(rawX) < 8 && Math.abs(rawY) < 8) return;
      sw.axis = Math.abs(rawX) > Math.abs(rawY) * 1.4 ? "x" : "y";
      if (sw.axis === "y") { sw = null; return; }
      sw.el.classList.add("is-swiping");
    }
    sw.dx = sw.row ? Math.max(0, Math.min(rawX, 96)) : Math.max(-220, Math.min(rawX, 220));
    sw.el.style.transform = `translateX(${sw.dx}px)`;
    if (sw.row) sw.el.style.setProperty("--sw", String(Math.min(1, sw.dx / 56)));
    else sw.el.style.opacity = String(Math.max(0.25, 1 - Math.abs(sw.dx) / 260));
  }, { passive: true });
  function endSwipe(cancelled) {
    if (!sw) return; const g = sw; sw = null;
    if (g.axis !== "x") return;
    swipedAt = Date.now();
    g.el.classList.remove("is-swiping");
    g.el.style.transform = ""; g.el.style.opacity = ""; g.el.style.removeProperty("--sw");
    if (cancelled) return;
    if (g.row && g.dx >= 56) {
      const m = S.messages.find((x) => x.id === g.id);
      if (m && !m.deleted && m.id > 0 && !(S.active && S.active.blocked)) {
        S.replyTo = m; S.editing = null; renderReplyBar(); try { navigator.vibrate && navigator.vibrate(12); } catch (_) {}
        focusChatInput($("chat-input"));
      }
    } else if (!g.row && Math.abs(g.dx) >= 90) clearContext(g.kind);
  }
  document.addEventListener("pointerup", () => endSwipe(false), { passive: true });
  document.addEventListener("pointercancel", () => endSwipe(true), { passive: true });
  document.addEventListener("click", (event) => { if (Date.now() - swipedAt < 400 && event.target.closest && event.target.closest("#chat-messages, #chat-context")) { event.stopPropagation(); event.preventDefault(); } }, true);
  document.addEventListener("click", (event) => {
    const x = event.target.closest && event.target.closest("[data-ctx-dismiss]");
    if (x) { event.preventDefault(); clearContext(x.dataset.ctxDismiss); }
  });

  /* ---------------------------------------------------------------- events */
  document.addEventListener("click", (event) => {
    const t = event.target; if (!t.closest) return;
    let el;
    if ((el = t.closest("[data-open-chat]"))) { event.preventDefault(); openChatPage(); return; }
    if ((el = t.closest("[data-open-support]"))) { event.preventDefault(); window.openSupportChat(); return; }
    if ((el = t.closest("[data-chat-product]"))) { event.preventDefault(); window.startChatAboutProduct(el.dataset.chatProduct); return; }
    if ((el = t.closest("[data-chat-order-item]"))) { event.preventDefault(); window.startChatAboutOrder(el.dataset.chatOrderItem); return; }
    if (!$("page-chat") || !$("page-chat").contains(t) && !t.closest("#ui-sheet")) return;
    if (t.closest("[data-chat-more]")) { loadConversations(true).then(renderList); return; }
    if ((el = t.closest("[data-chat-filter]"))) { S.filter = el.dataset.chatFilter; S.conversations = []; S.listHasMore = false; document.querySelectorAll("[data-chat-filter]").forEach((b) => b.setAttribute("aria-selected", String(b === el))); loadConversations().then(renderList); return; }
    if ((el = t.closest("[data-open-conversation]"))) { openConversation(Number(el.dataset.openConversation), { highlight: el.dataset.highlight ? Number(el.dataset.highlight) : null }); return; }
    if (t.closest("#chat-back")) { closeThread(); return; }
    if (t.closest("#chat-quick-btn")) { toggleQuickReplies(); return; }
    if ((el = t.closest("[data-quick-reply]"))) { useQuickReply(el.dataset.quickReply); return; }
    if (t.closest("#chat-jump")) { const box = $("chat-scroll"); if (box) box.scrollTop = box.scrollHeight; return; }
    if (t.closest("[data-quick-add]")) {                       // "Add one": leave the thread properly, then open the page that adds them
      closeThread(); const box = $("chat-suggest"); if (box) { box.hidden = true; box.dataset.mode = ""; }
      showPage("trader-quick"); return;
    }
    if (t.closest("#chat-settings-btn")) { openSettings(); return; }
    if (t.closest("#chat-assistant-btn")) { openAssistant(); return; }
    if ((el = t.closest("[data-call]"))) { if (window.ChatCalls) window.ChatCalls.start(el.dataset.call); return; }
    if ((el = t.closest("#chat-menu-btn"))) { openHeadMenu(el); return; }
    if ((el = t.closest("[data-head-action]"))) { headAction(el.dataset.headAction); return; }
    if ((el = t.closest("[data-message-menu]"))) { openMessageMenu(Number(el.dataset.messageMenu), el); return; }
    if ((el = t.closest("[data-menu-action]"))) { menuAction(el.dataset.menuAction, Number(el.dataset.id)); return; }
    if (t.closest("[data-load-older]")) { loadOlder(); return; }
    if ((el = t.closest("[data-jump]"))) { ensureAndHighlight(Number(el.dataset.jump)); return; }
    if ((el = t.closest("[data-view-image]"))) { uiDialog(`<img class="cm-preview" src="${escapeHTML(el.dataset.viewImage)}" alt="Picture"><div class="ui-actions"><button type="button" class="primary-button" data-ui-cancel data-autofocus>Close</button></div>`); return; }
    if ((el = t.closest("[data-suggest]"))) { const i = $("chat-input"); i.value = el.dataset.suggest; autosize(); focusIfDesktop(i); return; }
    if ((el = t.closest("[data-translate]"))) { translateOne(Number(el.dataset.translate), (S.settings && S.settings.translate_to) || "en"); return; }
    if (t.closest("[data-cancel-reply]")) { const wasEditing = !!S.editing; S.replyTo = null; S.editing = null; if (wasEditing && $("chat-input")) { $("chat-input").value = ""; autosize(); } renderReplyBar(); return; }
    if (t.closest("#chat-offer-btn")) { (S.active && S.active.my_role === "trader" ? traderOfferDialog() : offerDialog(null)); return; }
    if ((el = t.closest("[data-offer-respond]"))) { respondOffer(Number(el.dataset.offerRespond), el.dataset.action); return; }
    if ((el = t.closest("[data-offer-counter]"))) { offerDialog(Number(el.dataset.offerCounter)); return; }
    if ((el = t.closest("[data-offer-withdraw]"))) { post(`/api/chat/offers/${el.dataset.offerWithdraw}/withdraw`).then(syncNow).catch((e) => toast(e.message)); return; }
    if ((el = t.closest("[data-offer-buy]"))) { buyAtOffer(Number(el.dataset.offerBuy), Number(el.dataset.qty)); return; }
    if (t.closest("#chat-mic")) { toggleRecording(); return; }
    if (t.closest("[data-rec-send]")) { finishRecording(true); return; }
    if (t.closest("[data-rec-cancel]")) { finishRecording(false); return; }
    if ((el = t.closest("[data-unblock]"))) { headAction("unblock"); return; }
    if ((el = t.closest("[data-unblock-sheet]"))) { api(`/api/chat/blocks/${el.dataset.unblockSheet}`, { method: "DELETE" }).then(() => { el.closest(".cm-blocked-row").remove(); toast("Unblocked."); }).catch((e) => toast(e.message)); return; }
  });
  for (const name of ["pause", "ended"]) document.addEventListener(name, (event) => { if (event.target.tagName === "AUDIO" && S.dirty) renderMessages(); }, true);
  document.addEventListener("submit", (event) => { if (event.target.id === "chat-composer") { event.preventDefault(); sendText(); } });
  document.addEventListener("input", (event) => {
    if (event.target.id === "chat-input") { autosize(); if (event.target.value.trim()) postTyping(); }
    if (event.target.id === "chat-search") { clearTimeout(searchTimer); const v = event.target.value; searchTimer = setTimeout(() => runSearch(v), 300); }
  });
  document.addEventListener("keydown", (event) => {
    if (event.target.id === "chat-input" && event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendText(); }
    if (event.key === "Escape" && S.editing) { S.editing = null; $("chat-input").value = ""; autosize(); renderReplyBar(); }
  });
  document.addEventListener("change", (event) => {
    if (event.target.id === "chat-file") { const f = event.target.files[0]; event.target.value = ""; pickPicture(f); }
    if (event.target.dataset && event.target.dataset.setting) saveSetting({ [event.target.dataset.setting]: event.target.checked });
    if (event.target.id === "chat-translate-to") saveSetting({ translate_to: event.target.value });
  });
})();
