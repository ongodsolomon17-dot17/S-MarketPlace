"use strict";
/* ============================================================================
   wallet.js — a trader's money screens, and notifications for everyone.

   How a trader gets paid (see backend/escrow_service.py):
     buyer pays → the money is held in ESCROW → the buyer confirms delivery → it becomes AVAILABLE
     → the trader requests a payout → the admin sends it to the trader's bank account.
   ============================================================================ */

/** 0123456789 → ••••••6789 (we never show a full account number on screen). */
function maskAccount(number) {
  return "••••••" + String(number).slice(-4);
}

/* ----------------------------------------------------------------------------
   Earnings panel (trader screen)
   ---------------------------------------------------------------------------- */
const PAYOUT_LABEL = { requested: "Waiting to be sent", processing: "Being sent", paid: "Sent", rejected: "Declined" };
let currentFinanceEarnings = null;
let selectedFinanceBalance = "in_escrow";
let financeBalancesHidden = false;

const FINANCE_BALANCE_CATEGORIES = {
  in_escrow: { label: "In escrow", hint: "Paid by buyers and held until delivery is confirmed." },
  disputed: { label: "On hold", hint: "Held while a buyer report is being reviewed." },
  paid_out: { label: "Paid out", hint: "Successfully sent to your bank account." }
};

function renderFinanceBalanceSelection() {
  const earnings = currentFinanceEarnings;
  if (!earnings) return;
  const category = FINANCE_BALANCE_CATEGORIES[selectedFinanceBalance] || FINANCE_BALANCE_CATEGORIES.in_escrow;
  document.getElementById("finance-available-amount").textContent = financeBalancesHidden ? "••••••••" : formatPrice(earnings.available);
  document.getElementById("finance-selected-label").textContent = category.label;
  document.getElementById("finance-selected-amount").textContent = financeBalancesHidden ? "••••••••" : formatPrice(earnings[selectedFinanceBalance]);
  document.querySelectorAll("[data-finance-category]").forEach(button => {
    const selected = button.dataset.financeCategory === selectedFinanceBalance;
    button.setAttribute("aria-pressed", String(selected));
    button.classList.toggle("is-selected", selected);
  });
  const toggle = document.querySelector("[data-toggle-balance]");
  if (toggle) {
    toggle.setAttribute("aria-pressed", String(financeBalancesHidden));
    toggle.setAttribute("aria-label", financeBalancesHidden ? "Show balance amounts" : "Hide balance amounts");
    toggle.title = financeBalancesHidden ? "Show balance amounts" : "Hide balance amounts";
    toggle.querySelector("span").textContent = financeBalancesHidden ? "◉̸" : "◉";
  }
}

function selectFinanceBalance(category) {
  if (!FINANCE_BALANCE_CATEGORIES[category]) return;
  selectedFinanceBalance = category;
  renderFinanceBalanceSelection();
  const detail = document.getElementById("finance-selected-hint");
  if (detail) detail.textContent = FINANCE_BALANCE_CATEGORIES[category].hint;
}

function toggleFinanceBalanceVisibility() {
  financeBalancesHidden = !financeBalancesHidden;
  renderFinanceBalanceSelection();
  if (currentFinanceEarnings) renderWeeklySalesChart(currentFinanceEarnings.weekly_sales);
}

function compactNaira(amount) { return compactMoney(amount); }     // name kept for older callers; uses the member's own currency

