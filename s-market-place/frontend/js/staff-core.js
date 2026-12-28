"use strict";
/* ============================================================================
   staff-core.js — the admin staff system, part 1: PIN prompt, roles → tabs, record drawer,
   Activity feed, Audit log, and the one-time invitation page.
   Loaded after admin.js. Nothing in admin.js is removed; this adds to it.
   ============================================================================ */
(function () {
  const esc = s => escapeHTML(String(s ?? ""));
  const S = window.Staff = { me: null, esc };
  const when = iso => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }); };
  const ago = iso => { const s = (Date.now() - new Date(iso)) / 1000; if (!(s >= 0)) return ""; if (s < 90) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago"; if (s < 86400) return Math.round(s / 3600) + " h ago"; return Math.round(s / 86400) + " d ago"; };
  S.when = when; S.ago = ago;
  const tag = (text, kind = "") => `<span class="st-tag ${kind}">${esc(text)}</span>`;
  S.tag = tag;
  const CAT = { moderation: "Moderation", member: "Members", staff: "Staff", money: "Money", security: "Security" };

  /* ---------------------------------------------------------------- PIN prompt for sensitive changes */
  const rawApi = window.apiRequest;
  async function askPin(first, { needPassword, message }) {
    const html = `
      <h2 id="ui-modal-title">Confirm with your PIN</h2>
      <p class="ui-message">${esc(message || (needPassword ? "This change needs your password and your 6-digit PIN." : "This is a sensitive change. Enter your 6-digit PIN."))}</p>
      ${needPassword ? `<label class="payout-label" for="st-pw">Your password</label><input id="st-pw" type="password" autocomplete="current-password" maxlength="128">` : ""}
      <label class="payout-label" for="st-pin">6-digit PIN</label>
      <input id="st-pin" type="password" inputmode="numeric" autocomplete="off" maxlength="6" pattern="[0-9]*" data-autofocus class="st-pin-input">
      <p class="ui-error" role="alert"></p>
      <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Confirm</button></div>`;
    return uiDialog(html, () => {
      const pin = document.getElementById("st-pin").value.trim(), password = document.getElementById("st-pw")?.value || "";
      if (!/^\d{6}$/.test(pin)) { setDialogError("The PIN is 6 digits."); return undefined; }
      if (needPassword && !password) { setDialogError("Enter your password."); return undefined; }
      return { pin, password };
    });
  }
  window.apiRequest = async function (url, options = {}) {
    try { return await rawApi(url, options); }
    catch (error) {
      const data = error && error.data;
      if (!data || !data.pin_required || String(options.method || "GET").toUpperCase() === "GET") throw error;
      if (data.pin_not_set) { showToast("Set your action PIN first."); S.goto && S.goto("mysec"); throw error; }
      let message = error.message, tries = 0;
      while (tries++ < 5) {
        const answer = await askPin(tries === 1, { needPassword: !!data.password_required, message });
        if (!answer) throw error;
        let body = {};
        try { body = JSON.parse(options.body || "{}"); } catch (_) { /* not JSON */ }
        try { return await rawApi(url, { ...options, body: JSON.stringify({ ...body, pin: answer.pin, ...(answer.password ? { password: answer.password } : {}) }) }); }
        catch (again) {
          if (!(again.data && again.data.pin_required)) throw again;
          if (again.status === 423) { showToast(again.message); throw again; }
          message = again.message;
        }
      }
      throw error;
    }
  };

  /* ---------------------------------------------------------------- right-hand drawer */
  function drawer() {
    let d = document.getElementById("staff-drawer");
    if (!d) { d = document.createElement("aside"); d.id = "staff-drawer"; d.className = "staff-drawer"; d.setAttribute("role", "dialog"); d.setAttribute("aria-modal", "true"); document.body.appendChild(d); }
    return d;
  }
  S.openDrawer = html => { const d = drawer(); d.innerHTML = `<div class="st-row st-between"><span></span><button type="button" class="outline-button" data-st-close aria-label="Close">✕</button></div>${html}`; d.classList.add("on"); d.scrollTop = 0; };
  S.closeDrawer = () => document.getElementById("staff-drawer")?.classList.remove("on");
  document.addEventListener("click", e => { if (e.target.closest?.("[data-st-close]")) S.closeDrawer(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") S.closeDrawer(); });

  S.kv = pairs => `<div class="st-kv">${pairs.filter(Boolean).map(([k, v]) => `<span>${esc(k)}</span><span>${v}</span>`).join("")}</div>`;
  S.reasonDialog = async (title, message, label = "Reason", min = 10) => {
    const html = `<h2 id="ui-modal-title">${esc(title)}</h2><p class="ui-message">${esc(message)}</p><label class="payout-label" for="st-reason">${esc(label)}</label>
      <textarea id="st-reason" rows="3" maxlength="600" data-autofocus></textarea><p class="ui-error" role="alert"></p>
      <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Continue</button></div>`;
    return uiDialog(html, () => { const v = document.getElementById("st-reason").value.trim(); if (v.length < min) { setDialogError(`Write at least ${min} characters.`); return undefined; } return v; });
  };

  /* ---------------------------------------------------------------- roles decide the tabs */
  const TAB_DEFS = [["overview", "Overview", null], ["activity", "Activity", "overview.view"], ["reports", "Reports", "report.view"], ["appeals", "Appeals", "appeal.review"],
    ["traders", "Traders", "trader.view"], ["notices", "Notices", "notice.send"], ["disputes", "Disputes", "dispute.manage"], ["payouts", "Payouts", "payout.manage"],
    ["delivery", "Delivery", "delivery.manage"], ["subs", "Subscriptions", "plan.manage"], ["chat", "Chat & support", "chat.moderate"], ["audit", "Audit log", "overview.view"], ["interest", "Interest", "overview.view"], ["ai", "Stech AI", "ai.manage"], ["communities", "Communities", "community.manage"],
    ["staff", "Staff", "staff.manage"], ["countries", "Countries", "staff.manage"], ["payments", "Payments & rates", "staff.manage"], ["payhealth", "Payments health", "payout.manage"], ["corridors", "Cross-border", "corridor.view"], ["cbrates", "Delivery prices", "corridor.view"], ["security", "Security", "@owner"], ["mysec", "My security", null]];
  const originalRenderAdmin = window.renderAdmin;
  window.renderAdmin = async function () {
    try { S.me = await apiRequest("/api/staff/me"); } catch (error) { S.me = null; }
    const me = S.me;
    ADMIN_TABS.length = 0;
    TAB_DEFS.forEach(([key, label, perm]) => {
      const allowed = !me ? !["activity", "appeals", "notices", "audit", "staff", "countries", "payments", "payhealth", "corridors", "cbrates", "mysec"].includes(key)
        : !perm || (perm === "@owner" ? me.kind !== "staff" : me.perms.includes(perm));
      if (allowed) ADMIN_TABS.push([key, label]);
    });
    if (!ADMIN_TABS.some(([k]) => k === adminTab)) adminTab = "overview";
    await originalRenderAdmin.apply(this, arguments);
    const tabBar = document.querySelector(".admin-tabs");     // a search box to find an admin tab fast
    if (tabBar && !document.getElementById("admin-tab-search")) tabBar.insertAdjacentHTML("beforebegin", '<label class="list-search admin-tab-search"><span aria-hidden="true">⌕</span><input id="admin-tab-search" type="search" placeholder="Search admin tabs" autocomplete="off" aria-label="Search admin tabs"></label><p class="muted admin-tab-none" id="admin-tab-none" hidden>No tab matches that.</p>');
    if (me) {
      const bar = document.querySelector(".admin-tabs");
      if (bar) bar.insertAdjacentHTML("beforebegin", `<p class="st-who">${esc(me.name)} · <b>${esc(me.role_label)}</b>${me.country ? " · " + esc(me.country.toUpperCase()) : me.kind === "super" ? " · all countries" : ""}${me.extras.length ? ` · ${tag("+" + me.extras.length + " extra permission" + (me.extras.length === 1 ? "" : "s"), "warn")}` : ""}${me.pin_set ? "" : ` · <a href="#" data-st-goto="mysec">Set your action PIN</a>`}</p>`);
    }
  };
  const originalShowAdminTab = window.showAdminTab;
  const LOADERS = {};
  S.register = (key, fn) => { LOADERS[key] = fn; };
  S.goto = key => { if (document.querySelector("[data-admin-tab]")) showAdminTab(key); else { showPage("admin"); setTimeout(() => showAdminTab(key), 600); } };
  window.showAdminTab = function (name) {
    if (!LOADERS[name]) return originalShowAdminTab.apply(this, arguments);
    adminTab = name;
    document.querySelectorAll("[data-admin-tab]").forEach(b => b.setAttribute("aria-selected", String(b.dataset.adminTab === name)));
    document.querySelectorAll("[data-admin-pane]").forEach(p => { p.hidden = p.dataset.adminPane !== name; });
    const pane = document.getElementById(`admin-pane-${name}`);
    if (pane) LOADERS[name](pane);
  };
  document.addEventListener("click", e => { const a = e.target.closest?.("[data-st-goto]"); if (a) { e.preventDefault(); S.goto(a.dataset.stGoto); } });

  /* open the main data behind a record */
  S.openTarget = (type, id) => {
    S.closeDrawer();
    if (type === "product") { S.goto("reports"); setTimeout(() => S.openCase && S.openCase(id), 150); }
    else if (type === "trader") { S.goto("traders"); setTimeout(() => S.openTrader && S.openTrader(id), 150); }
    else if (type === "staff" || type === "invite") S.goto("staff");
    else if (type === "country") S.goto("countries");
    else if (type === "corridor") S.goto("corridors");
    else if (type === "appeal") { S.goto("appeals"); setTimeout(() => S.openAppeal && S.openAppeal(id), 150); }
    else if (type === "dispute") S.goto("disputes");
    else if (type === "payout") S.goto("payouts");
    else if (type === "notice") { S.goto("notices"); setTimeout(() => S.openNotice && S.openNotice(id), 150); }
    else S.goto("audit");
  };

  /* ---------------------------------------------------------------- one record */
  const actionLabel = r => ({ "product.hide": "hid product", "product.require_edits": "hid product until edited", "product.warn": "warned about product", "product.remove": "removed product", "product.unhide": "unhid product",
    "product.dismiss": "dismissed reports on", "trader.suspend": "suspended trader", "trader.reactivate": "reactivated trader", "trader.verified": "verified", "trader.unverified": "removed the Verified badge of",
    "trader.force_logout": "signed out", "trader.suspension_ended": "suspension ended for", "notice.send": "sent notice", "staff.invite": "invited", "staff.invite_cancelled": "cancelled invite for", "staff.invite_resent": "resent invite to",
    "staff.joined": "joined as admin:", "staff.role_changed": "changed role of", "staff.suspended": "suspended admin", "staff.restored": "restored admin", "staff.grant": "gave extra permissions to",
    "staff.grant_reversed": "removed an extra permission from", "staff.grants_cleared": "removed all extra permissions from", "staff.converted": "made staff:", "country.limit": "changed admin limit for", "pin.changed": "changed PIN",
    "pin.locked": "PIN locked after wrong tries:", "audit.export": "exported the audit log", "action.reversed": "reversed an action on", "appeal.filed": "filed an appeal about", "appeal.upheld": "upheld appeal for",
    "appeal.reversed": "reversed the decision after appeal for", "appeal.partly_reversed": "partly reversed after appeal for", "dispute.release": "paid the seller in dispute", "dispute.refund": "refunded the buyer in dispute",
    "payout.paid": "marked paid", "payout.rejected": "rejected payout" }[r.action] || r.action.replace(".", " "));
  S.actionLabel = actionLabel;
  S.lineHTML = r => `<li class="st-line" data-st-record="${r.id}" tabindex="0">${r.impact ? tag("High-impact", "bad") : tag(CAT[r.category] || r.category)}
      <b>${esc(r.who)}</b> <span class="muted">(${esc(r.role || "—")}${r.country ? " · " + esc(r.country) : ""})</span> ${esc(actionLabel(r))} <span class="st-link">${esc(r.target)}</span>${r.reason ? ` — “${esc(r.reason.slice(0, 110))}${r.reason.length > 110 ? "…" : ""}”` : ""}
      <small class="muted"> ${esc(ago(r.when))}${r.case_id ? " · case #" + r.case_id : ""}</small></li>`;

  async function openRecord(id) {
    try {
      const d = await apiRequest(`/api/staff/audit/${id}`), r = d.record;
      const diff = (r.before || r.after) ? S.kv([r.before ? ["Before", `<code>${esc(JSON.stringify(r.before))}</code>`] : null, r.after ? ["After", `<code>${esc(JSON.stringify(r.after))}</code>`] : null]) : "";
      S.openDrawer(`<h2>Record #${r.id}</h2><p>${r.impact ? tag("High-impact", "bad") : tag(CAT[r.category] || r.category)} ${d.chain_ok === false ? tag("Chain broken", "bad") : tag("Chain verified ✓", "ok")}</p>
        ${S.kv([["Who", `${esc(r.who)} <span class="muted">(${esc(r.role || "—")})</span>`], ["Action", esc(actionLabel(r))], ["Target", `<b>${esc(r.target)}</b>`], ["Reason", esc(r.reason || "—")],
          ["When", esc(new Date(r.when).toLocaleString())], ["Country", esc(r.country || "—")], ["Case", r.case_id ? "#" + r.case_id : "—"], ["Device / IP", `${esc(r.device)} · ${esc(r.ip)}`]])}${diff}
        <div class="st-row"><button type="button" class="primary-button" data-st-open-target="${esc(r.target_type)}:${r.target_id || ""}">Open the main data</button>
        ${d.reversible ? `<button type="button" class="outline-button is-danger" data-st-reverse="${r.id}">Reverse</button>` : ""}
        ${r.actor_id ? `<button type="button" class="outline-button" data-st-admin-log="${r.actor_id}" data-name="${esc(r.who)}">This admin's log</button>` : ""}</div>`);
    } catch (error) { showToast(error.message); }
  }
  S.openRecord = openRecord;
  document.addEventListener("click", async e => {
    const line = e.target.closest?.("[data-st-record]");
    if (line) { openRecord(line.dataset.stRecord); return; }
    const go = e.target.closest?.("[data-st-open-target]");
    if (go) { const [t, i] = go.dataset.stOpenTarget.split(":"); S.openTarget(t, i ? Number(i) : null); return; }
    const rev = e.target.closest?.("[data-st-reverse]");
    if (rev) {
      const reason = await S.reasonDialog("Reverse this action", "The trader will be told it was reversed. Explain why.");
      if (!reason) return;
      try { showToast((await apiRequest(`/api/staff/audit/${rev.dataset.stReverse}/reverse`, { method: "POST", body: JSON.stringify({ reason }) })).message); S.closeDrawer(); refreshActive(); }
      catch (err) { showToast(err.message); }
      return;
    }
    const log = e.target.closest?.("[data-st-admin-log]");
    if (log) { S.closeDrawer(); S.auditFilter = { admin: log.dataset.stAdminLog, adminName: log.dataset.name }; S.goto("audit"); }
  });
  document.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.matches?.("[data-st-record]")) openRecord(e.target.dataset.stRecord); });
  function refreshActive() { const pane = document.getElementById(`admin-pane-${adminTab}`); if (pane && LOADERS[adminTab]) LOADERS[adminTab](pane, true); }
  S.refresh = refreshActive;

  /* ---------------------------------------------------------------- Activity feed */
  let feedTimer = 0, feedImpact = false;
  S.register("activity", async (pane, quiet) => {
    if (!quiet || !pane.dataset.ready) {
      pane.dataset.ready = "1";
      pane.innerHTML = `<section class="panel-list"><h2>Live activity</h2><p class="muted">Every admin action, the moment it happens. Tap a line to open the full record. Actions have already taken effect; some can be reversed.</p>
        <div id="st-kpis" class="st-kpis"></div>
        <div class="st-row"><label class="st-check"><input type="checkbox" id="st-feed-impact" ${feedImpact ? "checked" : ""}> High-impact only</label><span class="st-tag ok">● live</span></div>
        <ul class="st-feed" id="st-feed"></ul></section>`;
      document.getElementById("st-feed-impact").addEventListener("change", ev => { feedImpact = ev.target.checked; S.register && refreshActive(); });
    }
    try {
      const d = await apiRequest(`/api/staff/feed${feedImpact ? "?impact=1" : ""}`);
      const k = [[d.today, "Actions (24 h)", "audit"], [d.high_impact, "High-impact", "impact"], [d.open_appeals, "Open appeals", "appeals"], [d.pending_invites, "Pending invites", "staff"]]
        .filter(x => x[0] !== null && x[0] !== undefined && !(x[2] === "staff" && !(S.me && S.me.perms.includes("staff.manage"))) && !(x[2] === "appeals" && !(S.me && S.me.perms.includes("appeal.review"))));
      document.getElementById("st-kpis").innerHTML = k.map(([n, l, go]) => `<button type="button" class="st-kpi" data-st-kpi="${go}"><b>${n}</b><span>${esc(l)}</span></button>`).join("");
      document.getElementById("st-feed").innerHTML = d.rows.length ? d.rows.map(S.lineHTML).join("") : '<li class="muted">Nothing yet.</li>';
    } catch (error) { document.getElementById("st-feed").innerHTML = `<li class="muted">${esc(error.message)}</li>`; }
    clearInterval(feedTimer);
    feedTimer = setInterval(() => { if (adminTab === "activity" && document.getElementById("admin-pane-activity") && !document.hidden) refreshActive(); else if (adminTab !== "activity") clearInterval(feedTimer); }, 20000);
  });
  document.addEventListener("click", e => {
    const k = e.target.closest?.("[data-st-kpi]");
    if (!k) return;
    if (k.dataset.stKpi === "impact") { S.auditFilter = { impact: "1" }; S.goto("audit"); } else S.goto(k.dataset.stKpi);
  });

  /* ---------------------------------------------------------------- Audit log */
  const A = { tab: "all", q: "", month: "", country: "", admin: "", adminName: "", type: "", impact: "", page: 1 };
  const monthName = m => { const [y, mo] = m.split("-"); return new Date(Date.UTC(+y, +mo - 1, 1)).toLocaleString([], { month: "long", year: "numeric", timeZone: "UTC" }); };
  function auditQuery() { const q = new URLSearchParams({ page: A.page, per: 40 }); ["q", "month", "country", "admin", "type", "impact"].forEach(k => { if (A[k]) q.set(k, A[k]); }); return q; }
  async function loadAudit(pane) {
    const body = document.getElementById("st-audit-body"); if (!body) return;
    try {
      const d = await apiRequest("/api/staff/audit?" + auditQuery());
      const chips = [A.q && "Search: " + A.q, A.month && monthName(A.month), A.country && "Country " + A.country, A.admin && (A.adminName || "Admin #" + A.admin), A.type && CAT[A.type], A.impact && "High-impact"].filter(Boolean);
      document.getElementById("st-audit-chips").innerHTML = chips.map(c => `<span class="st-chip">${esc(c)}</span>`).join("") + (chips.length ? ' <button type="button" class="st-linkbtn" data-st-audit-clear>clear all</button>' : "");
      const sum = document.getElementById("st-audit-sum");
      sum.innerHTML = A.tab === "month" ? d.months.map(m => `<button type="button" class="st-kpi" data-st-audit-month="${m.month}"><b>${m.count}</b><span>${esc(monthName(m.month))}${m.high_impact ? " · " + m.high_impact + " high-impact" : ""}</span></button>`).join("")
        : A.tab === "country" ? d.countries.map(c => `<button type="button" class="st-kpi" data-st-audit-country="${c.country}"><b>${c.count}</b><span>${esc(c.country)}</span></button>`).join("")
        : A.tab === "admin" ? d.admins.map(a => `<button type="button" class="st-kpi" data-st-audit-admin="${a.id}" data-name="${esc(a.name)}"><b>${a.count}</b><span>${esc(a.name)}</span></button>`).join("") : "";
      body.innerHTML = d.rows.length ? `<ul class="st-feed">${d.rows.map(S.lineHTML).join("")}</ul>` : '<p class="muted">No records match.</p>';
      document.getElementById("st-audit-count").textContent = `${d.total} record${d.total === 1 ? "" : "s"}`;
      document.getElementById("st-audit-pager").innerHTML = (A.page > 1 || d.has_more) ? `<button type="button" class="outline-button" data-st-audit-page="-1" ${A.page <= 1 ? "disabled" : ""}>‹ Newer</button> <span class="muted">Page ${A.page}</span> <button type="button" class="outline-button" data-st-audit-page="1" ${d.has_more ? "" : "disabled"}>Older ›</button>` : "";
      const m = document.getElementById("st-audit-month"); if (m && !m.dataset.filled) { m.innerHTML = '<option value="">All months</option>' + d.months.map(x => `<option value="${x.month}">${esc(monthName(x.month))}</option>`).join(""); m.dataset.filled = "1"; m.value = A.month; }
      const c = document.getElementById("st-audit-country"); if (c && !c.dataset.filled) { c.innerHTML = '<option value="">All countries</option>' + d.countries.map(x => `<option value="${x.country.toLowerCase()}">${esc(x.country)}</option>`).join(""); c.dataset.filled = "1"; c.value = A.country; }
      const a = document.getElementById("st-audit-admin"); if (a && !a.dataset.filled) { a.innerHTML = '<option value="">All admins</option>' + d.admins.map(x => `<option value="${x.id}">${esc(x.name)}</option>`).join(""); a.dataset.filled = "1"; a.value = A.admin; }
    } catch (error) { body.innerHTML = `<p class="muted">${esc(error.message)}</p>`; }
  }
  S.register("audit", async (pane, quiet) => {
    if (S.auditFilter) { Object.assign(A, { q: "", month: "", country: "", admin: "", adminName: "", type: "", impact: "", page: 1, tab: "all" }, S.auditFilter); S.auditFilter = null; pane.dataset.ready = ""; }
    if (!pane.dataset.ready) {
      pane.dataset.ready = "1";
      const canExport = S.me && S.me.perms.includes("data.export");
      pane.innerHTML = `<section class="panel-list"><h2>Audit log</h2><p class="muted">Read-only. Every line is chained to the one before it, so any change to history is detected.</p>
        <div class="st-tabs" role="tablist">${[["all", "All activity"], ["month", "Monthly"], ["country", "By country"], ["admin", "By admin"]].map(([k, l]) => `<button type="button" class="st-tab" data-st-audit-tab="${k}" aria-selected="${A.tab === k}">${l}</button>`).join("")}</div>
        <div class="st-filters"><input type="search" id="st-audit-q" value="${esc(A.q)}" placeholder="Search admin, trader, product, case #, reason, IP…" maxlength="80">
          <select id="st-audit-month"></select><select id="st-audit-country"></select><select id="st-audit-admin"></select>
          <select id="st-audit-type"><option value="">All types</option>${Object.entries(CAT).map(([k, l]) => `<option value="${k}" ${A.type === k ? "selected" : ""}>${l}</option>`).join("")}</select></div>
        <div id="st-audit-chips" class="st-row"></div><div id="st-audit-sum" class="st-kpis"></div><div id="st-audit-body"><p class="muted">Loading…</p></div>
        <div class="st-row st-between"><span class="muted" id="st-audit-count"></span><span id="st-audit-pager"></span>${canExport ? '<button type="button" class="outline-button" data-st-audit-export>Export CSV</button>' : ""}</div></section>`;
      let timer = 0;
      pane.querySelector("#st-audit-q").addEventListener("input", ev => { clearTimeout(timer); timer = setTimeout(() => { A.q = ev.target.value.trim(); A.page = 1; loadAudit(); }, 300); });
      [["month", "month"], ["country", "country"], ["admin", "admin"], ["type", "type"]].forEach(([k, id]) => pane.querySelector("#st-audit-" + id).addEventListener("change", ev => {
        A[k] = ev.target.value; if (k === "admin") A.adminName = ev.target.selectedOptions[0]?.textContent || ""; A.page = 1; loadAudit(); }));
    }
    loadAudit();
  });
  document.addEventListener("click", async e => {
    const t = e.target.closest?.("[data-st-audit-tab],[data-st-audit-month],[data-st-audit-country],[data-st-audit-admin],[data-st-audit-page],[data-st-audit-clear],[data-st-audit-export]");
    if (!t) return;
    const pane = document.getElementById("admin-pane-audit");
    const sync = () => { ["month", "country", "admin"].forEach(k => { const el = document.getElementById("st-audit-" + k); if (el) el.value = A[k]; }); const q = document.getElementById("st-audit-q"); if (q) q.value = A.q; document.getElementById("st-audit-type").value = A.type; };
    if (t.dataset.stAuditTab) { A.tab = t.dataset.stAuditTab; pane.querySelectorAll("[data-st-audit-tab]").forEach(b => b.setAttribute("aria-selected", String(b === t))); A.page = 1; }
    else if (t.dataset.stAuditMonth) { A.month = t.dataset.stAuditMonth; A.page = 1; }
    else if (t.dataset.stAuditCountry) { A.country = t.dataset.stAuditCountry.toLowerCase(); A.page = 1; }
    else if (t.dataset.stAuditAdmin) { A.admin = t.dataset.stAuditAdmin; A.adminName = t.dataset.name; A.page = 1; }
    else if (t.dataset.stAuditPage) A.page = Math.max(1, A.page + Number(t.dataset.stAuditPage));
    else if (t.hasAttribute("data-st-audit-clear")) Object.assign(A, { q: "", month: "", country: "", admin: "", adminName: "", type: "", impact: "", page: 1 });
    else if (t.hasAttribute("data-st-audit-export")) {
      try {
        const base = String(window.SMP_API_BASE_URL || "").replace(/\/$/, "");
        const send = async extra => fetch(`${base}/api/staff/audit/export`, { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY)}` },
          body: JSON.stringify({ filters: Object.fromEntries(auditQuery()), ...extra }) });
        let answer = await askPin(true, { needPassword: false, message: "Exporting the log is logged. Enter your PIN." });
        if (!answer) return;
        const res = await send({ pin: answer.pin });
        if (!res.ok) { const j = await res.json().catch(() => ({})); throw new Error(j.error || "Could not export."); }
        const blob = await res.blob(), a = document.createElement("a");
        a.href = URL.createObjectURL(blob); a.download = "audit-log.csv"; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } catch (err) { showToast(err.message); }
      return;
    }
    sync(); loadAudit();
  });

  /* ---------------------------------------------------------------- one-time invitation page */
  async function startInvite(token) {
    let info;
    try { info = await rawApi(`/api/staff/invite/${encodeURIComponent(token)}`); }
    catch (error) { await uiDialog(`<h2 id="ui-modal-title">Invitation not valid</h2><p class="ui-message">${esc(error.message)}</p><div class="ui-actions"><button type="button" class="primary-button" data-ui-ok>OK</button></div>`); history.replaceState(null, "", location.pathname); return; }
    const html = `<h2 id="ui-modal-title">Join STECH MART as ${esc(info.role_label)}</h2>
      <p class="ui-message">Country: <b>${esc(info.country.toUpperCase())}</b> · Email: <b>${esc(info.email)}</b><br>This link works once. Next you will set up your authenticator app and your 6-digit action PIN.</p>
      <label class="payout-label" for="sti-first">First name</label><input id="sti-first" maxlength="80" autocomplete="given-name">
      <label class="payout-label" for="sti-last">Last name</label><input id="sti-last" maxlength="80" autocomplete="family-name">
      <label class="payout-label" for="sti-user">Username</label><input id="sti-user" maxlength="30" autocomplete="username">
      <label class="payout-label" for="sti-pass">Password (10+ characters)</label><input id="sti-pass" type="password" maxlength="128" autocomplete="new-password">
      <p class="ui-error" role="alert"></p><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Later</button><button type="button" class="primary-button" data-ui-ok>Create my admin account</button></div>`;
    const values = await uiDialog(html, () => {
      const v = { first_name: document.getElementById("sti-first").value.trim(), last_name: document.getElementById("sti-last").value.trim(), username: document.getElementById("sti-user").value.trim(), password: document.getElementById("sti-pass").value };
      if (!v.first_name || !v.last_name) { setDialogError("Enter your first and last name."); return undefined; }
      if (v.password.length < 10) { setDialogError("Use at least 10 characters for the password."); return undefined; }
      return v;
    });
    if (!values) return;
    try {
      const result = await rawApi("/api/staff/invite/accept", { method: "POST", body: JSON.stringify({ token, ...values }) });
      localStorage.setItem(TOKEN_KEY, result.token);
      history.replaceState(null, "", location.pathname);
      currentUser = result.user; updateHeaderAccount(); showToast(result.message);
      showPage("admin");
    } catch (error) { showToast(error.message); startInvite(token); }
  }
  const inviteToken = new URLSearchParams(location.search).get("staff-invite");
  if (inviteToken) window.addEventListener("load", () => setTimeout(() => startInvite(inviteToken), 600));
})();

/* admin tab search: type part of a tab's name (or a keyword); matching tabs stay, Enter opens the first one */
(() => {
  const keywords = { traders: "sellers shops verify", payouts: "money withdraw", delivery: "shipping", subs: "plans subscription", ai: "image photo", communities: "community places areas", chat: "support messages", reports: "flag" };
  const match = () => {
    const q = (document.getElementById("admin-tab-search")?.value || "").trim().toLowerCase();
    let shown = 0, first = null;
    document.querySelectorAll(".admin-tabs [data-admin-tab]").forEach(b => {
      const hay = `${b.textContent} ${keywords[b.dataset.adminTab] || ""}`.toLowerCase();
      const hit = !q || q.split(/\s+/).every(w => hay.includes(w));
      b.hidden = !hit; if (hit) { shown++; first = first || b; }
    });
    const none = document.getElementById("admin-tab-none"); if (none) none.hidden = shown > 0;
    return first;
  };
  document.addEventListener("input", e => { if (e.target.id === "admin-tab-search") match(); });
  document.addEventListener("keydown", e => { if (e.target.id === "admin-tab-search" && e.key === "Enter") { e.preventDefault(); const b = match(); if (b) b.click(); } });
})();
