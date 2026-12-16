"use strict";
/* ============================================================================
   staff-tabs.js — the admin staff system, part 2: Reports & cases, Appeals, Traders,
   Notices, Staff (invites, roles, extra permissions), Countries, My security.
   ============================================================================ */
(function () {
  const S = window.Staff, esc = S.esc, tag = S.tag;
  const has = p => !!(S.me && S.me.perms.includes(p));
  const money = n => "₦" + Number(n || 0).toLocaleString();
  const post = (url, body, method = "POST") => apiRequest(url, { method, body: JSON.stringify(body || {}) });
  const fail = e => showToast(e.message);
  const img = u => /^https:\/\//.test(u) ? `<img src="${esc(u)}" alt="" loading="lazy" data-hide-broken>` : "";
  const back = (what, attr) => `<button type="button" class="st-back" ${attr}>‹ ${esc(what)}</button>`;

  /* ================================================================ Reports and the case page */
  let repStatus = "open";
  S.register("reports", async pane => {
    pane.dataset.ready = "1";
    pane.innerHTML = `<section class="panel-list"><h2>Reported products</h2><div class="st-filters"><select id="st-rep-status"><option value="open">Needs a decision</option><option value="hidden">Hidden by admins</option><option value="all">All reported</option></select></div><div id="st-rep-list"><p class="muted">Loading…</p></div></section><div id="st-case"></div>`;
    const sel = pane.querySelector("#st-rep-status"); sel.value = repStatus; sel.onchange = () => { repStatus = sel.value; loadReports(); };
    loadReports();
  });
  async function loadReports() {
    const box = document.getElementById("st-rep-list"); if (!box) return;
    document.getElementById("st-case").innerHTML = ""; box.closest(".panel-list").hidden = false;
    try {
      const d = await apiRequest(`/api/staff/reports?status=${repStatus}`);
      box.innerHTML = d.products.length ? `<div class="st-table">${d.products.map(p => `<button type="button" class="st-trow" data-st-case="${p.product_id}">
          <span class="st-thumb">${img(p.image)}</span><span><b>${esc(p.product)}</b><small>${esc(p.trader)} · ${esc(p.country)}</small></span><span>${esc(p.reason)}</span><span>${p.reports} report${p.reports === 1 ? "" : "s"}</span>
          <span>${tag(p.state === "open" ? "Open" : p.state === "hidden" ? "Hidden" : p.state === "removed" ? "Removed" : "Closed", p.state === "open" ? "bad" : p.state === "closed" ? "" : "warn")}</span></button>`).join("")}</div>` : '<p class="muted">Nothing here. 🎉</p>';
    } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  }
  async function openCase(productId) {
    const pane = document.getElementById("admin-pane-reports"); if (!pane) return;
    if (!document.getElementById("st-case")) { await S.refreshTab("reports"); }
    const host = document.getElementById("st-case"); host.innerHTML = '<p class="muted">Loading…</p>'; pane.querySelector(".panel-list").hidden = true;
    try {
      const d = await apiRequest(`/api/staff/cases/product/${productId}`), p = d.product, t = d.trader;
      const actions = [["warn", "Warn the trader"], ["hide", "Hide the product (can be unhidden)"], ["require_edits", "Hide until the trader edits it"], ...(has("product.remove") ? [["remove", "Remove permanently"]] : []),
        ...(p.admin_hidden ? [["unhide", p.removed ? "Restore the product" : "Unhide the product"]] : []), ["dismiss", "Dismiss the reports"]];
      host.innerHTML = `${back("All reports", "data-st-case-back")}<section class="panel-list"><h2>${esc(p.name)} ${p.removed ? tag("Removed", "bad") : p.admin_hidden ? tag("Hidden", "warn") : p.visible ? tag("Visible", "ok") : tag("Not visible")}</h2>
        <p class="muted">${d.reports.length} report${d.reports.length === 1 ? "" : "s"} · Trader: <a href="#" data-st-open-target="trader:${t.id}"><b>${esc(t.name)}</b></a> (${esc(t.country)}) · ${t.strikes} strike${t.strikes === 1 ? "" : "s"}${t.suspended ? " · " + "suspended" : ""}</p>
        <div class="st-imgs">${p.images.map(img).join("") || '<span class="muted">No pictures</span>'}</div>
        <p>${money(p.price)} · stock ${p.stock} · ${esc(p.category)} · listed ${esc(S.when(p.created_at))}</p><p class="st-desc">${esc(p.description) || '<span class="muted">No description</span>'}</p>
        <div class="st-row"><a class="outline-button" target="_blank" rel="noopener" href="${location.pathname}?product=${p.id}">Open as a buyer sees it</a></div></section>
        <section class="panel-list"><h3>Reports</h3>${d.reports.map(r => `<button type="button" class="st-trow st-report" data-st-report="${r.id}"><span>${tag(r.label, r.status === "open" ? "bad" : "")}</span><span class="st-grow">“${esc(r.details || "(no details)")}”</span><span class="muted">${esc(r.reporter)} · ${esc(S.ago(r.created_at))}</span></button>`).join("")}</section>
        <section class="panel-list"><h3>Take action</h3>
          <label class="payout-label" for="st-act">Action</label><select id="st-act">${actions.map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join("")}</select>
          <label class="payout-label" for="st-act-reason">Reason shown to the trader (20+ characters)</label><textarea id="st-act-reason" rows="3" maxlength="600" placeholder="e.g. The listing claims an original brand but the photos show counterfeit markings."></textarea>
          <label class="st-check"><input type="checkbox" id="st-act-strike"> Count as a strike against the trader</label>
          <p class="muted">The trader gets a notice with a case number and can appeal within 7 days. It takes effect immediately and appears in the Activity feed.</p>
          <button type="button" class="primary-button" id="st-act-go">Apply action</button></section>
        <section class="panel-list"><h3>Trader history</h3>${historyHTML(d.history)}</section>`;
      host.dataset.product = productId;
      document.getElementById("st-act-go").onclick = async () => {
        const body = { action: document.getElementById("st-act").value, reason: document.getElementById("st-act-reason").value, strike: document.getElementById("st-act-strike").checked };
        if (body.action === "remove" && !(await confirmDanger({ title: "Remove this product permanently?", message: "The trader is told, and it counts as a case they can appeal.", confirmLabel: "Continue" }))) return;
        try { showToast((await post(`/api/staff/cases/product/${productId}/action`, body)).message); openCase(productId); } catch (e) { fail(e); }
      };
    } catch (e) { host.innerHTML = `${back("All reports", "data-st-case-back")}<p class="muted">${esc(e.message)}</p>`; }
  }
  const historyHTML = list => list.length ? `<div class="st-table">${list.map(h => `<div class="st-trow"><span>${tag(h.label, h.status === "reversed" ? "" : h.kind === "suspension" ? "bad" : "warn")}</span><span class="st-grow">${esc(h.product_name ? h.product_name + " — " : "")}${esc(h.reason)}</span><span class="muted">${esc(S.when(h.created_at))}${h.strike ? " · strike" : ""}${h.status === "reversed" ? " · reversed" : ""}</span></div>`).join("")}</div>` : '<p class="muted">No earlier actions.</p>';
  S.openCase = openCase;
  S.refreshTab = async key => { const pane = document.getElementById(`admin-pane-${key}`); if (pane) { pane.dataset.ready = ""; await showAdminTab(key); } };
  document.addEventListener("click", async e => {
    const c = e.target.closest?.("[data-st-case]"); if (c) { openCase(c.dataset.stCase); return; }
    if (e.target.closest?.("[data-st-case-back]")) { loadReports(); return; }
    const r = e.target.closest?.("[data-st-report]");
    if (r) {
      try {
        const d = (await apiRequest(`/api/staff/reports/${r.dataset.stReport}`)).report;
        S.openDrawer(`<h2>Report on ${esc(d.product)}</h2>${S.kv([["Reason", tag(d.label, "bad")], ["Reporter", esc(d.reporter)], ["Member since", esc(S.when(d.reporter_since))], ["Filed", esc(S.when(d.created_at))], ["Status", esc(d.status)],
          ["Their record", `${d.reporter_total} report${d.reporter_total === 1 ? "" : "s"} · ${d.reporter_upheld} acted on · ${d.reporter_dismissed} dismissed`]])}
          <p class="st-quote">“${esc(d.details || "(no details written)")}”</p><div class="st-row"><button type="button" class="primary-button" data-st-close>Back to the case</button></div>`);
      } catch (err) { fail(err); }
    }
  });

  function historyBlock(h) { return historyHTML(h); }

  /* ================================================================ Appeals */
  let apStatus = "open";
  S.register("appeals", async pane => {
    pane.dataset.ready = "1";
    pane.innerHTML = `<section class="panel-list"><h2>Appeals</h2><p class="muted">Traders asking for a decision to be reviewed. You cannot decide an action you took yourself. Target reply: 72 hours.</p>
      <div class="st-filters"><select id="st-ap-status"><option value="open">Waiting</option><option value="decided">Decided</option><option value="all">All</option></select></div><div id="st-ap-list"><p class="muted">Loading…</p></div></section><div id="st-ap-detail"></div>`;
    const sel = pane.querySelector("#st-ap-status"); sel.value = apStatus; sel.onchange = () => { apStatus = sel.value; loadAppeals(); };
    loadAppeals();
  });
  async function loadAppeals() {
    const box = document.getElementById("st-ap-list"); if (!box) return;
    document.getElementById("st-ap-detail").innerHTML = ""; box.closest(".panel-list").hidden = false;
    try {
      const d = await apiRequest(`/api/staff/appeals?status=${apStatus}`);
      box.innerHTML = d.appeals.length ? `<div class="st-table">${d.appeals.map(a => `<button type="button" class="st-trow" data-st-appeal="${a.id}"><span><b>#${a.id}</b></span><span class="st-grow"><b>${esc(a.trader)}</b><small>${esc(a.kind)}${a.level === 2 ? " · final review" : ""} · ${esc(a.country)}</small></span>
        <span class="muted">${esc(S.ago(a.created_at))}</span><span>${a.status === "decided" ? tag(a.outcome === "upheld" ? "Upheld" : a.outcome === "reversed" ? "Reversed" : "Partly reversed", a.outcome === "upheld" ? "" : "ok") : a.overdue ? tag("Overdue", "bad") : tag(a.status === "submitted" ? "New" : "In review", "warn")}</span></button>`).join("")}</div>` : '<p class="muted">No appeals here.</p>';
    } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  }
  async function openAppeal(id) {
    const pane = document.getElementById("admin-pane-appeals"); if (!pane) return;
    if (!document.getElementById("st-ap-detail")) await S.refreshTab("appeals");
    const host = document.getElementById("st-ap-detail"); pane.querySelector(".panel-list").hidden = true;
    try {
      const d = await apiRequest(`/api/staff/appeals/${id}`), a = d.appeal, act = d.action;
      host.innerHTML = `${back("All appeals", "data-st-ap-back")}<section class="panel-list"><h2>Appeal #${a.id} ${a.level === 2 ? tag("Final review", "warn") : ""}</h2>
        <p class="muted">${esc(a.trader)} · filed ${esc(S.when(a.created_at))} · reply by ${esc(S.when(a.due_at))}${a.overdue ? " " + tag("Overdue", "bad") : ""}</p>
        <h3>The decision being appealed</h3>${S.kv([["Case", "#" + act.id], ["What", esc(act.label)], ["Taken by", esc(act.by || "")], ["Reason given", esc(act.reason)], ["When", esc(S.when(act.created_at))], ["Product", esc(act.product_name || "—")]])}
        <h3>The trader's statement</h3><p class="st-quote">${esc(a.statement)}</p>
        ${a.evidence.length ? `<h3>Evidence</h3><div class="st-imgs">${a.evidence.map(u => `<a href="${esc(u)}" target="_blank" rel="noopener">${img(u) || esc(u)}</a>`).join("")}</div>` : ""}
        <p class="muted">Preferred contact: ${a.contact_pref === "email" ? "email" : "in-app notice"}</p></section>
        ${a.status === "decided" ? `<section class="panel-list"><h3>Decision: ${esc(a.outcome.replace("_", " "))}</h3><p>${esc(a.decision_reason)}</p></section>` : d.can_decide ? `<section class="panel-list"><h3>Your decision</h3>
          <label class="payout-label" for="st-ap-outcome">Outcome</label><select id="st-ap-outcome"><option value="upheld">Uphold — the decision stands</option><option value="reversed">Reverse — undo it and remove the strike</option><option value="partly_reversed">Partly reverse — restore the product or shop, keep the record</option></select>
          <label class="payout-label" for="st-ap-reason">Written decision for the trader (20+ characters)</label><textarea id="st-ap-reason" rows="4" maxlength="600"></textarea>
          <button type="button" class="primary-button" id="st-ap-go">Send decision</button></section>` : `<p class="muted">${esc(d.note || "You cannot decide this appeal.")}</p>`}`;
      const go = document.getElementById("st-ap-go");
      if (go) go.onclick = async () => { try { showToast((await post(`/api/staff/appeals/${id}/decide`, { outcome: document.getElementById("st-ap-outcome").value, reason: document.getElementById("st-ap-reason").value })).message); openAppeal(id); } catch (e) { fail(e); } };
    } catch (e) { host.innerHTML = `${back("All appeals", "data-st-ap-back")}<p class="muted">${esc(e.message)}</p>`; }
  }
  S.openAppeal = openAppeal;
  document.addEventListener("click", e => { const a = e.target.closest?.("[data-st-appeal]"); if (a) openAppeal(a.dataset.stAppeal); if (e.target.closest?.("[data-st-ap-back]")) loadAppeals(); });

  /* ================================================================ Traders */
  const T = { q: "", status: "" };
  S.register("traders", async pane => {
    pane.dataset.ready = "1";
    pane.innerHTML = `<section class="panel-list"><h2>Traders</h2><div class="st-filters"><input type="search" id="st-tr-q" value="${esc(T.q)}" placeholder="Search shop, username or email" maxlength="80"><select id="st-tr-status"><option value="">All</option><option value="active">Active</option><option value="suspended">Suspended</option></select></div><div id="st-tr-list"><p class="muted">Loading…</p></div></section><div id="st-tr-detail"></div>`;
    pane.querySelector("#st-tr-status").value = T.status;
    let timer = 0;
    pane.querySelector("#st-tr-q").addEventListener("input", ev => { clearTimeout(timer); timer = setTimeout(() => { T.q = ev.target.value.trim(); loadTraders(); }, 300); });
    pane.querySelector("#st-tr-status").onchange = ev => { T.status = ev.target.value; loadTraders(); };
    loadTraders();
  });
  async function loadTraders() {
    const box = document.getElementById("st-tr-list"); if (!box) return;
    document.getElementById("st-tr-detail").innerHTML = ""; box.closest(".panel-list").hidden = false;
    try {
      const d = await apiRequest(`/api/staff/traders?q=${encodeURIComponent(T.q)}&status=${T.status}`);
      box.innerHTML = d.traders.length ? `<div class="st-table">${d.traders.map(t => `<button type="button" class="st-trow" data-st-trader="${t.id}"><span class="st-grow"><b>${esc(t.name)}</b>${t.verified ? " ✔" : ""}<small>${esc(t.country)} · ${t.products} products</small></span>
        <span>${t.strikes ? tag(t.strikes + " strike" + (t.strikes === 1 ? "" : "s"), "warn") : ""}</span><span>${t.suspended ? tag("Suspended", "bad") : tag("Active", "ok")}</span></button>`).join("")}</div>` : '<p class="muted">No traders match.</p>';
    } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  }
  async function openTrader(id) {
    const pane = document.getElementById("admin-pane-traders"); if (!pane) return;
    if (!document.getElementById("st-tr-detail")) await S.refreshTab("traders");
    const host = document.getElementById("st-tr-detail"); pane.querySelector(".panel-list").hidden = true;
    try {
      const d = await apiRequest(`/api/staff/traders/${id}`), t = d.trader;
      host.innerHTML = `${back("All traders", "data-st-tr-back")}<section class="panel-list"><h2>${esc(t.name)} ${t.suspended ? tag("Suspended", "bad") : tag("Active", "ok")} ${t.verified ? tag("Verified", "ok") : ""}</h2>
        <p class="muted">@${esc(t.username)} · ${esc(t.email)} · ${esc(t.country)} · joined ${esc(S.when(t.joined))}</p>
        <div class="st-kpis"><div class="st-kpi"><b>${t.products}</b><span>Products${t.products_hidden ? " · " + t.products_hidden + " hidden" : ""}</span></div><div class="st-kpi"><b>${t.orders}</b><span>Order lines</span></div><div class="st-kpi"><b>${t.open_disputes}</b><span>Open disputes</span></div><div class="st-kpi"><b>${t.strikes}</b><span>Active strikes</span></div></div>
        ${t.suspended ? `<p class="st-note">Suspended${t.suspended_until ? " until " + esc(S.when(t.suspended_until)) : ""}: ${esc(t.suspend_reason)}</p>` : ""}</section>
        ${has("trader.suspend") ? `<section class="panel-list"><h3>Account controls</h3>
          <label class="payout-label" for="st-tr-reason">Reason (the trader sees it)</label><textarea id="st-tr-reason" rows="2" maxlength="600"></textarea>
          ${t.suspended ? "" : '<label class="payout-label" for="st-tr-until">Suspend until (optional)</label><input id="st-tr-until" type="date">'}
          <div class="st-row">${t.suspended ? '<button type="button" class="primary-button" data-st-tr-act="reactivate">Reactivate</button>' : '<button type="button" class="primary-button is-danger" data-st-tr-act="suspend">Suspend account</button>'}
          <button type="button" class="outline-button" data-st-tr-act="force-logout">Force sign-out</button>${has("trader.verify") ? `<button type="button" class="outline-button" data-st-tr-act="verify">${t.verified ? "Remove Verified badge" : "Give Verified badge"}</button>` : ""}</div>
          <p class="muted">Suspending hides the shop and pauses new products and payouts. The trader can still sign in to read the reason and appeal.</p></section>` : ""}
        ${has("notice.send") ? `<section class="panel-list"><h3>Send a notice to this trader</h3><label class="payout-label" for="st-tr-ntitle">Title</label><input id="st-tr-ntitle" maxlength="160">
          <label class="payout-label" for="st-tr-nmsg">Message</label><textarea id="st-tr-nmsg" rows="3" maxlength="2000"></textarea><label class="st-check"><input type="checkbox" id="st-tr-nack"> They must acknowledge it</label>
          <button type="button" class="primary-button" data-st-tr-act="notice">Send notice</button></section>` : ""}
        <section class="panel-list"><h3>History</h3>${historyBlock(d.history)}${d.notices.length ? `<h3>Notices sent</h3>${d.notices.map(n => `<p><button type="button" class="st-link" data-st-notice="${n.id}">${esc(n.title)}</button> <span class="muted">${esc(S.when(n.created_at))}</span> ${n.require_ack ? (n.acked ? tag("Acknowledged", "ok") : tag("Not acknowledged yet", "warn")) : ""}</p>`).join("")}` : ""}</section>`;
      host.dataset.trader = id; host.dataset.verified = t.verified ? "1" : "";
    } catch (e) { host.innerHTML = `${back("All traders", "data-st-tr-back")}<p class="muted">${esc(e.message)}</p>`; }
  }
  S.openTrader = openTrader;
  document.addEventListener("click", async e => {
    const row = e.target.closest?.("[data-st-trader]"); if (row) { openTrader(row.dataset.stTrader); return; }
    if (e.target.closest?.("[data-st-tr-back]")) { loadTraders(); return; }
    const b = e.target.closest?.("[data-st-tr-act]"); if (!b) return;
    const host = document.getElementById("st-tr-detail"), id = host.dataset.trader, val = i => document.getElementById(i)?.value || "";
    try {
      let res;
      if (b.dataset.stTrAct === "suspend") res = await post(`/api/staff/traders/${id}/suspend`, { reason: val("st-tr-reason"), until: val("st-tr-until") || null });
      else if (b.dataset.stTrAct === "reactivate") res = await post(`/api/staff/traders/${id}/reactivate`, { reason: val("st-tr-reason") });
      else if (b.dataset.stTrAct === "force-logout") res = await post(`/api/staff/traders/${id}/force-logout`, {});
      else if (b.dataset.stTrAct === "verify") res = await post(`/api/admin/traders/${id}/verify`, { verified: !host.dataset.verified });
      else if (b.dataset.stTrAct === "notice") res = await post("/api/staff/notices", { audience: "user", user_id: Number(id), title: val("st-tr-ntitle"), message: val("st-tr-nmsg"), require_ack: document.getElementById("st-tr-nack").checked });
      showToast(res.message); openTrader(id);
    } catch (err) { fail(err); }
  });

  /* ================================================================ Notices */
  S.register("notices", async pane => {
    pane.dataset.ready = "1";
    const global = has("notice.global"), mine = S.me && S.me.country;
    pane.innerHTML = `<section class="panel-list"><h2>Send a notice</h2><p class="muted">Appears in members' notifications. ${mine ? "You can write to members of " + esc(mine.toUpperCase()) + "." : ""}</p>
      <label class="payout-label" for="st-n-aud">Who receives it</label><select id="st-n-aud"><option value="traders">All traders</option><option value="buyers">All buyers</option><option value="everyone">Everyone</option></select>
      ${global || !mine ? '<label class="payout-label" for="st-n-country">Country (leave empty for every country)</label><input id="st-n-country" maxlength="2" placeholder="e.g. ng">' : ""}
      <label class="payout-label" for="st-n-title">Title</label><input id="st-n-title" maxlength="160"><label class="payout-label" for="st-n-msg">Message</label><textarea id="st-n-msg" rows="4" maxlength="2000"></textarea>
      <label class="st-check"><input type="checkbox" id="st-n-ack"> Require acknowledgement</label><button type="button" class="primary-button" id="st-n-go">Send</button></section>
      <section class="panel-list"><h2>Recent notices</h2><div id="st-n-list"><p class="muted">Loading…</p></div></section>`;
    document.getElementById("st-n-go").onclick = async () => {
      try {
        const res = await post("/api/staff/notices", { audience: document.getElementById("st-n-aud").value, country: document.getElementById("st-n-country")?.value.trim().toLowerCase() || undefined,
          title: document.getElementById("st-n-title").value, message: document.getElementById("st-n-msg").value, require_ack: document.getElementById("st-n-ack").checked });
        showToast(res.message); S.refreshTab("notices");
      } catch (err) { fail(err); }
    };
    try {
      const d = await apiRequest("/api/staff/notices");
      document.getElementById("st-n-list").innerHTML = d.notices.length ? `<div class="st-table">${d.notices.map(n => `<button type="button" class="st-trow" data-st-notice="${n.id}"><span class="st-grow"><b>${esc(n.title)}</b><small>${esc(n.audience)}${n.country ? " · " + esc(n.country) : ""} · ${n.recipients} recipient${n.recipients === 1 ? "" : "s"}</small></span><span class="muted">${esc(S.when(n.created_at))}</span><span>${n.require_ack ? tag(n.acks + " acknowledged") : ""}</span></button>`).join("")}</div>` : '<p class="muted">None yet.</p>';
    } catch (err) { document.getElementById("st-n-list").innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
  });

  async function openNotice(id) {
    try {
      const n = (await apiRequest(`/api/staff/notices/${id}`)).notice;
      const who = n.audience === "user" ? `One member: ${esc(n.target || "")}` : ({ traders: "All traders", buyers: "All buyers", everyone: "Everyone" }[n.audience] + (n.country ? " in " + esc(n.country) : " in every country"));
      S.openDrawer(`<h2>${esc(n.title)}</h2>${S.kv([["To", who], ["Recipients", String(n.recipients)], ["Sent by", esc(n.sender || "")], ["Sent", esc(S.when(n.created_at))], ["Acknowledgement", n.require_ack ? `Required · ${n.acks.length} so far` : "Not required"]])}
        <h3>What members read</h3><p class="st-quote">${esc(n.message)}</p>
        ${n.require_ack ? `<h3>Acknowledged by</h3>${n.acks.length ? n.acks.map(a => `<p>${esc(a.name)} <span class="muted">${esc(S.when(a.at))}</span></p>`).join("") : '<p class="muted">Nobody yet.</p>'}` : ""}
        <div class="st-row"><button type="button" class="primary-button" data-st-close>Close</button></div>`);
    } catch (err) { fail(err); }
  }
  S.openNotice = openNotice;
  document.addEventListener("click", e => { const b = e.target.closest?.("[data-st-notice]"); if (b) openNotice(b.dataset.stNotice); });

  /* ================================================================ Staff (super admin) */
  S.register("staff", async pane => {
    pane.dataset.ready = "1";
    pane.innerHTML = '<p class="muted">Loading…</p>';
    try {
      const [m, c, inv] = await Promise.all([apiRequest("/api/staff/members"), apiRequest("/api/staff/countries"), apiRequest("/api/staff/invites")]);
      const roleOpt = m.roles.map(r => `<option value="${r.id}">${esc(r.label)}</option>`).join("");
      const pending = inv.invites.filter(i => i.status === "pending");
      pane.innerHTML = `<section class="panel-list"><h2>Invite an admin</h2><p class="muted">The person gets a one-time link tied to their email. They set a password, then must set up their authenticator and PIN before anything opens. Staff use a dedicated email, never a shopping account.</p>
        <div class="st-grid"><div><label class="payout-label" for="st-i-email">Email</label><input id="st-i-email" type="email" maxlength="160"></div>
        <div><label class="payout-label" for="st-i-country">Country</label><select id="st-i-country">${c.countries.map(x => `<option value="${x.country}">${esc(x.name || x.country.toUpperCase())} (${x.seats_used} of ${x.admin_limit} seats used)</option>`).join("")}</select></div>
        <div><label class="payout-label" for="st-i-role">Role</label><select id="st-i-role">${roleOpt}</select></div>
        <div><label class="payout-label" for="st-i-hours">Link expires after</label><select id="st-i-hours"><option value="1">1 hour</option><option value="24">24 hours</option><option value="48" selected>48 hours</option><option value="168">7 days</option></select></div></div>
        <p class="muted" id="st-i-roledesc"></p><button type="button" class="primary-button" id="st-i-go">Create one-time invite</button><div id="st-i-link"></div></section>
        <section class="panel-list"><h2>Pending invitations</h2>${pending.length ? `<div class="st-table">${pending.map(i => `<div class="st-trow"><span class="st-grow"><b>${esc(i.email)}</b><small>${esc(i.role)} · ${esc(i.country.toUpperCase())} · expires ${esc(S.when(i.expires_at))}</small></span>
          <button type="button" class="outline-button" data-st-inv="resend:${i.id}">Resend</button><button type="button" class="outline-button is-danger" data-st-inv="revoke:${i.id}">Cancel</button></div>`).join("")}</div>` : '<p class="muted">None.</p>'}</section>
        <section class="panel-list"><h2>Admins</h2><div class="st-table">${m.members.map(x => `<div class="st-trow st-member"><span class="st-grow"><b>${x.kind === "staff" ? `<a href="#" data-st-admin-log="${x.id}" data-name="${esc(x.name)}">${esc(x.name)}</a>` : esc(x.name)}</b><small>${esc(x.email)} · ${esc(x.role_label)}${x.country ? " · " + esc(x.country.toUpperCase()) : ""}${x.last_active ? " · active " + esc(S.ago(x.last_active)) : ""}${x.kind === "staff" && !x.pin_set ? " · PIN not set" : ""}</small></span>
          <span>${x.status === "suspended" ? tag("Suspended", "bad") : tag("Active", "ok")}${x.extras.length ? " " + tag("+" + x.extras.length + " extra", "warn") : ""}</span>
          <span class="st-row">${x.kind === "staff" ? `<button type="button" class="outline-button" data-st-mem="perms:${x.id}">Permissions</button><button type="button" class="outline-button" data-st-mem="role:${x.id}:${x.role}">Role</button><button type="button" class="outline-button ${x.status === "active" ? "is-danger" : ""}" data-st-mem="${x.status === "active" ? "suspend" : "restore"}:${x.id}">${x.status === "active" ? "Suspend" : "Restore"}</button>` : `<button type="button" class="outline-button" data-st-mem="convert:${x.id}">Make staff of a country</button>`}</span></div>`).join("") || '<p class="muted">No admins yet.</p>'}</div></section>
        <div id="st-perms"></div>`;
      S.members = m; S.countries = c.countries;
      if (S.pendingLink) { document.getElementById("st-i-link").innerHTML = `<p class="st-note">Invite link (shown once — copy it if the email does not arrive):<br><code>${esc(S.pendingLink)}</code></p>`; S.pendingLink = null; }
      const desc = () => { const r = m.roles.find(x => x.id === document.getElementById("st-i-role").value); document.getElementById("st-i-roledesc").textContent = r ? "Can: " + r.permissions.map(p => m.grantable.find(g => g.id === p)?.label || p).join("; ") + "." : ""; };
      document.getElementById("st-i-role").onchange = desc; desc();
      document.getElementById("st-i-go").onclick = async () => {
        try {
          const res = await post("/api/staff/invites", { email: document.getElementById("st-i-email").value, country: document.getElementById("st-i-country").value, role: document.getElementById("st-i-role").value, hours: Number(document.getElementById("st-i-hours").value) });
          showToast(res.message); S.pendingLink = res.link; await S.refreshTab("staff");
        } catch (err) { fail(err); }
      };
    } catch (err) { pane.innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
  });
  function showPerms(userId) {
    const x = S.members.members.find(m => m.id === userId), host = document.getElementById("st-perms");
    host.innerHTML = `<section class="panel-list"><h2>Extra permissions · ${esc(x.name)}</h2><p class="muted">Added on top of their role. Needs your password and PIN. Each one is logged, can expire by itself, and can be reversed at any time.</p>
      <div class="st-checks">${S.members.grantable.map(g => `<label class="st-check"><input type="checkbox" name="st-perm" value="${g.id}"> ${esc(g.label)}</label>`).join("")}</div>
      <label class="payout-label" for="st-p-exp">Expires</label><select id="st-p-exp"><option value="24">After 24 hours</option><option value="168">After 7 days</option><option value="720">After 30 days</option><option value="">Never (until I reverse it)</option></select>
      <label class="payout-label" for="st-p-reason">Why does this person need it?</label><input id="st-p-reason" maxlength="300">
      <div class="st-row"><button type="button" class="primary-button" id="st-p-go">Grant with password + PIN</button>${x.extras.length ? '<button type="button" class="outline-button is-danger" id="st-p-clear">Reverse all extras</button>' : ""}</div>
      ${x.extras.length ? `<h3>Active grants</h3><div class="st-table">${x.extras.map(g => `<div class="st-trow"><span class="st-grow">${esc(g.label)}<small>${g.expires_at ? "expires " + esc(S.when(g.expires_at)) : "until reversed"} · ${esc(g.reason)}</small></span><button type="button" class="outline-button is-danger" data-st-grant-revoke="${g.id}">Reverse</button></div>`).join("")}</div>` : ""}</section>`;
    host.scrollIntoView({ behavior: "smooth" });
    document.getElementById("st-p-go").onclick = async () => {
      const perms = [...host.querySelectorAll('input[name="st-perm"]:checked')].map(i => i.value), exp = document.getElementById("st-p-exp").value;
      try { showToast((await post(`/api/staff/members/${userId}/grants`, { permissions: perms, expires_hours: exp ? Number(exp) : null, reason: document.getElementById("st-p-reason").value })).message); await S.refreshTab("staff"); } catch (err) { fail(err); }
    };
    const clear = document.getElementById("st-p-clear");
    if (clear) clear.onclick = async () => { try { showToast((await post(`/api/staff/members/${userId}/grants/revoke-all`, {})).message); await S.refreshTab("staff"); } catch (err) { fail(err); } };
  }
  document.addEventListener("click", async e => {
    const inv = e.target.closest?.("[data-st-inv]");
    if (inv) { const [k, id] = inv.dataset.stInv.split(":"); try { const r = await post(`/api/staff/invites/${id}/${k}`, {}); showToast(r.message); S.pendingLink = r.link || null; await S.refreshTab("staff"); } catch (err) { fail(err); } return; }
    const gr = e.target.closest?.("[data-st-grant-revoke]");
    if (gr) { try { showToast((await post(`/api/staff/grants/${gr.dataset.stGrantRevoke}/revoke`, {})).message); await S.refreshTab("staff"); } catch (err) { fail(err); } return; }
    const m = e.target.closest?.("[data-st-mem]"); if (!m) return;
    const [k, id, extra] = m.dataset.stMem.split(":"), uid = Number(id);
    try {
      if (k === "perms") return showPerms(uid);
      if (k === "role") {
        const roles = S.members.roles;
        const pick = await uiDialog(`<h2 id="ui-modal-title">Change role</h2><label class="payout-label" for="st-role-pick">New role</label><select id="st-role-pick">${roles.map(r => `<option value="${r.id}" ${r.id === extra ? "selected" : ""}>${esc(r.label)}</option>`).join("")}</select><p class="ui-error" role="alert"></p><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Continue</button></div>`, () => document.getElementById("st-role-pick").value);
        if (!pick) return;
        const reason = await S.reasonDialog("Change role", "Write a short reason. It goes in the audit log."); if (!reason) return;
        showToast((await post(`/api/staff/members/${uid}`, { role: pick, reason }, "PATCH")).message);
      } else if (k === "suspend" || k === "restore") {
        const reason = await S.reasonDialog(k === "suspend" ? "Suspend this admin" : "Restore this admin", k === "suspend" ? "They are signed out immediately." : "They can sign in again."); if (!reason) return;
        showToast((await post(`/api/staff/members/${uid}`, { status: k === "suspend" ? "suspended" : "active", reason }, "PATCH")).message);
      } else if (k === "convert") {
        const c = S.countries, r = S.members.roles;
        const v = await uiDialog(`<h2 id="ui-modal-title">Make this older admin a staff member</h2><label class="payout-label" for="st-cv-c">Country</label><select id="st-cv-c">${c.map(x => `<option value="${x.country}">${esc(x.name || x.country.toUpperCase())} (${x.seats_used}/${x.admin_limit})</option>`).join("")}</select><label class="payout-label" for="st-cv-r">Role</label><select id="st-cv-r">${r.map(x => `<option value="${x.id}">${esc(x.label)}</option>`).join("")}</select><p class="ui-error" role="alert"></p><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Continue</button></div>`, () => ({ country: document.getElementById("st-cv-c").value, role: document.getElementById("st-cv-r").value }));
        if (!v) return;
        showToast((await post("/api/staff/members/convert", { user_id: uid, ...v })).message);
      }
      await S.refreshTab("staff");
    } catch (err) { fail(err); }
  });

  /* ================================================================ Countries (super admin) */
  S.register("countries", async pane => {
    pane.dataset.ready = "1";
    try {
      const d = await apiRequest("/api/staff/countries");
      pane.innerHTML = `<section class="panel-list"><h2>Countries &amp; admin limits</h2><p class="muted">How many admins each country may have (1 to 3). Pending invites count as seats.</p>
        <div class="st-table">${d.countries.map(c => `<div class="st-trow"><span class="st-grow"><b>${esc(c.name || c.country.toUpperCase())}</b><small>${esc(c.country.toUpperCase())} · ${c.seats_used} seat${c.seats_used === 1 ? "" : "s"} used</small></span>
          <select data-st-limit="${c.country}" aria-label="Admin limit">${[1, 2, 3].map(n => `<option ${n === c.admin_limit ? "selected" : ""}>${n}</option>`).join("")}</select></div>`).join("")}</div>
        <p class="muted">Changing a limit needs your password and PIN.</p></section>
        <section class="panel-list"><h3>Add a country</h3><div class="st-grid"><div><label class="payout-label" for="st-c-code">Two-letter code</label><input id="st-c-code" maxlength="2" placeholder="gh"></div><div><label class="payout-label" for="st-c-name">Name</label><input id="st-c-name" maxlength="80" placeholder="Ghana"></div></div>
        <button type="button" class="primary-button" id="st-c-add">Add country</button></section>`;
      pane.querySelectorAll("[data-st-limit]").forEach(sel => sel.onchange = async () => { try { showToast((await post(`/api/staff/countries/${sel.dataset.stLimit}`, { admin_limit: Number(sel.value) }, "PUT")).message); } catch (err) { fail(err); } S.refreshTab("countries"); });
      document.getElementById("st-c-add").onclick = async () => { const code = document.getElementById("st-c-code").value.trim().toLowerCase(); try { showToast((await post(`/api/staff/countries/${code}`, { name: document.getElementById("st-c-name").value, admin_limit: 1 }, "PUT")).message); S.refreshTab("countries"); } catch (err) { fail(err); } };
    } catch (err) { pane.innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
  });

  /* ================================================================ My security */
  S.register("mysec", async pane => {
    pane.dataset.ready = "1";
    const me = S.me || await apiRequest("/api/staff/me");
    pane.innerHTML = `<section class="panel-list"><h2>Action PIN</h2><p>Status: ${me.pin_set ? tag("Set", "ok") : tag("Not set yet", "bad")}</p>
      <p class="muted">Sensitive changes (suspending, hiding, notices, payouts, roles…) ask for this PIN every time. Avoid repeated or sequential digits. Five wrong tries lock it for 30 minutes and alert the super admin. Changing it signs out your other devices.</p>
      ${me.pin_set ? '<label class="payout-label" for="st-pin-cur">Current PIN</label><input id="st-pin-cur" type="password" inputmode="numeric" maxlength="6">' : '<label class="payout-label" for="st-pin-pw">Your account password</label><input id="st-pin-pw" type="password" maxlength="128" autocomplete="current-password">'}
      <label class="payout-label" for="st-pin-new">New 6-digit PIN</label><input id="st-pin-new" type="password" inputmode="numeric" maxlength="6" autocomplete="off">
      <label class="payout-label" for="st-pin-again">Repeat new PIN</label><input id="st-pin-again" type="password" inputmode="numeric" maxlength="6" autocomplete="off">
      <button type="button" class="primary-button" id="st-pin-go">${me.pin_set ? "Change PIN" : "Save PIN"}</button></section>
      <section class="panel-list"><h2>Sign-in protection</h2><p>${me.sessions} signed-in device${me.sessions === 1 ? "" : "s"}. Admin sessions end after 30 minutes of no activity. Your authenticator app protects every admin sign-in.</p></section>
      ${typeof adminMfaHTML === "function" ? adminMfaHTML() : ""}`;
    document.getElementById("st-pin-go").onclick = async () => {
      try {
        const body = { pin: document.getElementById("st-pin-new").value.trim(), pin_again: document.getElementById("st-pin-again").value.trim() };
        if (me.pin_set) body.current_pin = document.getElementById("st-pin-cur").value.trim(); else body.password = document.getElementById("st-pin-pw").value;
        showToast((await rawPost("/api/staff/pin", body)).message); S.me = null; await renderAdmin();
      } catch (err) { fail(err); }
    };
  });
  const rawPost = (url, body) => apiRequest(url, { method: "POST", body: JSON.stringify(body) });
})();