function renderWeeklySalesChart(days, rangeLabel = "") {
  const chart = document.getElementById("finance-weekly-chart");
  const summary = document.getElementById("finance-weekly-summary");
  if (!chart || !summary) return;
  if (!Array.isArray(days) || days.length === 0) {
    chart.innerHTML = '<p class="muted">Weekly sales data is not available yet.</p>';
    summary.textContent = "";
    return;
  }

  const values = days.map(day => Math.max(0, Number(day.amount) || 0));
  const total = values.reduce((sum, value) => sum + value, 0);
  const orderCount = days.reduce((sum, day) => sum + (Number(day.orders) || 0), 0);
  if (financeBalancesHidden) {
    summary.innerHTML = '<strong>••••••••</strong><span>Weekly sales amounts are hidden</span>';
    chart.innerHTML = '<p class="finance-chart-private">Turn balance visibility back on to view the weekly sales chart.</p>';
    chart.setAttribute("aria-label", "Weekly sales chart is hidden while balance amounts are concealed.");
    return;
  }
  summary.innerHTML = `<strong>${formatPrice(total)}</strong><span>${rangeLabel ? `${escapeHTML(rangeLabel)} · ` : ""}from ${orderCount} paid ${orderCount === 1 ? "order" : "orders"}</span>`;

  const width = 760, height = 270, left = 72, right = 16, top = 18, bottom = 44;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const largest = Math.max(...values, 0);
  const rawStep = largest > 0 ? largest / 4 : 1;
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const step = Math.max(1, Math.ceil(rawStep / magnitude) * magnitude);
  const ceiling = step * 4;
  const slot = plotWidth / days.length;
  const barWidth = Math.min(46, slot * 0.54);
  const guides = Array.from({ length: 5 }, (_, index) => {
    const value = ceiling - step * index;
    const y = top + (plotHeight * index / 4);
    return `<g class="finance-chart-gridline"><line x1="${left}" y1="${y}" x2="${width - right}" y2="${y}"/><text x="${left - 12}" y="${y + 4}" text-anchor="end">${compactNaira(value)}</text></g>`;
  }).join("");
  const bars = days.map((day, index) => {
    const amount = values[index];
    const barHeight = amount > 0 ? Math.max(3, (amount / ceiling) * plotHeight) : 0;
    const x = left + slot * index + (slot - barWidth) / 2;
    const y = top + plotHeight - barHeight;
    const label = escapeHTML(day.label || "");
    const date = escapeHTML(day.date || "");
    return `<g class="finance-chart-bar"><title>${label} ${date}: ${escapeHTML(formatPrice(amount))} from ${Number(day.orders) || 0} paid ${(Number(day.orders) || 0) === 1 ? "order" : "orders"}</title><rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" rx="${Math.min(12, barWidth / 3)}"/><text x="${x + barWidth / 2}" y="${height - 13}" text-anchor="middle">${label}</text></g>`;
  }).join("");
  chart.innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet" focusable="false" aria-hidden="true"><defs><linearGradient id="finance-bar-gradient" x1="0" x2="0" y1="0" y2="1"><stop offset="0%"/><stop offset="100%"/></linearGradient></defs>${guides}<line class="finance-chart-baseline" x1="${left}" y1="${top + plotHeight}" x2="${width - right}" y2="${top + plotHeight}"/>${bars}</svg>`;
  chart.setAttribute("aria-label", `Sales this week total ${formatPrice(total)} from ${orderCount} paid orders.`);
}

