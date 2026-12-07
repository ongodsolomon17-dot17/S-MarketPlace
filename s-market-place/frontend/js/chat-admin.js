"use strict";
/* ============================================================================
   chat-admin.js — the admin's "Messages & moderation" section (added to the Admin page).
   Support inbox (what members write from the About tab) with the sender's details and a reply box ·
   reports · flagged messages · audit log · chat analytics.
   Admins read a private chat only through a report or a flag, and every such view is logged on the server.
   ============================================================================ */
(function () {
  const $ = (id) => document.getElementById(id);
  const A = { tab: "support", status: "open", q: "", openId: null, lastId: 0, poll: null, report: null };
  const api = (url, options) => apiRequest(url, options);
  const post = (url, body) => api(url, { method: "POST", body: JSON.stringify(body || {}) });
  const when = (iso) => { try { return new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); } catch (_) { return ""; } };
  const REASONS = { spam: "Spam", scam: "Scam or fraud", harassment: "Harassment", inappropriate: "Inappropriate", fake: "Fake or misleading", other: "Other" };

  function ensurePanel() {
    const page = $("page-admin"); if (!page) return null;
    let panel = $("admin-chat");
    if (!panel) { panel = document.createElement("section"); panel.id = "admin-chat"; panel.className = "panel-list admin-chat"; ($("admin-pane-chat") || page).appendChild(panel); }
    return panel;
  }
  function shell() {
    const panel = ensurePanel(); if (!panel) return;
    panel.innerHTML = `<div class="panel-title-row"><div><p class="eyebrow">Messages &amp; moderation</p><h2>Support inbox and chat safety</h2></div></div>
      <div class="ac-tabs" role="tablist">${[["support", "Support inbox"], ["reports", "Reports"], ["flagged", "Flagged"], ["audit", "Audit log"], ["analytics", "Analytics"]].map(([k, l]) => `<button type="button" role="tab" data-ac-tab="${k}" aria-selected="${A.tab === k}">${l}${k === "support" ? ' <span class="cm-pill" id="ac-support-pill" hidden>0</span>' : ""}${k === "reports" ? ' <span class="cm-pill" id="ac-report-pill" hidden>0</span>' : ""}</button>`).join("")}</div>
      <div id="ac-body"></div>`;
    show();
  }
  function show() {
    clearInterval(A.poll);
    document.querySelectorAll("[data-ac-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.acTab === A.tab)));
    ({ support: supportView, reports: reportsView, flagged: flaggedView, audit: auditView, analytics: analyticsView })[A.tab]();
  }

  /* ---------- support inbox ---------- */
  async function supportView() {
    const body = $("ac-body");
    body.innerHTML = `<div class="ac-split"><div class="ac-list-col"><div class="ac-filters"><select id="ac-status" class="cm-select" aria-label="Show"><option value="open">Open</option><option value="closed">Closed</option><option value="all">All</option></select><input id="ac-q" class="cm-caption" type="search" placeholder="Search name, email, message" aria-label="Search the inbox"></div><div id="ac-list" class="ac-list"></div></div><div class="ac-detail" id="ac-detail"><p class="muted">Choose a conversation.</p></div></div>`;
    $("ac-status").value = A.status; $("ac-q").value = A.q;
    await loadSupportList();
    if (A.openId) openSupport(A.openId);
  }
  async function loadSupportList() {
    try {
      const d = await api(`/api/admin/support/conversations?status=${A.status}&q=${encodeURIComponent(A.q)}`);
      const pill = $("ac-support-pill"); if (pill) { pill.textContent = d.unread_total; pill.hidden = !d.unread_total; }
      $("ac-list").innerHTML = d.conversations.length ? d.conversations.map((c) => `<button type="button" class="chat-row${c.id === A.openId ? " is-active" : ""}${c.unread ? " has-unread" : ""}" data-ac-open="${c.id}"><span class="cm-avatar">${escapeHTML((c.sender.name || "?").slice(0, 1).toUpperCase())}</span><span class="chat-row-copy"><span class="chat-row-top"><strong>${escapeHTML(c.sender.name)}</strong><time>${escapeHTML(when(c.last_message_at))}</time></span><span class="chat-row-bottom"><span class="chat-row-preview">${escapeHTML(c.preview)}</span>${c.unread ? `<span class="cm-badge">${c.unread}</span>` : ""}</span><span class="cm-tag">@${escapeHTML(c.sender.username)} · ${escapeHTML(c.sender.role)}${c.status === "closed" ? " · closed" : ""}</span></span></button>`).join("") : '<p class="muted ac-pad">No conversations.</p>';
    } catch (error) { $("ac-list").innerHTML = `<p class="muted ac-pad">${escapeHTML(error.message)}</p>`; }
  }
  function senderCard(s) {
    return `<div class="ac-sender"><div class="cm-avatar">${escapeHTML((s.name || "?").slice(0, 1).toUpperCase())}</div><div class="ac-sender-grid">
      <strong>${escapeHTML(s.name)}${s.is_verified ? verifiedBadgeHTML(true, true) : ""}</strong>
      <span>@${escapeHTML(s.username)} · ${escapeHTML(s.role)}${s.store_name ? " · " + escapeHTML(s.store_name) : ""}</span>
      <span>✉ <a href="mailto:${escapeHTML(s.email)}">${escapeHTML(s.email)}</a></span><span>📞 ${escapeHTML(s.phone || "—")}</span>
      <span>Member since ${escapeHTML(new Date(s.joined).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }))} · ${s.paid_orders} paid order${s.paid_orders === 1 ? "" : "s"}</span>
      ${s.last_seen ? `<span>Last seen ${escapeHTML(when(s.last_seen))}</span>` : ""}${s.chat_paused_until ? `<span class="ac-warn">Chat paused until ${escapeHTML(when(s.chat_paused_until))}</span>` : ""}</div></div>`;
  }
  async function openSupport(id) {
    A.openId = id; A.lastId = 0;
    try {
      const d = await api(`/api/admin/support/conversations/${id}`);
      const detail = $("ac-detail"); if (!detail) return;
      detail.innerHTML = `${senderCard(d.sender)}
        <div class="ac-thread" id="ac-thread" role="log" aria-live="polite">${d.messages.map(msgHTML).join("")}</div>
        <form class="ac-reply" id="ac-reply"><textarea id="ac-reply-text" rows="2" maxlength="2000" placeholder="Reply as STECH MART Support" aria-label="Reply"></textarea><div class="ac-reply-actions"><button type="submit" class="primary-button">Send reply</button>
          <button type="button" class="outline-button" data-ac-status="${d.conversation.status === "open" ? "closed" : "open"}">${d.conversation.status === "open" ? "Close conversation" : "Reopen"}</button><button type="button" class="outline-button is-danger-outline" data-ac-pause="${d.sender.id}">Pause chat</button></div></form>`;
      A.lastId = d.messages.length ? d.messages[d.messages.length - 1].id : 0;
      const t = $("ac-thread"); t.scrollTop = t.scrollHeight;
      clearInterval(A.poll); A.poll = setInterval(pollSupport, 4000);
      loadSupportList();
    } catch (error) { showToast(error.message); }
  }
  const msgHTML = (m) => m.kind === "system" ? `<div class="cm-system"><span>${escapeHTML(m.body)}</span></div>` : `<div class="cm-row ${m.mine ? "is-mine" : "is-theirs"}" data-message-id="${m.id}"><div class="cm-bubble${m.flagged ? " is-flagged" : ""}">${m.deleted ? '<p class="cm-text cm-deleted">🚫 deleted by the sender</p>' : m.kind === "image" && /^https:/.test(m.file_url) ? `<img class="cm-image" src="${escapeHTML(m.file_url)}" alt="Picture">${m.body ? `<p class="cm-text">${escapeHTML(m.body)}</p>` : ""}` : `<p class="cm-text">${escapeHTML(m.body)}</p>`}<span class="cm-meta">${escapeHTML(when(m.created_at))}</span></div></div>`;
  async function pollSupport() {
    if (activePage !== "admin" || A.tab !== "support" || !A.openId) { clearInterval(A.poll); return; }
    try {
      const d = await api(`/api/admin/support/conversations/${A.openId}?after=${A.lastId}`);
      if (d.messages.length) { const t = $("ac-thread"); t.insertAdjacentHTML("beforeend", d.messages.map(msgHTML).join("")); A.lastId = d.messages[d.messages.length - 1].id; t.scrollTop = t.scrollHeight; }
      loadSupportList();
    } catch (_) { /* ignore */ }
  }

  /* ---------- reports ---------- */
  async function reportsView() {
    const body = $("ac-body");
    try {
      const { reports } = await api("/api/admin/chat/reports?status=open");
      const pill = $("ac-report-pill"); if (pill) { pill.textContent = reports.length; pill.hidden = !reports.length; }
      body.innerHTML = reports.length ? reports.map((r) => `<article class="dispute-card ac-report"><div><strong>${escapeHTML(REASONS[r.reason] || r.reason)}</strong> · @${escapeHTML(r.reported.username || "?")} <span class="muted">reported by @${escapeHTML(r.reporter.username)} · ${escapeHTML(when(r.created_at))}</span></div>${r.snippet ? `<blockquote>${escapeHTML(r.snippet)}</blockquote>` : ""}${r.details ? `<p class="muted">${escapeHTML(r.details)}</p>` : ""}<p class="muted">${r.reports_against} report(s) against this person in 30 days</p><button type="button" class="outline-button" data-ac-report="${r.id}">Review the chat</button></article>`).join("") : '<p class="muted ac-pad">No open reports.</p>';
    } catch (error) { body.innerHTML = `<p class="muted ac-pad">${escapeHTML(error.message)}</p>`; }
  }
  async function openReport(id) {
    try {
      const d = await api(`/api/admin/chat/reports/${id}`);
      openUiSheet(`Report #${id}`, REASONS[d.report.reason] || d.report.reason, `
        <section class="sheet-card"><h3>The people</h3><p><b>Reported:</b> ${d.reported ? `${escapeHTML(d.reported.name)} (@${escapeHTML(d.reported.username)}, ${escapeHTML(d.reported.role)}) · ${escapeHTML(d.reported.email)}` : "—"}</p><p><b>Reporter:</b> ${escapeHTML(d.reporter.name)} (@${escapeHTML(d.reporter.username)})</p>${d.report.details ? `<p>“${escapeHTML(d.report.details)}”</p>` : ""}<p class="muted">Reading this chat has been recorded in the audit log.</p></section>
        <section class="sheet-card"><h3>The chat around the report</h3><div class="ac-thread">${d.messages.map((m) => `<div class="cm-row ${m.mine ? "is-mine" : "is-theirs"}${m.highlight ? " cm-flash" : ""}"><div class="cm-bubble${m.highlight ? " is-flagged" : ""}"><b class="cm-staff">@${escapeHTML(m.sender)}</b>${m.deleted ? `<p class="cm-text cm-deleted">deleted: ${escapeHTML(m.deleted_text || "")}</p>` : `<p class="cm-text">${escapeHTML(m.body || (m.kind === "image" ? "📷 picture" : m.kind))}</p>`}<span class="cm-meta">${escapeHTML(when(m.created_at))}</span></div></div>`).join("")}</div></section>
        <section class="sheet-card"><h3>Decide</h3><label class="cm-field"><span>Note (shown to the person for a warning or pause)</span></label><input id="ac-note" class="cm-caption" maxlength="300" placeholder="e.g. Please keep payments inside the app."><label class="cm-field"><span>Pause for (days)</span><input id="ac-days" class="cm-caption" type="number" min="1" max="365" value="7" style="width:90px"></label>
          <div class="ac-reply-actions"><button type="button" class="outline-button" data-ac-resolve="dismiss" data-id="${id}">Dismiss</button><button type="button" class="outline-button" data-ac-resolve="warn" data-id="${id}">Warn</button>${d.report.message_id ? `<button type="button" class="outline-button" data-ac-resolve="delete_message" data-id="${id}">Delete message + warn</button>` : ""}<button type="button" class="primary-button is-danger" data-ac-resolve="restrict" data-id="${id}">Pause chat</button></div></section>`);
    } catch (error) { showToast(error.message); }
  }

  /* ---------- flagged, audit, analytics ---------- */
  async function flaggedView() {
    const body = $("ac-body");
    try { const { messages } = await api("/api/admin/chat/flagged"); body.innerHTML = messages.length ? messages.map((m) => `<article class="dispute-card"><div><b>@${escapeHTML(m.sender.username)}</b> <span class="muted">score ${m.score} · ${escapeHTML(when(m.created_at))}</span></div><blockquote>${escapeHTML(m.body)}</blockquote><button type="button" class="outline-button is-danger-outline" data-ac-delete="${m.id}">Delete message</button></article>`).join("") : '<p class="muted ac-pad">Nothing flagged. The spam filter holds back the obvious cases and flags the doubtful ones here.</p>'; }
    catch (error) { body.innerHTML = `<p class="muted ac-pad">${escapeHTML(error.message)}</p>`; }
  }
  async function auditView(action = "") {
    const body = $("ac-body");
    try {
      const { entries } = await api("/api/admin/chat/audit?limit=150" + (action ? "&action=" + encodeURIComponent(action) : ""));
      body.innerHTML = `<div class="ac-filters"><input id="ac-audit-filter" class="cm-caption" value="${escapeHTML(action)}" placeholder="Filter by action, e.g. user_blocked"><button type="button" class="outline-button" data-ac-audit>Filter</button></div><div class="ac-table-wrap"><table class="ac-table"><thead><tr><th>When</th><th>Who</th><th>Action</th><th>About</th><th>Details</th></tr></thead><tbody>${entries.map((e) => `<tr><td>${escapeHTML(when(e.created_at))}</td><td>${escapeHTML(e.actor)} <small>${escapeHTML(e.actor_role)}</small></td><td><code>${escapeHTML(e.action)}</code></td><td>${e.target ? "@" + escapeHTML(e.target) : ""}${e.conversation_id ? ` · chat ${e.conversation_id}` : ""}</td><td><small>${escapeHTML(JSON.stringify(e.detail || {}))}</small></td></tr>`).join("")}</tbody></table></div>`;
    } catch (error) { body.innerHTML = `<p class="muted ac-pad">${escapeHTML(error.message)}</p>`; }
  }
  async function analyticsView(days = 30) {
    const body = $("ac-body");
    try {
      const d = await api("/api/admin/chat/analytics?days=" + days), peak = Math.max(1, ...d.messages.per_day.map((x) => x.count));
      const stat = (label, value, hint = "") => `<div class="ac-stat"><strong>${value}</strong><span>${label}</span>${hint ? `<small>${hint}</small>` : ""}</div>`;
      body.innerHTML = `<div class="ac-filters"><select id="ac-days-select" class="cm-select" aria-label="Period">${[7, 30, 90].map((n) => `<option value="${n}" ${n === days ? "selected" : ""}>Last ${n} days</option>`).join("")}</select></div>
        <div class="ac-stats">${stat("Conversations (new)", d.conversations.new, `${d.conversations.total} in total`)}${stat("Messages", d.messages.total, `${d.messages.images} pictures · ${d.messages.voice} voice`)}${stat("Active people", d.active_users)}${stat("Avg first reply", d.avg_first_reply_minutes == null ? "—" : d.avg_first_reply_minutes + " min")}${stat("Unanswered 24h+", d.conversations.unanswered_24h)}${stat("Offers made", d.offers.made, `${d.offers.accepted} accepted (${d.offers.accept_rate}%) · ${d.offers.bought} bought`)}${stat("Calls", d.calls)}${stat("Support open", d.support.open, `${d.support.new} new`)}${stat("Spam blocked", d.safety.spam_blocked, `${d.safety.flagged_open} flagged`)}${stat("Reports", d.safety.reports_new, `${d.safety.reports_open} open`)}${stat("Blocks", d.safety.blocks)}${stat("Chat paused now", d.safety.restricted_now)}</div>
        <h3 class="ac-h">Messages per day</h3><div class="ac-bars" role="img" aria-label="Messages per day">${d.messages.per_day.map((x) => `<span title="${escapeHTML(x.date)}: ${x.count}"><i style="height:${Math.max(3, Math.round(100 * x.count / peak))}%"></i></span>`).join("")}</div>
        <h3 class="ac-h">Products people ask about most</h3>${d.top_products.length ? `<ol>${d.top_products.map((p) => `<li>${escapeHTML(p.name)} · ${p.chats} chat${p.chats === 1 ? "" : "s"}</li>`).join("")}</ol>` : '<p class="muted">No product chats yet.</p>'}`;
    } catch (error) { body.innerHTML = `<p class="muted ac-pad">${escapeHTML(error.message)}</p>`; }
  }

  /* ---------- events ---------- */
  document.addEventListener("click", async (event) => {
    const t = event.target; if (!t.closest) return; let el;
    if ((el = t.closest("[data-ac-tab]"))) { A.tab = el.dataset.acTab; show(); return; }
    if ((el = t.closest("[data-ac-open]"))) { openSupport(Number(el.dataset.acOpen)); return; }
    if ((el = t.closest("[data-ac-status]"))) { try { await post(`/api/admin/support/conversations/${A.openId}/status`, { status: el.dataset.acStatus }); showToast("Done."); await loadSupportList(); openSupport(A.openId); } catch (e) { showToast(e.message); } return; }
    if ((el = t.closest("[data-ac-pause]"))) { const days = await uiDialog(`<h2 id="ui-modal-title">Pause this person's chat?</h2><p class="ui-message">They won't be able to send messages or start chats for the number of days you choose.</p><input id="ac-pd" class="cm-caption" type="number" min="1" max="365" value="7" aria-label="Days" data-autofocus><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button is-danger" data-ui-ok>Pause</button></div>`, () => Number($("ac-pd").value) || 7); if (days) { try { const r = await post(`/api/admin/chat/users/${el.dataset.acPause}/restrict`, { days, reason: "Paused by the team" }); showToast(r.message); } catch (e) { showToast(e.message); } } return; }
    if ((el = t.closest("[data-ac-report]"))) { openReport(Number(el.dataset.acReport)); return; }
    if ((el = t.closest("[data-ac-resolve]"))) {
      try { const r = await post(`/api/admin/chat/reports/${el.dataset.id}/resolve`, { action: el.dataset.acResolve, note: $("ac-note").value.trim(), days: Number($("ac-days").value) || 7 }); showToast(r.message); closeUiSheet(); reportsView(); } catch (e) { showToast(e.message); } return; }
    if ((el = t.closest("[data-ac-delete]"))) { if (await confirmDanger({ title: "Delete this message?", message: "It disappears for everyone in the chat." })) { try { await api(`/api/admin/chat/messages/${el.dataset.acDelete}`, { method: "DELETE" }); flaggedView(); } catch (e) { showToast(e.message); } } return; }
    if (t.closest("[data-ac-audit]")) { auditView($("ac-audit-filter").value.trim()); return; }
  });
  document.addEventListener("submit", async (event) => {
    if (event.target.id !== "ac-reply") return; event.preventDefault();
    const box = $("ac-reply-text"), text = box.value.trim(); if (!text) return;
    try { await post(`/api/admin/support/conversations/${A.openId}/reply`, { body: text }); box.value = ""; pollSupport(); } catch (e) { showToast(e.message); }
  });
  document.addEventListener("change", (event) => {
    if (event.target.id === "ac-status") { A.status = event.target.value; loadSupportList(); }
    if (event.target.id === "ac-days-select") analyticsView(Number(event.target.value));
  });
  let qTimer = 0; document.addEventListener("input", (event) => { if (event.target.id === "ac-q") { A.q = event.target.value; clearTimeout(qTimer); qTimer = setTimeout(loadSupportList, 300); } });

  const original = window.renderAdmin;
  if (typeof original === "function") window.renderAdmin = async function () { const result = await original.apply(this, arguments); if (currentUser && currentUser.is_admin && $("admin-pane-chat")) shell(); return result; };
})();
