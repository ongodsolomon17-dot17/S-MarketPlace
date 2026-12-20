"use strict";
/* ============================================================================
   admin-delivery.js — the admin "Delivery" tab.
   The big switch: is Stech Mart collecting, shipping and delivering orders itself?
   ON  = buyers pay Stech Mart a delivery price worked out from distance and weight (for sellers on dynamic delivery).
   OFF = every seller delivers on their own and is credited the delivery fee they set.
   ============================================================================ */

async function loadAdminDelivery() {
  const pane = document.getElementById("admin-pane-delivery");
  if (!pane) return;
  if (!pane.dataset.ready) {
    pane.innerHTML = `<section class="panel-list" id="admin-delivery-switch"><p class="muted">Loading…</p></section>
      <section class="panel-list adm-section" id="admin-delivery-rates"></section>
      <section class="panel-list adm-section" id="admin-delivery-promos"></section>
      <section class="panel-list adm-section" id="admin-delivery-shipments"></section>`;
    pane.dataset.ready = "1";
    loadAdminRates(); loadAdminPromos(); loadAdminShipments();
  }
  const box = document.getElementById("admin-delivery-switch");
  try {
    const qs = deliveryCountry ? `?country=${encodeURIComponent(deliveryCountry)}` : "";
    const { country: c, countries: choices, is_super: isSuper } = await apiRequest("/api/admin/delivery/rates" + qs);
    deliveryCountry = c.country; deliverySym = c.symbol || "₦";
    const picker = choices && choices.length > 1 ? `<label class="dd-country">Country <select id="dd-country">${choices.map(o => `<option value="${escapeHTML(o.code)}" ${o.code === c.country ? "selected" : ""}>${escapeHTML(o.name)}</option>`).join("")}</select></label>` : `<p class="muted">Country: <strong>${escapeHTML(c.name)}</strong> (${escapeHTML(c.currency)})</p>`;
    const row = (title, on, text, buttons) => `<div class="dd-row"><p class="delivery-switch-state ${on ? "is-on" : "is-off"}" role="status"><span class="switch-dot" aria-hidden="true"></span><strong>${title}: ${on ? "ON" : "OFF"}</strong></p><p class="muted">${text}</p><div class="dd-actions">${buttons}</div></div>`;
    const dynBtn = c.dynamic_on ? `<button type="button" class="outline-button" data-dd="dynamic_on" data-val="0">Switch OFF</button>` : `<button type="button" class="primary-button" data-dd="dynamic_on" data-val="1" ${c.has_rates ? "" : "disabled"}>Switch ON</button>`;
    const platBtn = c.platform_on ? `<button type="button" class="outline-button" data-dd="platform_on" data-val="0">Switch OFF (traders deliver)</button>` : `<button type="button" class="primary-button" data-dd="platform_on" data-val="1" ${c.platform_allowed && c.dynamic_on ? "" : "disabled"}>Switch ON (Stech Mart delivers)</button>`;
    const allowBtn = isSuper ? `<button type="button" class="outline-button" data-dd="platform_allowed" data-val="${c.platform_allowed ? 0 : 1}">${c.platform_allowed ? "Withdraw permission" : "Give permission for this country"}</button>` : "";
    box.innerHTML = `<h2>Delivery in ${escapeHTML(c.name)}</h2>${picker}
      ${row("Dynamic delivery", c.dynamic_on, c.dynamic_on ? `Traders here can price delivery by distance and weight using the rates below (in ${escapeHTML(c.currency)}). If Stech Mart delivery is off, the trader delivers and keeps the fee.` : (c.has_rates ? "Rates are saved. Switch this on to let traders in this country use distance-and-weight delivery." : "Save this country's delivery rates below first, then switch this on."), dynBtn)}
      ${row("Stech Mart delivery", c.platform_on, c.platform_on ? "Stech Mart collects, ships and delivers dynamic orders here and receives the delivery fee. Traders can still choose to deliver themselves and keep their fee." : (c.platform_allowed ? (c.dynamic_on ? "Permission is given. Switch it on when your delivery team is ready." : "Permission is given. Switch dynamic delivery on first.") : "Needs the super admin's permission for this country before it can be switched on."), platBtn + allowBtn)}
      <ul class="muted switch-notes">
        <li>Orders already placed keep the delivery arrangement they were bought with.</li>
        <li>Prices shown to a buyer a moment before you switch are refused at payment, and the buyer sees the new price.</li>
        <li>Traders in this country are told when either switch changes.</li></ul>`;
  } catch (error) {
    box.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

let deliveryCountry = "";
let deliverySym = "₦";

document.addEventListener("change", event => {
  if (event.target.id !== "dd-country") return;
  deliveryCountry = event.target.value;
  loadAdminDelivery(); loadAdminRates();
});

document.addEventListener("click", async event => {
  const button = event.target.closest?.("[data-dd]");
  if (!button) return;
  const turnOn = button.dataset.val === "1", key = button.dataset.dd;
  const names = { dynamic_on: "dynamic delivery", platform_on: "Stech Mart delivery", platform_allowed: "Stech Mart delivery permission" };
  const sure = await confirmDanger({ title: `${turnOn ? "Switch ON" : "Switch OFF"} ${names[key]}?`,
    message: key === "platform_on" ? (turnOn ? "Buyers pay Stech Mart for delivery and your team must collect and deliver those orders." : "Traders deliver themselves and are credited the fees. New orders are no longer priced for Stech Mart delivery.")
      : key === "platform_allowed" ? (turnOn ? "The country admin will be able to switch Stech Mart delivery on." : "Stech Mart delivery stops in this country straight away.")
      : (turnOn ? "Traders here can choose distance-and-weight pricing." : "Traders here go back to their own flat fees."),
    confirmLabel: turnOn ? "Switch ON" : "Switch OFF", tone: turnOn ? "primary" : "danger" });
  if (!sure) return;
  button.disabled = true;
  try {
    const result = await apiRequest("/api/admin/delivery/platform", { method: "PUT", body: JSON.stringify({ country: deliveryCountry, [key]: turnOn }) });
    showToast(result.message);
  } catch (error) { showToast(error.message); }
  loadAdminDelivery();
});

/* ------------------------------------------------------------------ rates */
const kv = (v) => (v === null || v === undefined ? "" : escapeHTML(String(v)));
const bandRow = (kind, a = "", b = "") => `<div class="adm-band-row" data-band="${kind}">
  <input type="number" min="0" step="any" inputmode="decimal" placeholder="${kind === "dist" ? "Up to km" : "Up to kg"}" value="${kv(a)}" aria-label="${kind === "dist" ? "Up to km" : "Up to kg"}">
  <input type="number" min="0" step="any" inputmode="decimal" placeholder="${kind === "dist" ? `${deliverySym} per km` : `Extra ${deliverySym}`}" value="${kv(b)}" aria-label="${kind === "dist" ? "Money per km" : "Extra money"}">
  <button type="button" class="outline-button" data-band-remove aria-label="Remove row">×</button></div>`;
const extraRow = (e = {}) => `<div class="adm-band-row" data-extra>
  <input type="text" maxlength="40" placeholder="Name (e.g. Fuel)" value="${kv(e.name)}" aria-label="Charge name">
  <select aria-label="Charge type"><option value="fixed" ${e.type !== "percent" ? "selected" : ""}>${escapeHTML(deliverySym)} fixed</option><option value="percent" ${e.type === "percent" ? "selected" : ""}>% of fee</option></select>
  <input type="number" min="0" step="any" inputmode="decimal" placeholder="Amount" value="${e.type === "percent" ? kv((e.percent_bp || 0) / 100) : kv(e.amount)}" aria-label="Amount">
  <button type="button" class="outline-button" data-band-remove aria-label="Remove charge">×</button></div>`;

async function loadAdminRates() {
  const box = document.getElementById("admin-delivery-rates");
  if (!box) return;
  box.innerHTML = skeletonHTML(2);
  try {
    const { rates: r, engine, history, country: cinfo } = await apiRequest("/api/admin/delivery/rates" + (deliveryCountry ? `?country=${encodeURIComponent(deliveryCountry)}` : ""));
    const sym = (cinfo && cinfo.symbol) || "₦";
    deliverySym = sym;
    const x = r || { min_fee: "", volumetric_divisor: 5000, max_distance_km: "", max_weight_kg: "", round_up_to: 100, quote_ttl_minutes: 15, distance_bands: [], weight_bands: [], extra_charges: [] };
    box.innerHTML = `<h2>Delivery rates${cinfo ? ` · ${escapeHTML(cinfo.name)} (${escapeHTML(cinfo.currency)})` : ""}</h2>
      <p class="muted">Pricing engine: <strong>${escapeHTML(engine)}</strong> (set on the server). ${r ? "" : "<strong>No rates saved yet: dynamic delivery is refused until you save them.</strong>"}</p>
      <form id="rates-form" class="adm-bands" novalidate>
        <div class="adm-form">
          <label>Minimum fee (${escapeHTML(sym)})<input name="min_fee" type="number" min="0" step="any" value="${kv(x.min_fee)}" required></label>
          <label>Round up to (${escapeHTML(sym)})<input name="round_up_to" type="number" min="1" step="any" value="${kv(x.round_up_to)}"></label>
          <label>Volumetric divisor<input name="volumetric_divisor" type="number" min="1" step="any" value="${kv(x.volumetric_divisor)}"></label>
          <label>Max distance (km)<input name="max_distance_km" type="number" min="1" step="any" value="${kv(x.max_distance_km)}" required></label>
          <label>Max weight (kg)<input name="max_weight_kg" type="number" min="1" step="any" value="${kv(x.max_weight_kg)}" required></label>
          <label>Quote valid (minutes)<input name="quote_ttl_minutes" type="number" min="1" step="1" value="${kv(x.quote_ttl_minutes)}"></label>
        </div>
        <h3>Distance bands</h3><p class="muted">Each band's price per km applies to the km inside it, like tax bands. Last band covers up to the max distance.</p>
        <div id="rates-dist">${x.distance_bands.map(b => bandRow("dist", b.upto_km, b.per_km)).join("")}</div>
        <button type="button" class="outline-button" data-band-add="dist">+ Add distance band</button>
        <h3>Weight surcharge</h3>
        <div id="rates-weight">${x.weight_bands.map(b => bandRow("weight", b.upto_kg, b.surcharge)).join("")}</div>
        <button type="button" class="outline-button" data-band-add="weight">+ Add weight band</button>
        <h3>Extra charges</h3>
        <div id="rates-extra">${x.extra_charges.map(extraRow).join("")}</div>
        <button type="button" class="outline-button" data-band-add="extra">+ Add charge</button>
        <p class="form-error" id="rates-error" role="alert" hidden></p>
        <button type="submit" class="primary-button">Save new rates</button>
      </form>
      <p class="muted">Saving creates a new version. Shipments already created keep the price they were sold at.${history.length ? ` Versions saved: ${history.length} (latest #${history[0].id}).` : ""}</p>`;
  } catch (error) { box.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

document.addEventListener("click", event => {
  const add = event.target.closest?.("[data-band-add]");
  if (add) {
    const kind = add.dataset.bandAdd;
    const host = document.getElementById(kind === "dist" ? "rates-dist" : kind === "weight" ? "rates-weight" : "rates-extra");
    host?.insertAdjacentHTML("beforeend", kind === "extra" ? extraRow() : bandRow(kind));
    return;
  }
  const rm = event.target.closest?.("[data-band-remove]");
  if (rm) rm.closest(".adm-band-row")?.remove();
});

document.addEventListener("submit", async event => {
  const form = event.target.closest?.("#rates-form");
  if (!form) return;
  event.preventDefault();
  const err = document.getElementById("rates-error");
  const num = n => form.elements[n].value.trim();
  const rows = sel => [...form.querySelectorAll(`[data-band="${sel}"]`)].map(r => [...r.querySelectorAll("input")].map(i => i.value.trim()));
  const payload = {
    country: deliveryCountry,
    min_fee: num("min_fee"), round_up_to: num("round_up_to"), volumetric_divisor: num("volumetric_divisor"),
    max_distance_km: num("max_distance_km"), max_weight_kg: num("max_weight_kg"), quote_ttl_minutes: num("quote_ttl_minutes"),
    distance_bands: rows("dist").map(([a, b]) => ({ upto_km: a, per_km: b })),
    weight_bands: rows("weight").map(([a, b]) => ({ upto_kg: a, surcharge: b })),
    extra_charges: [...form.querySelectorAll("[data-extra]")].map(r => {
      const [name, amount] = [...r.querySelectorAll("input")].map(i => i.value.trim());
      return r.querySelector("select").value === "percent" ? { name, type: "percent", percent_bp: Math.round(Number(amount) * 100) } : { name, type: "fixed", amount };
    })
  };
  err.hidden = true;
  const btn = form.querySelector("[type=submit]"); btn.disabled = true;
  try {
    const result = await apiRequest("/api/admin/delivery/rates", { method: "PUT", body: JSON.stringify(payload) });
    showToast(result.message || "Rates saved.");
    loadAdminRates();
  } catch (error) { err.textContent = error.message; err.hidden = false; btn.disabled = false; }
});

/* ------------------------------------------------------------------ promos */
const promoValue = p => p.kind === "full" ? "Free delivery" : p.kind === "fixed" ? `${formatPrice(p.fixed)} off` : `${p.percent}% off${p.cap ? ` (max ${formatPrice(p.cap)})` : ""}`;

async function loadAdminPromos() {
  const box = document.getElementById("admin-delivery-promos");
  if (!box) return;
  box.innerHTML = skeletonHTML(2);
  try {
    const { promos } = await apiRequest("/api/admin/delivery/promos");
    box.innerHTML = `<h2>Delivery promos</h2>
      <p class="muted">Stech Mart pays these discounts. A buyer gets at most one promo per shipment, applied after the seller's own sponsorship.</p>
      ${promos.length ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>Name</th><th>Offer</th><th>Scope</th><th>Budget used</th><th>Ends</th><th></th></tr></thead><tbody>
        ${promos.map(p => `<tr><td>${escapeHTML(p.name)}</td><td>${escapeHTML(promoValue(p))}${p.min_items ? `<br><small>min order ${formatPrice(p.min_items)}</small>` : ""}</td>
          <td>${p.trader_id ? escapeHTML(p.trader_name || `Seller #${Number(p.trader_id)}`) : "All sellers"}</td>
          <td>${formatPrice(p.spent)}${p.budget !== null ? ` / ${formatPrice(p.budget)}` : " (no limit)"}</td>
          <td>${escapeHTML(String(p.ends_at || "").slice(0, 10))}</td>
          <td><button type="button" class="outline-button" data-promo-toggle="${Number(p.id)}" data-active="${p.is_active ? "0" : "1"}">${p.is_active ? "Pause" : "Resume"}</button></td></tr>`).join("")}
      </tbody></table></div>` : '<p class="muted">No promos yet.</p>'}
      <h3>New promo</h3>
      <form id="promo-form" class="adm-form" novalidate>
        <label>Name<input name="name" maxlength="80" required></label>
        <label>Type<select name="kind"><option value="full">Free delivery</option><option value="fixed">Fixed ₦ off</option><option value="percent">Percent off</option></select></label>
        <label>Amount (₦ or %)<input name="value" type="number" min="0" step="any"></label>
        <label>Cap (₦, percent only)<input name="cap" type="number" min="0" step="any"></label>
        <label>Min. order (₦)<input name="min_items" type="number" min="0" step="any"></label>
        <label>Find a seller<input id="promo-trader-q" type="search" maxlength="60" placeholder="Shop name or username" autocomplete="off"></label>
        <label>Applies to<select name="trader_id" id="promo-trader"><option value="">All sellers</option></select></label>
        <label>Starts<input name="starts_at" type="datetime-local"></label>
        <label>Ends<input name="ends_at" type="datetime-local" required></label>
        <label>Budget (₦, blank = none)<input name="budget" type="number" min="0" step="any"></label>
        <button type="submit" class="primary-button">Create promo</button>
      </form><p class="form-error" id="promo-error" role="alert" hidden></p>`;
    fillPromoTraders("");
  } catch (error) { box.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

async function fillPromoTraders(q) {
  const select = document.getElementById("promo-trader");
  if (!select) return;
  try {
    const { traders } = await apiRequest(`/api/admin/traders?q=${encodeURIComponent(q)}`);
    const keep = select.value;
    select.innerHTML = '<option value="">All sellers</option>' + traders.map(t =>
      `<option value="${Number(t.id)}" ${String(t.id) === keep ? "selected" : ""}>${escapeHTML(t.store_name || t.username)} (@${escapeHTML(t.username)})</option>`).join("");
  } catch (error) { /* keep the current list */ }
}
let promoTraderTimer;
document.addEventListener("input", event => {
  if (event.target.id !== "promo-trader-q") return;
  clearTimeout(promoTraderTimer);
  const q = event.target.value.trim();
  promoTraderTimer = setTimeout(() => fillPromoTraders(q), 300);
});

document.addEventListener("click", async event => {
  const b = event.target.closest?.("[data-promo-toggle]");
  if (!b) return;
  b.disabled = true;
  try { await apiRequest(`/api/admin/delivery/promos/${Number(b.dataset.promoToggle)}`, { method: "PATCH", body: JSON.stringify({ is_active: b.dataset.active === "1" }) }); }
  catch (error) { showToast(error.message); }
  loadAdminPromos();
});

document.addEventListener("submit", async event => {
  const form = event.target.closest?.("#promo-form");
  if (!form) return;
  event.preventDefault();
  const f = n => form.elements[n].value.trim();
  const err = document.getElementById("promo-error");
  const kind = f("kind");
  const iso = v => (v ? new Date(v).toISOString() : "");
  const payload = { name: f("name"), kind, min_items: f("min_items"), trader_id: f("trader_id"), starts_at: iso(f("starts_at")), ends_at: iso(f("ends_at")), budget: f("budget") };
  if (kind === "fixed") payload.fixed = f("value");
  if (kind === "percent") { payload.percent = f("value"); payload.cap = f("cap"); }
  err.hidden = true;
  try {
    const result = await apiRequest("/api/admin/delivery/promos", { method: "POST", body: JSON.stringify(payload) });
    showToast(result.message);
    loadAdminPromos();
  } catch (error) { err.textContent = error.message; err.hidden = false; }
});

/* ------------------------------------------------------------------ shipments */
let adminShipFilter = "", adminShipPage = 1;
const SHIP_STATUSES = ["pending", "awaiting_pickup", "picked_up", "in_transit", "delivered", "failed", "cancelled"];

async function loadAdminShipments() {
  const box = document.getElementById("admin-delivery-shipments");
  if (!box) return;
  box.innerHTML = skeletonHTML(3);
  try {
    const q = new URLSearchParams({ page: adminShipPage }); if (adminShipFilter) q.set("status", adminShipFilter);
    const [sum, list] = await Promise.all([apiRequest("/api/admin/shipments/summary"), apiRequest(`/api/admin/shipments?${q}`)]);
    const rows = list.shipments;
    box.innerHTML = `<h2>Shipments, cost and margin</h2>
      <div class="adm-stats">
        <div><span>Dynamic shipments</span><b>${Number(sum.shipments)}</b></div>
        <div><span>Buyers paid</span><b>${formatPrice(sum.buyer_paid)}</b></div>
        <div><span>Sellers sponsored</span><b>${formatPrice(sum.trader_sponsored)}</b></div>
        <div><span>Stech Mart sponsored</span><b>${formatPrice(sum.platform_sponsored)}</b></div>
        <div><span>Courier cost (${Number(sum.with_cost)} entered)</span><b>${formatPrice(sum.actual_cost)}</b></div>
        <div><span>Margin (where cost entered)</span><b>${formatPrice(sum.margin)}</b></div>
      </div>
      <p class="muted">Margin = buyer paid + seller sponsorship − actual courier cost. Promos Stech Mart pays are a discount, not income.</p>
      <label>Status <select id="ship-filter"><option value="">All</option>${SHIP_STATUSES.map(s => `<option value="${s}" ${s === adminShipFilter ? "selected" : ""}>${escapeHTML(s.replace("_", " "))}</option>`).join("")}</select></label>
      ${rows.length ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>#</th><th>Order</th><th>Seller</th><th>Mode</th><th>Fee</th><th>Buyer paid</th><th>Cost</th><th>Margin</th><th>Status</th><th></th></tr></thead><tbody>
        ${rows.map(s => `<tr><td>${Number(s.id)}</td><td>#${Number(s.order_id)}</td><td>${escapeHTML(s.trader_name || "")}</td><td>${escapeHTML(s.pricing_mode)}</td>
          <td>${formatPrice(s.delivery_fee)}</td><td>${formatPrice(s.buyer_paid)}</td>
          <td>${s.actual_cost === null ? "—" : formatPrice(s.actual_cost)}</td><td>${s.margin === null ? "—" : formatPrice(s.margin)}</td>
          <td>${escapeHTML(s.status.replace("_", " "))}</td>
          <td>${s.pricing_mode === "dynamic" ? `<button type="button" class="outline-button" data-ship-edit="${Number(s.id)}">Edit</button>` : ""}</td></tr>`).join("")}
      </tbody></table></div>` : '<p class="muted">No shipments.</p>'}
      <div class="adm-band-row">${adminShipPage > 1 ? '<button type="button" class="outline-button" data-ship-page="-1">← Newer</button>' : ""}${list.has_more ? '<button type="button" class="outline-button" data-ship-page="1">Older →</button>' : ""}</div>`;
    box._rows = rows;
  } catch (error) { box.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

document.addEventListener("change", event => {
  if (event.target.id !== "ship-filter") return;
  adminShipFilter = event.target.value; adminShipPage = 1; loadAdminShipments();
});

document.addEventListener("click", async event => {
  const pg = event.target.closest?.("[data-ship-page]");
  if (pg) { adminShipPage = Math.max(1, adminShipPage + Number(pg.dataset.shipPage)); loadAdminShipments(); return; }
  const edit = event.target.closest?.("[data-ship-edit]");
  if (!edit) return;
  const s = (document.getElementById("admin-delivery-shipments")._rows || []).find(r => r.id === Number(edit.dataset.shipEdit));
  if (!s) return;
  const html = `<h2 id="ui-modal-title">Shipment #${Number(s.id)}</h2>
    <div class="adm-bands" id="ship-edit">
    <label>Status<select name="status">${SHIP_STATUSES.map(v => `<option value="${v}" ${v === s.status ? "selected" : ""}>${v.replace("_", " ")}</option>`).join("")}</select></label>
    <label>Courier<input name="courier_name" maxlength="80" value="${kv(s.courier_name)}"></label>
    <label>Tracking reference<input name="tracking_ref" maxlength="80" value="${kv(s.tracking_ref)}"></label>
    <label>Actual courier cost (₦)<input name="actual_cost" type="number" min="0" step="any" value="${kv(s.actual_cost)}"></label></div>
    <p class="muted">Price, distance and weight are locked once the order is placed.</p>
    <p class="ui-error" role="alert"></p>
    <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Save</button></div>`;
  const values = await uiDialog(html, () => {
    const out = {};
    document.querySelectorAll("#ship-edit [name]").forEach(el => { out[el.name] = el.value.trim(); });
    return out;
  });
  if (!values) return;
  try {
    await apiRequest(`/api/admin/shipments/${Number(s.id)}`, { method: "PATCH", body: JSON.stringify(values) });
    showToast("Shipment updated.");
  } catch (error) { showToast(error.message); }
  loadAdminShipments();
});
