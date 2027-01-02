"use strict";
/* ============================================================================
   admin.js — the marketplace owner's screen: where the money is, disputes to
   decide, and trader payouts to send. (Only accounts in ADMIN_USER_IDS see it.)
   ============================================================================ */

function adminOverviewHTML(overview) {
  const box = (label, value, hint) => `<div class="earn-box"><span>${label}</span><strong>${value}</strong><small>${hint}</small></div>`;
  const groups = (overview.by_currency && overview.by_currency.length ? overview.by_currency : [{ currency: "NGN", ...overview }]).map(c => {
    const m = n => formatPrice(n, c.currency);
    return `${overview.by_currency && overview.by_currency.length > 1 ? `<h3 class="earn-currency">${escapeHTML(c.currency)}</h3>` : ""}<div class="earn-grid">
    ${box("In escrow", m(c.held_in_escrow), "Paid by buyers, not yet delivered")}
    ${box("On hold", m(c.disputed), `${overview.open_disputes} open dispute(s) in total`)}
    ${box("Owed to traders", m(c.owed_to_traders), `${overview.payouts_waiting} payout(s) waiting in total`)}
    ${box("Paid out", m(c.paid_out), "Sent to traders")}
    ${box("Your commission", m(c.commission_earned), "From confirmed deliveries")}
  </div>`;
  }).join("");
  return `<section class="panel-list"><h2>Money overview</h2>${groups}<p class="muted earn-note">Each currency is shown on its own and never added to another. Each should match the balance of the payment account that holds it.</p></section>`;
}

/* ---- Verify traders: the superadmin picks a trader and gives or removes the Verified badge ---- */
function adminTradersHTML() {
  return `<section class="panel-list">
    <h2>Verify traders</h2>
    <p class="muted">Search for a trader, then give or remove the Verified badge. Shoppers see the badge on the trader's shop, products and shop list.</p>
    <div class="list-tools">
      <label class="list-search"><span aria-hidden="true">⌕</span><input id="admin-trader-search" type="search" placeholder="Shop name, username, name or email" autocomplete="off" maxlength="80"></label>
      <button class="outline-button" type="button" data-admin-trader-search>Search</button>
    </div>
    <div id="admin-traders-list"><p class="muted">Loading traders…</p></div>
  </section>`;
}

function adminTraderRowHTML(trader) {
  const name = trader.store_name || `${trader.first_name} ${trader.last_name}`;
  return `<article class="order-card admin-trader-row">
    <div class="order-head"><h3>${escapeHTML(name)}${verifiedBadgeHTML(trader.is_verified, true)}</h3>
      <span class="badge ${trader.is_verified ? "badge-paid" : ""}">${trader.is_verified ? "Verified" : "Not verified"}</span></div>
    <p class="order-meta">@${escapeHTML(trader.username)} · ${escapeHTML(trader.email)}<br>
      ${trader.products} product(s) · ${trader.rating_count ? `${Number(trader.rating).toFixed(1)}★ from ${trader.rating_count} rating(s)` : "no ratings yet"} · joined ${escapeHTML(formatDate(trader.created_at))}</p>
    <div class="order-actions">${trader.is_verified
      ? `<button class="outline-button" type="button" data-admin-verify="${trader.id}" data-verified="false">Remove verification</button>`
      : `<button class="primary-button" type="button" data-admin-verify="${trader.id}" data-verified="true">Verify trader</button>`}</div>
  </article>`;
}