async function loadEarnings() {
  try {
    const earnings = await apiRequest("/api/trader/earnings");
    currentFinanceEarnings = earnings;
    renderFinanceBalanceSelection();
    const selectedHint = document.getElementById("finance-selected-hint");
    if (selectedHint) selectedHint.textContent = FINANCE_BALANCE_CATEGORIES[selectedFinanceBalance].hint;
    loadWeeklyChart(earnings.weekly_sales);

    // One short sentence about what to do next.
    let note;
    if (earnings.requested > 0) note = `A payout of ${formatPrice(earnings.requested)} is waiting to be sent to your bank account.`;
    else if (!earnings.has_account) note = "Add your bank details in Settings → Payout account so you can get paid.";
    else if (earnings.available < earnings.min_payout) note = `You can request a payout once you have at least ${formatPrice(earnings.min_payout)} available.`;
    else note = "You can request from 40% up to 100% of your available balance.";
    if (earnings.commission_percent > 0) note += ` STECH MART keeps ${earnings.commission_percent}% of each sale; the amounts above are what you receive.`;
    document.getElementById("earnings-note").textContent = note;

    document.getElementById("earnings-actions").innerHTML =
      `<button class="primary-button" type="button" data-request-payout ${earnings.can_request ? "" : "disabled"}>Request payout</button>` +
      '<button class="outline-button" type="button" data-page-link="settings">Payout account</button>';

    document.getElementById("payout-history").innerHTML = earnings.payouts.length
      ? '<h3 class="mini-title">Recent payouts</h3>' + earnings.payouts.map(payout => `
          <div class="payout-row"><span>${formatPrice(payout.amount)} · ${escapeHTML(formatDate(payout.created_at))}${payout.reference ? ` · ref ${escapeHTML(payout.reference)}` : ""}</span>
            <span class="badge ${payout.status === "paid" ? "badge-paid" : payout.status === "rejected" ? "badge-bad" : "badge-pending"}">${PAYOUT_LABEL[payout.status]}</span></div>`).join("")
      : '<p class="muted finance-empty-payouts">No payout activity yet. Completed payouts will appear here.</p>';
  } catch (error) {
    document.getElementById("finance-weekly-chart").innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
    document.getElementById("earnings-note").textContent = error.message;
  }
}

async function loadFinanceNotifications() {
  const list = document.getElementById("finance-notifications-list");
  const badge = document.getElementById("finance-notif-badge");
  if (!list || !badge || !currentUser || currentUser.role !== "trader") return;
  try {
    const { notifications, unread } = await apiRequest("/api/notifications");
    badge.textContent = unread > 99 ? "99+" : String(unread);
    badge.hidden = unread === 0;
    list.innerHTML = notifications.length
      ? notifications.slice(0, 3).map(note => `
          <details class="finance-notice ${note.is_read ? "" : "is-unread"}">
            <summary><span class="finance-notice-copy"><strong>${escapeHTML(note.title)}</strong><small>${escapeHTML(formatDate(note.created_at))}</small></span>${note.is_read ? "" : '<span class="finance-notice-new">New</span>'}</summary>
            <p>${escapeHTML(note.body || "")}</p>
          </details>`).join("")
      : '<p class="muted finance-notifications-empty">No finance updates yet. Order and payout updates will appear here.</p>';
  } catch (error) {
    list.innerHTML = `<p class="muted finance-notifications-empty">${escapeHTML(error.message)}</p>`;
  }
}

/** Ask for the whole available balance to be sent to the saved bank account. */
/* ----------------------------------------------------------------------------
   Payout account (inside Settings, for traders)
   ---------------------------------------------------------------------------- */
function payoutFormHTML() {
  return `
    <form id="payout-form" class="panel-form">
      <h3>Payout account</h3>
      <p class="muted" id="payout-intro">This is where your money is sent. We check the account name with your bank before saving.</p>
      <p class="muted" id="payout-current">Loading…</p>
      <label for="payout-bank">Bank</label>
      <select id="payout-bank" required><option value="">Loading banks…</option></select>
      <label for="payout-number" id="payout-number-label">Account number</label>
      <input id="payout-number" inputmode="numeric" pattern="[0-9]{6,20}" maxlength="20" required>
      <div id="payout-name-wrap" hidden><label for="payout-name">Account name (exactly as your bank shows it)</label><input id="payout-name" maxlength="120" autocomplete="off"></div>
      <button class="ghost-button" type="button" id="payout-verify">Verify account</button>
      <div class="payout-check" id="payout-check" hidden aria-live="polite"></div>
      <button class="primary-button" type="submit" id="payout-save" disabled>Save account</button>
      <p class="form-feedback" id="payout-feedback" role="status"></p>
    </form>`;
}

