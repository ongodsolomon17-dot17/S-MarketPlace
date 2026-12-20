"use strict";
/* ============================================================================
   extras.js (v9.3) — CSV downloads, shop statistics, bulk product tools, saved addresses,
   notification settings, back-in-stock alerts and product reports.
   ============================================================================ */

/* ---------------------------------------------------------------- CSV download (needs the login header, so it is fetched, not linked) */
async function downloadCSV(path, filename) {
  const token = localStorage.getItem(TOKEN_KEY);
  const base = String(window.SMP_API_BASE_URL || "").replace(/\/$/, "");
  const response = await fetch(`${base}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!response.ok) throw new Error("The file could not be created. Please try again.");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url; link.download = filename; document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
const EXPORTS = { "trader-orders": ["/api/trader/orders/export.csv", "stech-mart-orders.csv"], payouts: ["/api/trader/payouts/export.csv", "stech-mart-payouts.csv"], "buyer-orders": ["/api/orders/export.csv", "my-stech-mart-orders.csv"] };

document.addEventListener("click", async event => {
  const button = event.target.closest?.("[data-export]");
  if (!button) return;
  const [path, name] = EXPORTS[button.dataset.export] || [];
  if (!path) return;
  button.disabled = true;
  try { await downloadCSV(path, name); } catch (error) { showToast(error.message); } finally { button.disabled = false; }
});

/* ---------------------------------------------------------------- shop statistics */
let statsDays = 30;
async function loadShopStats() {
  const body = document.getElementById("shop-stats-body");
  if (!body || !currentUser || currentUser.role !== "trader") return;
  try {
    const d = await apiRequest(`/api/trader/stats?days=${statsDays}`);
    const max = Math.max(1, ...d.daily.map(x => x.revenue));
    const bars = d.daily.map(x => `<span class="stat-bar" title="${escapeHTML(x.day)}: ${escapeHTML(formatPrice(x.revenue))}" style="height:${Math.max(2, Math.round((x.revenue / max) * 100))}%"></span>`).join("");
    body.innerHTML = `<p class="stats-total"><strong>${formatPrice(d.total)}</strong> <span class="muted">sold in the last ${d.days} days</span></p>
      <div class="stat-bars" role="img" aria-label="Sales per day">${bars}</div>
      ${d.top.length ? `<ol class="stats-top">${d.top.map(t => `<li><span>${escapeHTML(t.name)}</span><span>${t.sold} sold · ${formatPrice(t.revenue)}</span></li>`).join("")}</ol>` : '<p class="muted">No sales in this period yet.</p>'}`;
  } catch (error) { body.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}
document.addEventListener("click", event => {
  const b = event.target.closest?.("[data-stats-days]");
  if (!b) return;
  statsDays = Number(b.dataset.statsDays);
  document.querySelectorAll("[data-stats-days]").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
  loadShopStats();
});
const _loadTraderManagement = window.loadTraderManagement;
window.loadTraderManagement = async function () { const r = _loadTraderManagement.apply(this, arguments); loadShopStats(); return r; };

/* ---------------------------------------------------------------- bulk product tools */
window.bulkSelected = new Set();
window.refreshBulkBar = function () {
  const bar = document.getElementById("bulk-bar");
  if (!bar) return;
  bar.hidden = window.bulkSelected.size === 0;
  document.getElementById("bulk-count").textContent = window.bulkSelected.size;
};
document.addEventListener("change", event => {
  const box = event.target.closest?.("[data-bulk-select]");
  if (box) { const id = Number(box.dataset.bulkSelect); if (box.checked) window.bulkSelected.add(id); else window.bulkSelected.delete(id); window.refreshBulkBar(); return; }
  if (event.target.id === "bulk-select-all") {
    document.querySelectorAll("[data-bulk-select]").forEach(b => { b.checked = event.target.checked; const id = Number(b.dataset.bulkSelect); if (b.checked) window.bulkSelected.add(id); else window.bulkSelected.delete(id); });
    window.refreshBulkBar();
  }
});
document.addEventListener("click", async event => {
  const b = event.target.closest?.("[data-bulk]");
  if (!b) return;
  const action = b.dataset.bulk;
  if (action === "clear") { window.bulkSelected.clear(); document.querySelectorAll("[data-bulk-select]").forEach(x => { x.checked = false; }); const all = document.getElementById("bulk-select-all"); if (all) all.checked = false; window.refreshBulkBar(); return; }
  let value;
  if (action === "weight") {
    value = await askText({ title: "Set shipping weight for the selected products", message: "Weight of one unit, in kilograms (for example 2.5). Used for dynamic delivery pricing.", label: "Weight (kg)", inputmode: "decimal", maxlength: 8, button: "Apply" });
    if (value === null || value === undefined) return;
  }
  if (action === "restock" || action === "price") {
    value = await askText({ title: action === "restock" ? "Set stock for the selected products" : "Set a new price for the selected products", message: action === "restock" ? "Every selected product will get exactly this many items in stock." : "Products whose old crossed-out price would no longer be higher are skipped.", label: action === "restock" ? "Stock" : `Price (${currencySymbol()})`, inputmode: "numeric", maxlength: 12, button: "Apply" });
    if (value === null || value === undefined) return;
  }
  try {
    const result = await apiRequest("/api/trader/products/bulk", { method: "POST", body: JSON.stringify({ action, ids: [...window.bulkSelected], value }) });
    showToast(result.message + (result.skipped ? ` ${result.skipped} skipped.` : ""));
    window.bulkSelected.clear();
    loadOwnedProducts(); loadHome();
  } catch (error) { showToast(error.message); }
});

/* ---------------------------------------------------------------- back-in-stock + report a product */
document.addEventListener("click", async event => {
  const notify = event.target.closest?.("[data-notify-me]");
  if (notify) {
    if (!currentUser) { openAuth("login"); return; }
    try { showToast((await apiRequest(`/api/products/${notify.dataset.notifyMe}/notify-me`, { method: "POST", body: "{}" })).message); notify.disabled = true; } catch (e) { showToast(e.message); }
    return;
  }
  const report = event.target.closest?.("[data-report-product]");
  if (!report) return;
  if (!currentUser) { openAuth("login"); return; }
  const html = `<h2 id="ui-modal-title">Report this product</h2>
    <label class="payout-label" for="report-reason">What is wrong?</label>
    <select id="report-reason" class="ask-text-input"><option value="fake">Looks fake or a scam</option><option value="illegal">Prohibited item</option><option value="misleading">Misleading price or photos</option><option value="other">Something else</option></select>
    <label class="payout-label" for="report-details">Details (optional)</label>
    <textarea id="report-details" class="ask-text-input" maxlength="500" rows="3"></textarea>
    <p class="ui-error" role="alert"></p>
    <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Send report</button></div>`;
  const data = await uiDialog(html, () => ({ reason: document.getElementById("report-reason").value, details: document.getElementById("report-details").value.trim() }));
  if (!data) return;
  try { showToast((await apiRequest(`/api/products/${report.dataset.reportProduct}/report`, { method: "POST", body: JSON.stringify(data) })).message); } catch (e) { showToast(e.message); }
});

/* ---------------------------------------------------------------- saved addresses at checkout */
const _openCheckout = window.openCheckout;
window.openCheckout = async function () {
  await _openCheckout.apply(this, arguments);
  const form = document.getElementById("checkout-form");
  if (!form || document.getElementById("checkout-overlay").hidden) return;
  let box = document.getElementById("saved-address-box");
  if (!box) { box = document.createElement("div"); box.id = "saved-address-box"; form.prepend(box); }
  let list = [];
  try { list = (await apiRequest("/api/account/addresses")).addresses; } catch (_) { /* optional */ }
  window.savedAddresses = list;
  const fill = a => { [["ship-name", a.name], ["ship-phone", a.phone], ["ship-address", a.address], ["ship-city", a.city], ["ship-state", a.state]].forEach(([id, v]) => { document.getElementById(id).value = v; }); if (window.setCheckoutGeo) window.setCheckoutGeo(a); };
  box.innerHTML = (list.length ? `<label for="saved-address-pick">Saved addresses</label><select id="saved-address-pick"><option value="">Use a new address</option>${list.map(a => `<option value="${a.id}" ${a.is_default ? "selected" : ""}>${escapeHTML(a.label || a.address)}${a.is_default ? " (default)" : ""}</option>`).join("")}</select>` : "")
    + `<label class="check-row"><input type="checkbox" id="save-address-check"> Save this address for next time</label>`;
  const def = list.find(a => a.is_default);
  if (def) fill(def);
  const pick = document.getElementById("saved-address-pick");
  if (pick) pick.addEventListener("change", () => { const a = list.find(x => String(x.id) === pick.value); if (a) fill(a); });
};
document.addEventListener("change", async event => {
  if (event.target.id !== "save-address-check" || !event.target.checked) return;
  const v = id => document.getElementById(id).value.trim();
  try {
    await apiRequest("/api/account/addresses", { method: "POST", body: JSON.stringify({ label: v("ship-address").slice(0, 30), name: v("ship-name"), phone: v("ship-phone"), address: v("ship-address"), city: v("ship-city"), state: v("ship-state") }) });
    showToast("Address saved.");
  } catch (error) { showToast(error.message); event.target.checked = false; }
});

/* ---------------------------------------------------------------- settings: notifications + saved addresses */
const _renderSettings = window.renderSettings;
window.renderSettings = function () {
  _renderSettings.apply(this, arguments);
  const target = document.getElementById("settings-content");
  if (!currentUser || !target) return;
  const holder = document.createElement("div");
  holder.innerHTML = `<section class="panel-form" id="notify-settings"><h3>Notifications</h3><div class="fold-body"><p class="muted">Loading…</p></div></section>
    ${currentUser.role === "trader" ? '<section class="panel-form" id="delivery-mode-settings"><h3>Delivery pricing</h3><div class="fold-body"><p class="muted">Loading…</p></div></section><section class="panel-form" id="sponsor-settings"><h3>Cover part of delivery</h3><div class="fold-body"><p class="muted">Loading…</p></div></section><section class="panel-form" id="pickup-settings"><h3>Collection address</h3><div class="fold-body"><p class="muted">Loading…</p></div></section>' : ""}
    ${currentUser.role === "trader" ? '<section class="panel-form" id="links-settings"><h3>Social and business links</h3><div class="fold-body"><p class="muted">Loading…</p></div></section>' : ""}
    <section class="panel-form" id="address-settings"><h3>Saved addresses</h3><div class="fold-body"><p class="muted">Loading…</p></div></section>`;
  target.append(...holder.children);
  loadNotifySettings(); loadAddressSettings(); if (currentUser.role === "trader") { loadPickupSettings(); loadDeliveryMode(); loadSponsorship(); loadLinksSettings(); }
};
async function loadNotifySettings() {
  const box = document.getElementById("notify-settings");
  if (!box) return;
  try {
    const s = await apiRequest("/api/account/notification-settings");
    box.querySelector(".fold-body").innerHTML = `
      <label class="check-row"><input type="checkbox" data-notify-key="email_updates" ${s.email_updates ? "checked" : ""}> Email me reminders (subscription and account news). Security emails are always sent.</label>
      <label class="check-row"><input type="checkbox" data-notify-key="stock_alerts" ${s.stock_alerts ? "checked" : ""}> Stock alerts (low stock for traders, back in stock for shoppers)</label>
      <label class="check-row"><input type="checkbox" data-notify-key="price_alerts" ${s.price_alerts === false ? "" : "checked"}> Price-drop alerts for products I liked</label>`;
  } catch (e) { box.querySelector(".fold-body").innerHTML = `<p class="muted">${escapeHTML(e.message)}</p>`; }
}
document.addEventListener("change", async event => {
  const key = event.target.dataset && event.target.dataset.notifyKey;
  if (!key) return;
  try { await apiRequest("/api/account/notification-settings", { method: "PUT", body: JSON.stringify({ [key]: event.target.checked }) }); showToast("Saved."); }
  catch (e) { showToast(e.message); event.target.checked = !event.target.checked; }
});
async function loadAddressSettings() {
  const box = document.getElementById("address-settings");
  if (!box) return;
  try {
    const { addresses } = await apiRequest("/api/account/addresses");
    window.savedAddressList = addresses;
    box.querySelector(".fold-body").innerHTML = `` + (addresses.length ? addresses.map(a => `<div class="saved-address"><span>${a.label ? `<strong>${escapeHTML(a.label)}</strong> · ` : ""}${escapeHTML(a.name)}, ${escapeHTML(a.address)}, ${escapeHTML(a.city)}, ${escapeHTML(a.state)}${a.is_default ? " <strong>(default)</strong>" : ""}<br><small class="muted">${a.latitude != null ? "📍 Exact location saved" : "No map location yet"}</small></span>
      <span><button type="button" class="text-button" data-address-edit="${a.id}">${a.latitude != null ? "Adjust" : "Pin on map"}</button>${a.is_default ? "" : `<button type="button" class="text-button" data-address-default="${a.id}">Make default</button>`}<button type="button" class="text-button" data-address-delete="${a.id}">Remove</button></span></div>`).join("") : '<p class="muted">No saved addresses yet.</p>')
      + '<button type="button" class="outline-button" data-address-add>+ Add an address</button>';
  } catch (e) { box.querySelector(".fold-body").innerHTML = `<p class="muted">${escapeHTML(e.message)}</p>`; }
}
document.addEventListener("click", async event => {
  const del = event.target.closest?.("[data-address-delete]"), def = event.target.closest?.("[data-address-default]");
  if (!del && !def) return;
  try {
    if (del) await apiRequest(`/api/account/addresses/${del.dataset.addressDelete}`, { method: "DELETE" });
    else await apiRequest(`/api/account/addresses/${def.dataset.addressDefault}/default`, { method: "POST", body: "{}" });
    loadAddressSettings();
  } catch (e) { showToast(e.message); }
});

/* address add / adjust with the location picker */
document.addEventListener("click", async event => {
  const add = event.target.closest?.("[data-address-add]"), edit = event.target.closest?.("[data-address-edit]");
  if (!add && !edit) return;
  const current = edit ? (window.savedAddressList || []).find(a => String(a.id) === edit.dataset.addressEdit) : null;
  const picked = await pickLocation({ title: current ? "Adjust address" : "Add an address", initial: current || {}, withContact: true, withLabel: true,
    contactLabels: { name: "Receiver's name", phone: "Receiver's phone" }, button: "Save address" });
  if (!picked) return;
  try {
    const body = JSON.stringify({ label: picked.label, name: picked.name, phone: picked.phone, address: picked.address, area: picked.area, city: picked.city, state: picked.state,
      landmark: picked.landmark, country: picked.country, latitude: picked.latitude, longitude: picked.longitude, place_id: picked.place_id, geo_source: picked.geo_source });
    await apiRequest(current ? `/api/account/addresses/${current.id}` : "/api/account/addresses", { method: current ? "PUT" : "POST", body });
    showToast("Address saved.");
    loadAddressSettings();
  } catch (error) { showToast(error.message); }
});

/* trader collection address */
async function loadPickupSettings() {
  const box = document.getElementById("pickup-settings");
  if (!box) return;
  try {
    const { pickup } = await apiRequest("/api/trader/pickup-address");
    window.traderPickup = pickup;
    box.querySelector(".fold-body").innerHTML = `<p class="muted">Where a courier collects your parcels. Needed for delivery pricing by distance.</p>` + (pickup
      ? `<div class="saved-address"><span>${escapeHTML(pickup.address)}${pickup.area ? ", " + escapeHTML(pickup.area) : ""}, ${escapeHTML(pickup.city)}, ${escapeHTML(pickup.state)}<br><small class="muted">📍 Exact location saved · Contact ${escapeHTML(pickup.contact_name)} ${escapeHTML(pickup.contact_phone)}</small></span></div>`
      : '<p class="muted">Not set yet.</p>') + `<button type="button" class="outline-button" data-pickup-edit>${pickup ? "Change collection address" : "Set collection address"}</button>`;
  } catch (e) { box.querySelector(".fold-body").innerHTML = `<p class="muted">${escapeHTML(e.message)}</p>`; }
}
document.addEventListener("click", async event => {
  if (!event.target.closest?.("[data-pickup-edit]")) return;
  const p = window.traderPickup || {};
  const picked = await pickLocation({ title: "Collection address", initial: p, withContact: true, withNotes: true,
    contactLabels: { name: "Contact person at the shop", phone: "Contact phone" }, button: "Save collection address" });
  if (!picked) return;
  try {
    await apiRequest("/api/trader/pickup-address", { method: "PUT", body: JSON.stringify({ contact_name: picked.name, contact_phone: picked.phone, address: picked.address, area: picked.area, city: picked.city, state: picked.state,
      landmark: picked.landmark, country: picked.country, latitude: picked.latitude, longitude: picked.longitude, place_id: picked.place_id, geo_source: picked.geo_source, pickup_notes: picked.pickup_notes }) });
    showToast("Collection address saved.");
    loadPickupSettings();
  } catch (error) { showToast(error.message); }
});


/* flat vs dynamic delivery (trader chooses) */
async function loadDeliveryMode() {
  const box = document.getElementById("delivery-mode-settings");
  if (!box) return;
  try {
    const info = await apiRequest("/api/trader/delivery-mode");
    const dynamic = info.mode === "dynamic" && info.dynamic_available, stech = info.platform_delivery_on;
    if (!info.dynamic_available) {
      box.querySelector(".fold-body").innerHTML = '<p class="muted">You deliver yourself and keep the delivery fee: set a fee on each product (or free delivery). Dynamic delivery, priced by distance and weight, has not been switched on in your country yet. We will tell you when it is. If your country has a delivery price card, shoppers are charged that card price instead and it still goes to you.</p>';
      return;
    }
    const dynName = stech ? "Stech Mart delivery" : "Dynamic delivery";
    const warn = dynamic && info.products_missing_weight ? `<p class="form-error">${info.products_missing_weight} product(s) have no shipping weight. Buyers cannot order them until you add it.</p>` : "";
    const text = dynamic
      ? (stech ? "Stech Mart collects from your collection address, delivers to the buyer and receives the delivery fee. The price comes from distance and weight."
               : "The delivery price comes from distance and weight at checkout. You deliver the order and keep the fee.")
      : (stech ? "You deliver yourself and keep the delivery fee you set on each product (or free delivery). Stech Mart delivery is available if you would rather not deliver."
               : "You deliver yourself and keep the delivery fee you set on each product (or free delivery). Dynamic delivery is available if you want distance-and-weight pricing.");
    box.querySelector(".fold-body").innerHTML = `<p><strong>Now: ${dynamic ? dynName : "You deliver (your own fees)"}</strong>${stech && !dynamic && !info.chosen ? " · Stech Mart delivery is the recommended default" : ""}</p><p class="muted">${text}</p>${warn}
      <button type="button" class="outline-button" data-delivery-mode="${dynamic ? "flat" : "dynamic"}">${dynamic ? "I will deliver myself (flat fees)" : `Switch to ${dynName.toLowerCase()}`}</button>
      ${!dynamic && !info.has_pickup_address ? '<p class="muted">Set your collection address below first.</p>' : ""}`;
  } catch (e) { box.querySelector(".fold-body").innerHTML = `<p class="muted">${escapeHTML(e.message)}</p>`; }
}
document.addEventListener("click", async event => {
  const button = event.target.closest?.("[data-delivery-mode]");
  if (!button) return;
  button.disabled = true;
  try {
    const result = await apiRequest("/api/trader/delivery-mode", { method: "PUT", body: JSON.stringify({ mode: button.dataset.deliveryMode }) });
    showToast(result.message);
  } catch (error) { showToast(error.message); }
  loadDeliveryMode();
});


/* a trader can pay part of their buyers' delivery (only matters in dynamic delivery) */
async function loadSponsorship() {
  const box = document.getElementById("sponsor-settings");
  if (!box) return;
  try {
    const { rule } = await apiRequest("/api/trader/delivery-sponsorship");
    const label = { none: "You do not cover any delivery.", full: "You cover the whole delivery fee.", fixed: `You cover ${currencySymbol()}${rule.fixed} of each delivery.`, percent: `You cover ${rule.percent}% of each delivery.` }[rule.mode];
    box.querySelector(".fold-body").innerHTML = `<p class="muted">With dynamic delivery you can pay some of the fee so buyers pay less. It only ever comes from your own deliveries.</p>
      <p>${escapeHTML(label)}${rule.cap && rule.mode !== "none" ? ` (at most ${currencySymbol()}${rule.cap} each)` : ""}</p>
      <label class="loc-field" for="sp-mode">Choose<select id="sp-mode"><option value="none">None</option><option value="fixed">A fixed amount</option><option value="percent">A percentage</option><option value="full">The whole fee</option></select></label>
      <label class="loc-field" for="sp-value" id="sp-value-label" hidden>Amount<input id="sp-value" type="number" min="1" step="any" inputmode="decimal"></label>
      <label class="loc-field" for="sp-cap" id="sp-cap-label" hidden>Most you will cover per delivery (₦, optional)<input id="sp-cap" type="number" min="1" step="any" inputmode="decimal"></label>
      <button type="button" class="outline-button" data-sponsor-save>Save</button>`;
    const mode = box.querySelector("#sp-mode");
    mode.value = rule.mode;
    const sync = () => {
      box.querySelector("#sp-value-label").hidden = !["fixed", "percent"].includes(mode.value);
      box.querySelector("#sp-cap-label").hidden = mode.value === "none" || mode.value === "fixed";
      box.querySelector("#sp-value-label").firstChild.textContent = mode.value === "percent" ? "Percent (1-100)" : "Amount (₦)";
    };
    mode.addEventListener("change", sync);
    box.querySelector("#sp-value").value = rule.mode === "fixed" ? rule.fixed : rule.mode === "percent" ? rule.percent : "";
    box.querySelector("#sp-cap").value = rule.cap ?? "";
    sync();
  } catch (e) { box.querySelector(".fold-body").innerHTML = `<p class="muted">${escapeHTML(e.message)}</p>`; }
}
document.addEventListener("click", async event => {
  if (!event.target.closest?.("[data-sponsor-save]")) return;
  const mode = document.getElementById("sp-mode").value, value = document.getElementById("sp-value").value, cap = document.getElementById("sp-cap").value;
  const body = { mode, cap: cap || null };
  if (mode === "fixed") body.fixed = value;
  if (mode === "percent") body.percent = value;
  try {
    const result = await apiRequest("/api/trader/delivery-sponsorship", { method: "PUT", body: JSON.stringify(body) });
    showToast(result.message);
    loadSponsorship();
  } catch (error) { showToast(error.message); }
});