async function loadAdminTraders() {
  const list = document.getElementById("admin-traders-list");
  if (!list) return;
  const query = document.getElementById("admin-trader-search")?.value.trim() || "";
  const st = adminState.traders;
  if (query !== st.lastQuery) { st.page = 1; st.lastQuery = query; }   // a new search starts on page 1
  list.innerHTML = '<p class="muted">Loading traders…</p>';
  try {
    const { traders, has_more } = await apiRequest(`/api/admin/traders?q=${encodeURIComponent(query)}&page=${st.page}`);
    list.innerHTML = (traders.length ? traders.map(adminTraderRowHTML).join("") : '<p class="muted">No traders matched that search.</p>') + adminPagerHTML("traders", st.page, has_more);
  } catch (error) {
    list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

async function setTraderVerified(id, verified) {
  try {
    const result = await apiRequest(`/api/admin/traders/${id}/verify`, { method: "POST", body: JSON.stringify({ verified }) });
    showToast(result.message);
  } catch (error) {
    showToast(error.message);
  }
  loadAdminTraders();
}

function adminSubscriptionPlansHTML(plans) {
  const monthly = Number(plans.monthly) || 3500;
  const yearly = Number(plans.yearly) || 37800;

  return `<section class="panel-list">
    <h2>Trader subscription prices</h2>
    <p class="muted">Saving a price syncs it to Paystack for new subscribers. Existing subscriptions keep their current price.</p>

    <div class="order-actions">
      <label for="admin-plan-monthly">Monthly price (naira)</label>
      <input id="admin-plan-monthly" type="number" min="1" max="100000000" step="1" value="${monthly}">
      <button class="outline-button" type="button" data-admin-plan-save="monthly">Save monthly price</button>

      <label for="admin-plan-yearly">Yearly price (naira)</label>
      <input id="admin-plan-yearly" type="number" min="1" max="100000000" step="1" value="${yearly}">
      <button class="outline-button" type="button" data-admin-plan-save="yearly">Save yearly price</button>
    </div>
    <p id="admin-plan-message" class="muted" aria-live="polite"></p>
  </section>`;
}

function adminMfaHTML() {
  return `<section class="panel-list">
    <h2>Admin sign-in security</h2>
    <p class="muted">Set up an authenticator app for this admin account.</p>

    <div class="order-actions">
      <label for="admin-mfa-password">Confirm your password</label>
      <input id="admin-mfa-password" type="password" autocomplete="current-password">
      <button class="primary-button" type="button" data-admin-mfa-start>
        Set up authenticator
      </button>
    </div>

    <div id="admin-mfa-enrollment" hidden>
      <p>Scan this QR code with your authenticator app, then enter its current six-digit code.</p>
      <div id="admin-mfa-qr" aria-label="Authenticator setup QR code"></div>

      <div class="order-actions">
        <label for="admin-mfa-code">Six-digit code</label>
        <input id="admin-mfa-code" inputmode="numeric" autocomplete="one-time-code"
               maxlength="6" pattern="[0-9]{6}">
        <button class="primary-button" type="button" data-admin-mfa-confirm>
          Verify and enable
        </button>
      </div>
    </div>

        <div class="panel-list">
      <h3>Recovery codes</h3>
      <p class="muted">Generate backup codes in case you lose access to your authenticator app.</p>

      <div class="order-actions">
        <label for="admin-mfa-recovery-password">Confirm your password</label>
        <input id="admin-mfa-recovery-password" type="password" autocomplete="current-password">

        <label for="admin-mfa-recovery-totp">Current authenticator code</label>
        <input id="admin-mfa-recovery-totp" inputmode="numeric"
               autocomplete="one-time-code" maxlength="6">

        <button class="outline-button" type="button" data-admin-mfa-recovery>
          Generate recovery codes
        </button>
      </div>

      <pre id="admin-mfa-recovery-list" hidden></pre>
    </div>

    <p id="admin-mfa-message" class="muted" aria-live="polite"></p>
  </section>`;
}

let adminStaff = [];
function disputeCardHTML(dispute) {
  const photos = [dispute.photo1, dispute.photo2].filter(Boolean)
    .map(url => `<a href="${escapeHTML(url)}" target="_blank" rel="noopener"><img class="evidence" src="${escapeHTML(url)}" alt="Evidence photo"></a>`).join("");
  const open = dispute.status === "open";
  return `<article class="order-card">
    <div class="order-head"><h3>${escapeHTML(dispute.product_name)} × ${dispute.quantity}</h3>
      <span class="badge ${open ? "badge-pending" : dispute.status === "released" ? "badge-paid" : "badge-bad"}">${open ? "Open" : dispute.status === "released" ? "Seller paid" : "Buyer refunded"}</span></div>
    <p class="order-meta"><strong>${escapeHTML(dispute.reason)}</strong> · order #${dispute.order_id} · ${formatPrice(dispute.amount)}<br>
      Buyer: ${escapeHTML(dispute.buyer_name)} (${escapeHTML(dispute.buyer_phone)}) · Seller: ${escapeHTML(dispute.store_name || "")}<br>
      Reported ${escapeHTML(formatDate(dispute.created_at))}</p>
    <p>${escapeHTML(dispute.details)}</p>
    ${photos ? `<div class="evidence-row">${photos}</div>` : ""}
    ${dispute.admin_note ? `<p class="muted">Your note: ${escapeHTML(dispute.admin_note)}</p>` : ""}
    ${open && adminStaff.length > 1 ? `<label class="assign-row">Handled by <select data-assign-dispute="${dispute.id}"><option value="">Nobody yet</option>${adminStaff.map(a => `<option value="${a.id}" ${dispute.assigned_to === a.id ? "selected" : ""}>${escapeHTML(a.name)}${a.id === currentUser.id ? " (me)" : ""}</option>`).join("")}</select></label>` : (dispute.assigned_name ? `<p class="muted">Handled by ${escapeHTML(dispute.assigned_name)}</p>` : "")}
    ${open ? `<div class="order-actions">
      <button class="primary-button" type="button" data-admin-resolve="${dispute.id}" data-decision="release">Pay the seller</button>
      <button class="outline-button" type="button" data-admin-resolve="${dispute.id}" data-decision="refund">Refund the buyer</button></div>` : ""}
  </article>`;
}

function payoutRowHTML(payout) {
  const waiting = payout.status === "requested";
  return `<article class="order-card">
    <div class="order-head"><h3>${formatPrice(payout.amount, payout.currency)} · ${escapeHTML(payout.store_name || payout.username)}</h3>
      <span class="badge ${waiting || payout.status === "processing" ? "badge-pending" : payout.status === "paid" ? "badge-paid" : "badge-bad"}">${PAYOUT_LABEL[payout.status]}</span></div>
    <p class="order-meta">Send to: <strong>${escapeHTML(payout.account_name)}</strong>${payout.name_verified === false ? ' <span class="badge badge-pending">Name typed by trader, not checked</span>' : ""}<br>${escapeHTML(payout.bank_name)} · ${escapeHTML(payout.account_number)}<br>
      Requested ${escapeHTML(formatDate(payout.created_at))}${payout.reference ? ` · ref ${escapeHTML(payout.reference)}` : ""}${payout.note ? ` · ${escapeHTML(payout.note)}` : ""}</p>
    ${waiting && payout.auto_decision ? (payout.auto_decision === "auto" ? '<p class="payout-auto"><span class="badge badge-paid">All automatic checks passed</span></p>' : `<div class="payout-review"><span class="badge badge-pending">Needs your review</span><ul>${(payout.review_texts || []).map(t => `<li>${escapeHTML(t)}</li>`).join("")}</ul></div>`) : ""}
    ${waiting ? `<div class="order-actions">
      <button class="primary-button" type="button" data-admin-paid="${payout.id}">Mark as paid</button>
      <button class="outline-button" type="button" data-admin-reject="${payout.id}">Decline</button></div>` : ""}
  </article>`;
}

/* ---- Admin tabs: every kind of data lives in its own tab, searched and paged, so a big marketplace stays manageable ---- */
const ADMIN_TABS = [["overview", "Overview"], ["traders", "Traders"], ["disputes", "Disputes"], ["payouts", "Payouts"], ["delivery", "Delivery"], ["subs", "Subscriptions"], ["reports", "Reports"], ["chat", "Chat & support"], ["security", "Security"], ["interest", "Interest"]];
let adminTab = "overview";
const adminState = {
  traders: { page: 1, lastQuery: "" },
  disputes: { q: "", status: "open", page: 1 },
  reports: { q: "", status: "open", page: 1 },
  payouts: { q: "", status: "requested", page: 1 },
  subs: { q: "", status: "", page: 1 },
  security: { kind: "", page: 1 }
};

function adminPagerHTML(list, page, hasMore) {
  if (page <= 1 && !hasMore) return "";
  return `<div class="pager"><button type="button" class="outline-button" data-admin-page="-1" data-admin-list="${list}" ${page <= 1 ? "disabled" : ""}>‹ Previous</button>
    <span class="muted">Page ${page}</span>
    <button type="button" class="outline-button" data-admin-page="1" data-admin-list="${list}" ${hasMore ? "" : "disabled"}>Next ›</button></div>`;
}

function adminFilterBarHTML(list, state, statuses, placeholder) {
  return `<div class="list-tools admin-filters">
    <label class="list-search"><span aria-hidden="true">⌕</span><input type="search" data-admin-q="${list}" value="${escapeHTML(state.q || "")}" placeholder="${escapeHTML(placeholder)}" autocomplete="off" maxlength="80"></label>
    <select data-admin-filter="${list}" aria-label="Filter">${statuses.map(([v, l]) => `<option value="${v}" ${state.status === v ? "selected" : ""}>${l}</option>`).join("")}</select>
  </div>`;
}

async function renderAdmin() {
  const target = document.getElementById("admin-content");
  if (!currentUser || !currentUser.is_admin) {
    target.innerHTML = '<div class="empty-state"><h2>This area is for the marketplace admin.</h2><p>Your account is not listed as an admin.</p></div>';
    return;
  }
  target.innerHTML = '<p class="muted">Loading…</p>';
  let overview;
  try {
    overview = await apiRequest("/api/admin/overview");
  } catch (error) {
    if (error.data && error.data.mfa_setup_required) {      // two-step login is compulsory: nothing else opens until it is set up
      target.innerHTML = `<section class="panel-list"><h2>One more step</h2><p>Two-step login is required for the admin area. Set up your authenticator app below, then log out and log in again with your code.</p></section>` + adminMfaHTML();
    } else {
      target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
    }
    return;
  }
  adminOverviewData = overview;
  target.innerHTML = `<nav class="admin-tabs" role="tablist" aria-label="Admin sections">${ADMIN_TABS.map(([key, label]) => {
      const pill = key === "disputes" ? overview.open_disputes : key === "payouts" ? overview.payouts_waiting : key === "reports" ? overview.open_reports : 0;
      return `<button type="button" role="tab" data-admin-tab="${key}" aria-selected="${adminTab === key}">${label}${pill ? ` <span class="cm-pill">${pill}</span>` : ""}</button>`;
    }).join("")}</nav>
    ${ADMIN_TABS.map(([key]) => `<div id="admin-pane-${key}" class="admin-pane" data-admin-pane="${key}" ${adminTab === key ? "" : "hidden"}></div>`).join("")}`;
  showAdminTab(adminTab);
}
let adminOverviewData = null;

function showAdminTab(name) {
  adminTab = name;
  document.querySelectorAll("[data-admin-tab]").forEach(b => b.setAttribute("aria-selected", String(b.dataset.adminTab === name)));
  document.querySelectorAll("[data-admin-pane]").forEach(p => { p.hidden = p.dataset.adminPane !== name; });
  const pane = document.getElementById(`admin-pane-${name}`);
  if (!pane) return;
  ({ overview: loadAdminOverviewTab, traders: loadAdminTradersTab, disputes: loadAdminDisputes, payouts: loadAdminPayouts,
     subs: loadAdminSubs, delivery: () => loadAdminDelivery(), security: loadAdminSecurity, reports: loadAdminReports, chat: () => {}, interest: () => loadAdminInterest() })[name]();
}

function loadAdminOverviewTab() {
  const pane = document.getElementById("admin-pane-overview");
  const o = adminOverviewData;
  pane.innerHTML = adminOverviewHTML(o) + `<section class="panel-list"><h2>Needs your attention</h2>
    <div class="order-actions">
      <button type="button" class="${o.open_disputes ? "primary-button" : "outline-button"}" data-admin-tab="disputes">${o.open_disputes} open dispute(s)</button>
      <button type="button" class="${o.payouts_waiting ? "primary-button" : "outline-button"}" data-admin-tab="payouts">${o.payouts_waiting} payout(s) waiting</button>
    </div></section>`;
}

function loadAdminTradersTab() {
  const pane = document.getElementById("admin-pane-traders");
  if (!pane.dataset.ready) { pane.innerHTML = adminTradersHTML(); pane.dataset.ready = "1"; }
  loadAdminTraders();
}

async function loadAdminDisputes() {
  const pane = document.getElementById("admin-pane-disputes"), st = adminState.disputes;
  if (!pane.dataset.ready) {
    pane.innerHTML = `<section class="panel-list"><h2>Disputes</h2>${adminFilterBarHTML("disputes", st, [["open", "Open"], ["", "All"], ["released", "Seller paid"], ["refunded", "Buyer refunded"]], "Product, buyer, shop or order number")}<div id="admin-list-disputes"></div></section>`;
    pane.dataset.ready = "1";
  }
  const list = document.getElementById("admin-list-disputes");
  try {
    const d = await apiRequest(`/api/admin/disputes?status=${st.status}&q=${encodeURIComponent(st.q)}&page=${st.page}`);
    adminStaff = d.staff || [];
    list.innerHTML = (d.disputes.length ? d.disputes.map(disputeCardHTML).join("") : '<p class="muted">No disputes match.</p>') + adminPagerHTML("disputes", st.page, d.has_more);
  } catch (error) { list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

function reportCardHTML(r) {
  const open = r.status === "open";
  return `<article class="order-card">
    <div class="order-head"><h3>${escapeHTML(r.product_name)}</h3><span class="badge ${open ? "badge-pending" : "badge-paid"}">${open ? "Open" : r.resolution === "hide" ? "Hidden" : "Dismissed"}</span></div>
    <p class="order-meta"><strong>${escapeHTML(r.reason_label)}</strong> · ${r.report_count} report(s) in total<br>Shop: ${escapeHTML(r.store_name || r.trader_username)} · Reported ${escapeHTML(formatDate(r.created_at))}</p>
    ${r.details ? `<p>${escapeHTML(r.details)}</p>` : ""}
    ${open ? `<div class="order-actions"><button class="primary-button" type="button" data-report-action="hide" data-report-id="${r.id}">Hide the product</button>
      <button class="outline-button" type="button" data-report-action="dismiss" data-report-id="${r.id}">Dismiss</button></div>` : ""}
  </article>`;
}

async function loadAdminReports() {
  const pane = document.getElementById("admin-pane-reports"), st = adminState.reports;
  if (!pane.dataset.ready) {
    pane.innerHTML = `<section class="panel-list"><h2>Reported products</h2><div class="list-tools admin-filters"><select data-admin-filter="reports" aria-label="Filter"><option value="open">Open</option><option value="">All</option><option value="resolved">Hidden</option><option value="dismissed">Dismissed</option></select></div><div id="admin-list-reports"></div></section>`;
    pane.dataset.ready = "1";
  }
  const list = document.getElementById("admin-list-reports");
  try {
    const d = await apiRequest(`/api/admin/product-reports?status=${st.status}&page=${st.page}`);
    list.innerHTML = (d.reports.length ? d.reports.map(reportCardHTML).join("") : '<p class="muted">No reported products. 🎉</p>') + adminPagerHTML("reports", st.page, d.has_more);
  } catch (error) { list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

document.addEventListener("click", async event => {
  const b = event.target.closest && event.target.closest("[data-report-action]");
  if (!b) return;
  b.disabled = true;
  try { showToast((await apiRequest(`/api/admin/product-reports/${b.dataset.reportId}/resolve`, { method: "POST", body: JSON.stringify({ action: b.dataset.reportAction }) })).message); }
  catch (e) { showToast(e.message); }
  loadAdminReports();
});
document.addEventListener("change", async event => {
  const sel = event.target.dataset && event.target.dataset.assignDispute;
  if (!sel) return;
  try { showToast((await apiRequest(`/api/admin/disputes/${sel}/assign`, { method: "POST", body: JSON.stringify({ admin_id: event.target.value ? Number(event.target.value) : null }) })).message); }
  catch (e) { showToast(e.message); }
});

async function loadAdminPayouts() {
  const pane = document.getElementById("admin-pane-payouts"), st = adminState.payouts;
  if (!pane.dataset.ready) {
    pane.innerHTML = `<section class="panel-list"><h2>Payouts</h2><div class="order-actions"><button class="outline-button" type="button" id="payout-money-check">Money check</button></div><p class="muted" id="payout-money-result" role="status"></p>${adminFilterBarHTML("payouts", st, [["requested", "Waiting"], ["processing", "Sending"], ["", "All"], ["paid", "Paid"], ["rejected", "Declined"]], "Shop, account name or number, reference")}<div id="admin-list-payouts"></div></section>`;
    pane.dataset.ready = "1";
  }
  const check = document.getElementById("payout-money-check");
  if (check && !check.dataset.bound) {
    check.dataset.bound = "1";
    check.onclick = async () => {
      const out = document.getElementById("payout-money-result");
      try {
        const r = await apiRequest("/api/admin/payouts/reconcile");
        out.textContent = r.ok ? "All good: every trader's paid and waiting payouts are covered by their released sales." : r.problems.map(p => p.kind === "overdrawn" ? `${p.username}: paid or waiting ${p.paid_or_requested} but only ${p.released} released.` : `Payout #${p.payout_id} is marked paid without a reference.`).join(" ");
      } catch (error) { out.textContent = error.message; }
    };
  }
  const list = document.getElementById("admin-list-payouts");
  try {
    const d = await apiRequest(`/api/admin/payouts?status=${st.status}&q=${encodeURIComponent(st.q)}&page=${st.page}`);
    list.innerHTML = (d.payouts.length ? d.payouts.map(payoutRowHTML).join("") : '<p class="muted">No payout requests match.</p>') + adminPagerHTML("payouts", st.page, d.has_more);
  } catch (error) { list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

async function loadAdminSubs() {
  const pane = document.getElementById("admin-pane-subs"), st = adminState.subs;
  if (!pane.dataset.ready) {
    let plans = {};
    try { plans = (await apiRequest("/api/admin/subscription-plans")).plans; } catch (_) { /* prices just show the defaults */ }
    pane.innerHTML = adminSubscriptionPlansHTML(plans) + `<section class="panel-list"><h2>Trader subscriptions</h2><div id="admin-sub-counts" class="muted"></div>
      ${adminFilterBarHTML("subs", st, [["", "All"], ["trial", "Trial"], ["active", "Active"], ["expired", "Expired"], ["cancelled", "Cancelled"]], "Shop, username or email")}<div id="admin-list-subs"></div></section>`;
    pane.dataset.ready = "1";
  }
  const list = document.getElementById("admin-list-subs");
  try {
    const d = await apiRequest(`/api/admin/subscriptions?status=${st.status}&q=${encodeURIComponent(st.q)}&page=${st.page}`);
    document.getElementById("admin-sub-counts").textContent = Object.entries(d.counts).map(([k, v]) => `${k}: ${v}`).join(" · ");
    list.innerHTML = (d.subscriptions.length ? d.subscriptions.map(x => `<article class="order-card"><div class="order-head"><h3>${escapeHTML(x.store_name || x.username)}</h3><span class="badge ${x.status === "active" ? "badge-paid" : x.status === "trial" ? "badge-pending" : "badge-bad"}">${escapeHTML(x.status)}</span></div>
        <p class="order-meta">@${escapeHTML(x.username)} · ${escapeHTML(x.email)}<br>${x.plan ? escapeHTML(x.plan) + " plan" : "No plan"}${x.status === "trial" ? ` · trial ends ${escapeHTML(formatDate(x.trial_ends_at))}` : x.current_period_ends_at ? ` · paid until ${escapeHTML(formatDate(x.current_period_ends_at))}` : ""}${x.auto_renew ? " · auto-renews" : ""}</p></article>`).join("") : '<p class="muted">No subscriptions match.</p>') + adminPagerHTML("subs", st.page, d.has_more);
  } catch (error) { list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

async function loadAdminSecurity() {
  const pane = document.getElementById("admin-pane-security"), st = adminState.security;
  if (!pane.dataset.ready) {
    pane.innerHTML = adminMfaHTML() + `<section class="panel-list"><h2>Locked accounts</h2><div id="admin-locked"></div></section>
      <section class="panel-list"><h2>Security events</h2><div class="list-tools"><select data-admin-filter="security" aria-label="Filter"><option value="">Everything</option><option value="failures">Failures and warnings</option><option value="changes">Password and email changes</option></select></div><div id="admin-list-security"></div></section>`;
    pane.dataset.ready = "1";
  }
  const list = document.getElementById("admin-list-security");
  try {
    const d = await apiRequest(`/api/admin/security?kind=${st.kind}&page=${st.page}`);
    document.getElementById("admin-locked").innerHTML = d.locked.length ? d.locked.map(u => `<p class="security-log-row"><span>@${escapeHTML(u.username)} <small class="muted">${escapeHTML(u.email)} · until ${escapeHTML(formatDate(u.locked_until))}</small></span><button type="button" class="outline-button" data-admin-unlock="${u.id}">Unlock</button></p>`).join("") : '<p class="muted">No account is locked right now.</p>';
    list.innerHTML = (d.events.length ? d.events.map(e => `<p class="security-log-row"><span><strong>${escapeHTML(e.label)}</strong> <small class="muted">${e.username ? "@" + escapeHTML(e.username) : ""} · ${escapeHTML(e.device || "")} · ${escapeHTML(e.ip || "")}</small></span><small class="muted">${escapeHTML(formatDate(e.created_at))}</small></p>`).join("") : '<p class="muted">Nothing here yet.</p>') + adminPagerHTML("security", st.page, d.has_more);
  } catch (error) { list.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

const ADMIN_RELOAD = { reports: () => loadAdminReports(), disputes: () => loadAdminDisputes(), payouts: () => loadAdminPayouts(), subs: () => loadAdminSubs(), security: () => loadAdminSecurity() };
document.addEventListener("click", async event => {
  const t = event.target.closest && event.target.closest("[data-admin-tab],[data-admin-page],[data-admin-unlock]");
  if (!t) return;
  if (t.dataset.adminTab) { showAdminTab(t.dataset.adminTab); return; }
  if (t.dataset.adminPage) { const st = adminState[t.dataset.adminList]; st.page = Math.max(1, st.page + Number(t.dataset.adminPage)); (t.dataset.adminList === "traders" ? loadAdminTraders : ADMIN_RELOAD[t.dataset.adminList])(); return; }
  if (t.dataset.adminUnlock) {
    try { showToast((await apiRequest(`/api/admin/security/unlock/${t.dataset.adminUnlock}`, { method: "POST" })).message); } catch (e) { showToast(e.message); }
    loadAdminSecurity();
  }
});
let adminSearchTimer = 0;
document.addEventListener("input", event => {
  const list = event.target.dataset && event.target.dataset.adminQ;
  if (!list) return;
  adminState[list].q = event.target.value.trim(); adminState[list].page = 1;
  clearTimeout(adminSearchTimer); adminSearchTimer = setTimeout(ADMIN_RELOAD[list], 300);
});
document.addEventListener("change", event => {
  const list = event.target.dataset && event.target.dataset.adminFilter;
  if (!list) return;
  if (list === "security") adminState.security.kind = event.target.value; else adminState[list].status = event.target.value;
  adminState[list].page = 1;
  ADMIN_RELOAD[list]();
});

async function saveAdminSubscriptionPlan(plan) {
  const inputId = plan === "monthly" ? "admin-plan-monthly" : "admin-plan-yearly";
  const input = document.getElementById(inputId);
  const message = document.getElementById("admin-plan-message");
  const button = document.querySelector(`[data-admin-plan-save="${plan}"]`);
  const price = Number(input.value);

  if (!Number.isInteger(price) || price < 1 || price > 100000000) {
    message.textContent = "Enter a whole-number price from ₦1 to ₦100,000,000 (plans are priced in naira for now).";
    focusIfDesktop(input);
    return;
  }

  button.disabled = true;
  message.textContent = "Saving price and syncing with Paystack…";

  try {
    const result = await apiRequest("/api/admin/subscription-plans", {
      method: "PATCH",
      body: JSON.stringify({ plan, price_ngn: price })
    });

    input.value = result.price_ngn;
    message.textContent = `${plan === "monthly" ? "Monthly" : "Yearly"} price saved as ${formatPrice(result.price_ngn)}.`;
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

/** Decide a dispute. "release" pays the seller; "refund" sides with the buyer (you then refund them in Paystack). */
async function resolveDispute(id, decision) {
  const note = prompt(decision === "release" ? "Note for the buyer (optional):" : "Note for the buyer (optional). Remember to refund them in your Paystack dashboard:");
  if (note === null) return;                       // cancelled
  try {
    const result = await apiRequest(`/api/admin/disputes/${id}/resolve`, { method: "POST", body: JSON.stringify({ decision, note }) });
    showToast(result.message);
  } catch (error) {
    showToast(error.message);
  }
  renderAdmin();
}

async function markPayoutPaid(id) {
  const reference = prompt("Transfer reference (optional):");
  if (reference === null) return;
  try { showToast((await apiRequest(`/api/admin/payouts/${id}/paid`, { method: "POST", body: JSON.stringify({ reference }) })).message); }
  catch (error) { showToast(error.message); }
  renderAdmin();
}

async function rejectPayout(id) {
  const note = prompt("Why is this payout declined? (the trader will see it)");
  if (note === null) return;
  try { showToast((await apiRequest(`/api/admin/payouts/${id}/reject`, { method: "POST", body: JSON.stringify({ note }) })).message); }
  catch (error) { showToast(error.message); }
  renderAdmin();
}

async function startAdminMfa() {
  const passwordInput = document.getElementById("admin-mfa-password");
  const message = document.getElementById("admin-mfa-message");
  const enrollment = document.getElementById("admin-mfa-enrollment");
  const qrTarget = document.getElementById("admin-mfa-qr");
  const button = document.querySelector("[data-admin-mfa-start]");

  if (!passwordInput.value) {
    message.textContent = "Enter your password to continue.";
    focusIfDesktop(passwordInput);
    return;
  }

  button.disabled = true;
  message.textContent = "Preparing authenticator setup…";

  try {
    const result = await apiRequest("/api/admin/mfa/setup", {
      method: "POST",
      body: JSON.stringify({ password: passwordInput.value })
    });

    qrTarget.innerHTML = await makeQrSvg(result.provisioning_uri, true);
    enrollment.hidden = false;
    message.textContent = "Scan the QR code with your authenticator app.";
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}


async function confirmAdminMfa() {
  const codeInput = document.getElementById("admin-mfa-code");
  const message = document.getElementById("admin-mfa-message");
  const button = document.querySelector("[data-admin-mfa-confirm]");
  const code = codeInput.value.trim();

  if (!/^\d{6}$/.test(code)) {
    message.textContent = "Enter the six-digit code from your authenticator app.";
    focusIfDesktop(codeInput);
    return;
  }

  button.disabled = true;
  message.textContent = "Verifying code…";

  try {
    const result = await apiRequest("/api/admin/mfa/verify-setup", {
      method: "POST",
      body: JSON.stringify({ code })
    });

    message.textContent = result.message;
    document.getElementById("admin-mfa-enrollment").hidden = true;
    document.getElementById("admin-mfa-password").value = "";

    const startButton = document.querySelector("[data-admin-mfa-start]");
    startButton.disabled = true;
    startButton.textContent = "Authenticator enabled";
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function createAdminMfaRecoveryCodes() {
  const password = document.getElementById("admin-mfa-recovery-password").value;
  const code = document.getElementById("admin-mfa-recovery-totp").value.trim();
  const message = document.getElementById("admin-mfa-message");
  const list = document.getElementById("admin-mfa-recovery-list");
  const button = document.querySelector("[data-admin-mfa-recovery]");

  if (!password || !/^\d{6}$/.test(code)) {
    message.textContent = "Enter your password and current six-digit authenticator code.";
    return;
  }

  button.disabled = true;
  message.textContent = "Generating recovery codes…";

  try {
    const result = await apiRequest("/api/admin/mfa/recovery-codes", {
      method: "POST",
      body: JSON.stringify({ password, code })
    });

    list.textContent = result.recovery_codes.join("\n");
    list.hidden = false;
    document.getElementById("admin-mfa-recovery-password").value = "";
    document.getElementById("admin-mfa-recovery-totp").value = "";
    message.textContent = result.message;
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}