/** Fill the bank list and show the account already saved (called after Settings is drawn for a trader). */
async function initPayoutAccountForm() {
  const pform = document.getElementById("payout-form");
  pform.addEventListener("submit", savePayoutAccount);
  document.getElementById("payout-verify").addEventListener("click", verifyPayoutAccount);
  pform.addEventListener("input", resetPayoutCheck);            // any edit means the shown details are no longer the ones typed
  pform.addEventListener("change", resetPayoutCheck);
  const select = document.getElementById("payout-bank");
  const current = document.getElementById("payout-current");
  try {
    const [{ banks, digits_min, digits_max, verifies_name }, { account }] = await Promise.all([apiRequest("/api/banks"), apiRequest("/api/trader/payout-account")]);
    const number = document.getElementById("payout-number"), digits = digits_min === digits_max ? `${digits_min}` : `${digits_min} to ${digits_max}`;
    number.maxLength = digits_max; number.pattern = `[0-9]{${digits_min},${digits_max}}`;
    document.getElementById("payout-number-label").textContent = `Account number (${digits} digits)`;
    document.getElementById("payout-name-wrap").hidden = Boolean(verifies_name);
    document.getElementById("payout-intro").textContent = verifies_name ? "This is where your money is sent. We check the account name with your bank before saving." : "This is where your money is sent. In your country we cannot check the name automatically, so type it exactly as your bank shows it. The admins will double-check before paying.";
    select.innerHTML = '<option value="">Choose your bank…</option>' + banks.map(bank => `<option value="${escapeHTML(bank.code)}">${escapeHTML(bank.name)}</option>`).join("");
    current.textContent = account
      ? `Saved: ${account.account_name} · ${account.bank_name} · ${maskAccount(account.account_number)}${account.name_verified === false ? " (name not checked automatically)" : ""}`
      : "No bank account saved yet.";
  } catch (error) {
    select.innerHTML = '<option value="">Banks unavailable</option>';
    document.getElementById("payout-form").querySelectorAll("input,select,button").forEach(el => { el.disabled = true; });
    current.textContent = error.message;
  }
}

function resetPayoutCheck(event) {
  if (event && event.target && event.target.id === "payout-confirm") return;   // ticking the confirm box is not an edit
  const box = document.getElementById("payout-check"); if (!box) return;
  box.hidden = true; box.innerHTML = ""; delete box.dataset.ok;
  const save = document.getElementById("payout-save"); if (save) save.disabled = true;
}

/** Show the account the bank finds, so the trader can confirm it is theirs (or edit) before Save unlocks. */
async function verifyPayoutAccount() {
  const feedback = document.getElementById("payout-feedback"), box = document.getElementById("payout-check");
  const bank = document.getElementById("payout-bank"), number = document.getElementById("payout-number").value.trim();
  if (!bank.value || !number) { feedback.textContent = "Choose your bank and type the account number first."; return; }
  const button = document.getElementById("payout-verify"); button.disabled = true; feedback.textContent = "Checking with your bank…";
  try {
    const payload = { bank_code: bank.value, account_number: number };
    if (!document.getElementById("payout-name-wrap").hidden) payload.account_name = document.getElementById("payout-name").value.trim();
    const r = await apiRequest("/api/trader/payout-account/verify", { method: "POST", body: JSON.stringify(payload) });
    feedback.textContent = "";
    const warn = r.name_match === false ? '<p class="payout-warn">This name does not look like yours. Payouts should go to an account in your own name. Edit the details above if this is a mistake.</p>' : "";
    const manual = r.name_verified ? "" : '<p class="muted">We cannot check names automatically in your country, so this is what you typed.</p>';
    box.innerHTML = `<div class="payout-check-card"><small>Account found</small><strong>${escapeHTML(r.account_name)}</strong><span>${escapeHTML(r.bank_name)} · ${escapeHTML(maskAccount(r.account_number))}</span></div>${warn}${manual}<label class="payout-confirm"><input type="checkbox" id="payout-confirm"> Yes, this is my account</label>`;
    box.hidden = false; box.dataset.ok = "1";
    document.getElementById("payout-confirm").addEventListener("change", e => { document.getElementById("payout-save").disabled = !e.target.checked; e.stopPropagation(); });
  } catch (error) {
    resetPayoutCheck(); feedback.textContent = error.message;
  } finally { button.disabled = false; }
}

async function savePayoutAccount(event) {
  event.preventDefault();
  if (!document.getElementById("payout-check")?.dataset.ok || !document.getElementById("payout-confirm")?.checked) { document.getElementById("payout-feedback").textContent = "Tap Verify account and confirm it is yours first."; return; }
  const form = event.currentTarget;
  const feedback = document.getElementById("payout-feedback");
  const sure = await confirmDanger({ title: "Change your payout account?", message: "Your payouts will be sent to this bank account. Only continue if the details are yours and correct." });
  if (!sure) return;
  const pin = await requirePin("Enter your PIN to change your payout account.", true);
  if (pin === null) return;
  feedback.textContent = "Checking the account with your bank…";
  try {
    const payload = { bank_code: document.getElementById("payout-bank").value, account_number: document.getElementById("payout-number").value.trim() };
    if (!document.getElementById("payout-name-wrap").hidden) payload.account_name = document.getElementById("payout-name").value.trim();
    if (pin) payload.pin = pin;
    const result = await apiRequest("/api/trader/payout-account", { method: "POST", body: JSON.stringify(payload) });
    feedback.textContent = result.message;
    document.getElementById("payout-current").textContent = `Saved: ${result.account.account_name} · ${result.account.bank_name} · ${maskAccount(result.account.account_number)}${result.account.name_verified === false ? " (name not checked automatically)" : ""}`;
    form.reset(); resetPayoutCheck();
    document.getElementById("payout-bank").value = result.account.bank_code;
    showToast("Payout account saved.");
  } catch (error) {
    feedback.textContent = error.message;
  }
}

/* ----------------------------------------------------------------------------
   Notifications (traders see them on their screen, buyers on the Alerts tab: see buyer.js)
   ---------------------------------------------------------------------------- */
/** Draw the latest notifications into `target`. The panel stays hidden when there is nothing to show. */
async function loadNotifications(target, limit = 5) {
  try {
    const { notifications, unread } = await apiRequest("/api/notifications");
    target.hidden = notifications.length === 0;
    const badge = target.querySelector(".notif-badge");
    if (badge) { badge.textContent = unread; badge.hidden = unread === 0; }
    const expandable = Boolean(target.closest && target.closest(".trader-management-page"));   // trader screens: tap a row to read it
    const list = notifications.slice(0, limit).map(note => expandable ? `
      <details class="notice ${note.is_read ? "" : "is-new"}">
        <summary>${note.is_read ? "" : '<span class="unread-dot" aria-hidden="true"></span>'}<span class="notice-copy"><strong>${escapeHTML(note.title)}</strong></span></summary>
        <p>${escapeHTML(note.body)}</p>
        <small class="notice-date">${escapeHTML(formatDate(note.created_at))}</small>
      </details>` : `
      <article class="notice ${note.is_read ? "" : "is-new"}">
        <strong>${escapeHTML(note.title)}</strong>
        <p>${escapeHTML(note.body)}</p>
        <small>${escapeHTML(formatDate(note.created_at))}</small>
      </article>`).join("");
    const holder = target.querySelector("[data-notification-list]") || target;
    holder.innerHTML = (unread ? '<button class="text-button" type="button" data-mark-notifications-read>Mark all as read</button>' : "") + list;
  } catch (error) {
    target.hidden = true;
  }
}

async function markNotificationsRead() {
  try { await apiRequest("/api/notifications/read", { method: "POST", body: JSON.stringify({}) }); } catch (_) { /* not important */ }
  refreshNotifications();
}

/** Reload whichever notification panel belongs to the signed-in user. */
function refreshNotifications() {
  if (!currentUser) return;
  if (currentUser.role === "trader") {
    loadNotifications(document.getElementById("notifications-panel"), 30);
    loadFinanceNotifications();
  }
  else refreshNotificationBadge().then(() => { if (activePage === "notifications") loadNotificationsPage(); });
}
