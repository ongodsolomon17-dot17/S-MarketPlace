"use strict";
/* ============================================================================
   cross-border.js — selling in other countries (v9.16)
   • Trader: the "Sell in other countries" card in Settings.
   • Admin: tabs "Cross-border" (approve / decline / pause / revoke), "Delivery prices" (the price card for deliveries into a country)
            and "Payments & rates" (payment providers per country, currencies, exchange rates).
   ============================================================================ */
(function () {
  const esc = escapeHTML;
  const post = (url, body, method = "POST") => apiRequest(url, { method, body: JSON.stringify(body || {}) });
  const fail = e => showToast(e.message);
  const STATUS_TONE = { approved: "ok", pending: "warn", info_needed: "warn", declined: "bad", revoked: "bad", paused: "warn", cancelled: "" };

  /* ============================================================ TRADER CARD */
  async function drawTraderCard(host) {
    let d;
    try { d = await apiRequest("/api/trader/cross-border"); } catch (e) { host.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
    const open = d.requests.filter(r => ["pending", "info_needed", "approved", "paused"].includes(r.status));
    const rows = d.requests.map(r => `<div class="cb-row">
        <div><strong>${esc(r.dest_name)}</strong> <span class="cb-tag cb-${STATUS_TONE[r.status] || ""}">${esc(r.label)}</span>
          ${r.info_request ? `<p class="muted">Admin asks: ${esc(r.info_request)}</p>` : ""}
          ${r.decision_reason && !["approved", "pending"].includes(r.status) ? `<p class="muted">${esc(r.decision_reason)}</p>` : ""}</div>
        <div class="cb-actions">
          ${r.status === "info_needed" ? `<button class="outline-button" type="button" data-cb-answer="${r.id}">Answer</button>` : ""}
          ${r.status === "approved" ? `<button class="outline-button" type="button" data-cb-setup="${r.id}">Delivery &amp; hub</button><button class="outline-button" type="button" data-cb-act="pause" data-id="${r.id}">Pause</button>` : ""}
          ${r.status === "paused" && r.by_admin === false ? `<button class="outline-button" type="button" data-cb-act="resume" data-id="${r.id}">Resume</button>` : ""}
          ${["pending", "info_needed"].includes(r.status) ? `<button class="outline-button" type="button" data-cb-act="cancel" data-id="${r.id}">Cancel request</button>` : ""}
        </div><div class="cb-setup" id="cb-setup-${r.id}" hidden></div></div>`).join("");
    host.innerHTML = `<p class="muted">Your shop is in <strong>${esc(d.origin_name)}</strong>. With approval from the admins of another country, shoppers there can see and buy your products. They pay in their own money, parcels are collected from your pickup address, and delivery is priced by that country's admins.</p>
      ${rows || '<p class="muted">You are not selling in any other country yet.</p>'}
      ${d.has_pickup ? "" : '<p class="form-error">Add your pickup address first (Settings → Pickup address). It is where parcels are collected.</p>'}
      <label class="payout-label" for="cb-dest">Ask to sell in</label>
      <select id="cb-dest"><option value="">Choose a country…</option>${d.options.map(o => `<option value="${esc(o.code)}" ${o.blocked ? "disabled" : ""}>${esc(o.name)} (${esc(o.currency)})${o.blocked ? " — not available yet" : ""}</option>`).join("")}</select>
      <p id="cb-blocked" class="muted"></p>
      <label class="payout-label" for="cb-plan">Your plan <small class="muted">(50–1000 characters: what you sell, how parcels reach buyers, who handles returns)</small></label>
      <textarea id="cb-plan" rows="4" maxlength="1000"></textarea>
      <label class="payout-label" for="cb-link">Link to your shop or website (optional, https only)</label>
      <input id="cb-link" type="url" maxlength="480" placeholder="https://">
      <label class="checkbox-line"><input id="cb-confirm" type="checkbox"> I will follow the laws and import rules of that country.</label>
      <button class="primary-button" type="button" id="cb-send" ${d.has_pickup ? "" : "disabled"}>Send request</button>
      <p id="cb-feedback" class="form-feedback" role="status"></p>`;
    const blocked = Object.fromEntries(d.options.map(o => [o.code, o.blocked]));
    host.querySelector("#cb-dest").onchange = e => { host.querySelector("#cb-blocked").textContent = blocked[e.target.value] || ""; };
    host.querySelector("#cb-send").onclick = async () => {
      const fb = host.querySelector("#cb-feedback");
      try {
        const r = await post("/api/trader/cross-border", { dest_country: host.querySelector("#cb-dest").value, plan: host.querySelector("#cb-plan").value, link: host.querySelector("#cb-link").value.trim(), confirm: host.querySelector("#cb-confirm").checked });
        showToast(r.message); drawTraderCard(host);
      } catch (e) { fb.textContent = e.message; }
    };
    host.onclick = async e => {
      const setup = e.target.closest("[data-cb-setup]");
      if (setup) { const pane = host.querySelector(`#cb-setup-${setup.dataset.cbSetup}`); pane.hidden = !pane.hidden; if (!pane.hidden) drawSetup(pane, setup.dataset.cbSetup); return; }
      const act = e.target.closest("[data-cb-act]"), ans = e.target.closest("[data-cb-answer]");
      try {
        if (act) { await post(`/api/trader/cross-border/${act.dataset.id}/${act.dataset.cbAct}`); drawTraderCard(host); }
        if (ans) {
          const text = await askText({ title: "Answer the admins", message: "Your reply goes straight to the admins of that country.", label: "Your answer", maxlength: 600, button: "Send" });
          if (text === null) return;
          await post(`/api/trader/cross-border/${ans.dataset.cbAnswer}/answer`, { message: text }); drawTraderCard(host);
        }
      } catch (err) { fail(err); }
    };
  }

  /* delivery choice + hub for one approved country */
  async function drawSetup(pane, rid) {
    let d;
    try { d = await apiRequest(`/api/trader/cross-border/${rid}/hub`); } catch (e) { pane.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
    const h = d.hub;
    pane.innerHTML = `<h4>How parcels reach buyers there</h4>
      <label class="cb-opt"><input type="radio" name="cb-del-${rid}" value="platform" ${d.self_delivery ? "" : "checked"}> <span><strong>Stech Mart delivery</strong> (default). We price it and collect the delivery fee. Goods go by cargo, or locally from your hub.</span></label>
      <label class="cb-opt"><input type="radio" name="cb-del-${rid}" value="self" ${d.self_delivery ? "checked" : ""}> <span><strong>I deliver myself.</strong> Buyers pay your own delivery fee and you keep it. You arrange the parcel.</span></label>
      <h4>Your hub in that country <small class="muted">(optional)</small></h4>
      <p class="muted">Where your goods first arrive there. It can simply be your pickup point. Tick the products that are already stored at the hub and buyers get a local delivery price, with no cargo wait.${d.hub_priced_by_engine ? "" : " Local pricing is not switched on there yet, so cargo is used for now."}</p>
      ${h ? `<p><strong>${esc(h.address)}</strong>, ${esc(h.city || "")} ${esc(h.state || "")}<br><small class="muted">${esc(h.contact_name)} · ${esc(h.contact_phone)}</small></p>` : '<p class="muted">No hub set. All orders go by cargo.</p>'}
      <button class="outline-button" type="button" data-hub-edit>${h ? "Change hub" : "Add hub address"}</button>
      ${h ? `<button class="outline-button" type="button" data-hub-del>Remove hub</button>
        <p class="muted">Products already at the hub:</p>
        <div class="cb-stock">${d.products.map(p => `<label><input type="checkbox" data-hub-pid="${p.id}" ${p.at_hub ? "checked" : ""}> ${esc(p.name)}</label>`).join("") || '<p class="muted">You have no products yet.</p>'}</div>
        <button class="primary-button" type="button" data-hub-stock>Save products at hub</button>` : ""}`;
    pane.onclick = async e => {
      try {
        if (e.target.matches(`input[name="cb-del-${rid}"]`)) {
          showToast((await post(`/api/trader/cross-border/${rid}/delivery`, { self_delivery: e.target.value === "self" }, "PUT")).message);
        } else if (e.target.closest("[data-hub-edit]")) {
          const picked = await pickLocation({ title: "Hub address", country: d.dest, initial: h || {}, withContact: true, withNotes: true,
            contactLabels: { name: "Contact person at the hub", phone: "Contact phone" }, button: "Save hub" });
          if (!picked) return;
          showToast((await post(`/api/trader/cross-border/${rid}/hub`, { contact_name: picked.name, contact_phone: picked.phone, address: picked.address, area: picked.area, city: picked.city, state: picked.state, latitude: picked.latitude, longitude: picked.longitude, place_id: picked.place_id, geo_source: picked.geo_source, notes: picked.pickup_notes || "" }, "PUT")).message);
          drawSetup(pane, rid);
        } else if (e.target.closest("[data-hub-del]")) {
          showToast((await post(`/api/trader/cross-border/${rid}/hub`, {}, "DELETE")).message); drawSetup(pane, rid);
        } else if (e.target.closest("[data-hub-stock]")) {
          const ids = [...pane.querySelectorAll("[data-hub-pid]:checked")].map(i => Number(i.dataset.hubPid));
          showToast((await post(`/api/trader/cross-border/${rid}/hub-stock`, { product_ids: ids }, "PUT")).message);
        }
      } catch (err) { fail(err); drawSetup(pane, rid); }
    };
  }

  const baseRenderSettings = window.renderSettings;
  window.renderSettings = function () {
    baseRenderSettings.apply(this, arguments);
    if (!currentUser || currentUser.role !== "trader") return;
    const anchor = document.getElementById("password-form");
    if (!anchor || document.getElementById("cb-card")) return;
    anchor.insertAdjacentHTML("beforebegin", '<section class="panel-form" id="cb-card"><h3>Sell in other countries</h3><div id="cb-body"><p class="muted">Loading…</p></div></section>');
    drawTraderCard(document.getElementById("cb-body"));
  };

  /* ============================================================ ADMIN TABS */
  const waitForStaff = setInterval(() => {
    if (!window.Staff || !window.Staff.register) return;
    clearInterval(waitForStaff);
    registerAdminTabs(window.Staff);
  }, 200);

  function registerAdminTabs(S) {
    const tag = S.tag, when = S.when;
    const ago = iso => S.ago(iso);

    /* ---------- cross-border queue */
    let filter = "pending";
    S.register("corridors", async pane => {
      pane.dataset.ready = "1";
      try {
        const d = await apiRequest(`/api/staff/corridors?status=${filter}`);
        const chips = [["pending", "Waiting"], ["approved", "Selling"], ["closed", "Closed"], ["all", "All"]].map(([k, l]) => `<button type="button" class="st-chip" aria-pressed="${filter === k}" data-cb-filter="${k}">${l}</button>`).join("");
        pane.innerHTML = `<section class="panel-list"><h2>Cross-border selling</h2><p class="muted">Traders asking to sell into your country. Reply within 72 hours.</p><div class="st-chips">${chips}</div>
          <div class="st-table">${d.requests.map(r => `<button type="button" class="st-trow" data-cb-open="${r.id}"><span class="st-grow"><b>${esc(r.shop)}</b><small>${esc(r.origin_name)} → ${esc(r.dest_name)} · ${esc(ago(r.created_at))}${r.products ? " · " + r.products + " products" : ""}${r.strikes ? " · " + r.strikes + " strike" + (r.strikes > 1 ? "s" : "") : ""}</small></span>${r.overdue ? tag("Overdue", "bad") : ""}${tag(r.label, STATUS_TONE[r.status])}</button>`).join("") || '<p class="muted">Nothing here.</p>'}</div></section><div id="cb-detail"></div>`;
        pane.querySelectorAll("[data-cb-filter]").forEach(b => b.onclick = () => { filter = b.dataset.cbFilter; S.refreshTab("corridors"); });
        pane.querySelectorAll("[data-cb-open]").forEach(b => b.onclick = () => openCorridor(pane, Number(b.dataset.cbOpen)));
      } catch (e) { pane.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    });

    async function openCorridor(pane, id) {
      const host = pane.querySelector("#cb-detail");
      try {
        const d = await apiRequest(`/api/staff/corridors/${id}`), r = d.request, t = d.trader;
        const can = S.me && S.me.perms.includes("corridor.decide");
        const buttons = { pending: ["approve", "ask", "decline"], info_needed: ["decline"], approved: ["pause", "revoke"], paused: ["resume", "revoke"] }[r.status] || [];
        const labels = { approve: "Approve", ask: "Ask a question", decline: "Decline", pause: "Pause", revoke: "Revoke", resume: "Resume" };
        host.innerHTML = `<section class="panel-list"><button type="button" class="st-back" id="cb-close">‹ Close</button><h3>${esc(t.shop)} → ${esc(r.dest_name)} ${tag(r.label, STATUS_TONE[r.status])}</h3>
          <p>${esc(r.plan)}</p>${r.link ? `<p><a href="${esc(r.link)}" target="_blank" rel="noopener noreferrer">${esc(r.link)}</a></p>` : ""}
          <p class="muted">Shop in ${esc(t.origin_name)} · ${t.orders} paid orders · ${t.disputes} disputes · ${t.strikes} strikes · ${t.products} products${t.verified ? " · Verified" : ""}</p>
          <p class="muted">Pickup: ${d.pickup ? esc([d.pickup.address, d.pickup.city, d.pickup.state].filter(Boolean).join(", ")) : "none"}</p>
          ${r.info_request ? `<p class="muted">You asked: ${esc(r.info_request)}</p>` : ""}
          ${d.history.length ? `<div class="st-table">${d.history.map(h => `<div class="st-trow"><span class="st-grow">${esc(h.reason)}<small>${esc(when(h.created_at))}${h.status === "reversed" ? " · reversed after appeal" : ""}</small></span></div>`).join("")}</div>` : ""}
          ${can && buttons.length ? `<label class="payout-label" for="cb-reason">Reason (the trader reads it, ${buttons.includes("approve") ? "10" : "20"}+ characters)</label><textarea id="cb-reason" rows="3" maxlength="600"></textarea>
          <div class="st-actions">${buttons.map(b => `<button type="button" class="${b === "approve" || b === "resume" ? "primary-button" : "outline-button"}" data-cb-do="${b}">${labels[b]}</button>`).join("")}</div>` : ""}</section>`;
        host.querySelector("#cb-close").onclick = () => { host.innerHTML = ""; };
        host.querySelectorAll("[data-cb-do]").forEach(b => b.onclick = async () => {
          try { showToast((await post(`/api/staff/corridors/${id}/decide`, { decision: b.dataset.cbDo, reason: host.querySelector("#cb-reason").value })).message); S.refreshTab("corridors"); } catch (e) { fail(e); }
        });
        host.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (e) { fail(e); }
    }

    /* ---------- delivery price cards */
    S.register("cbrates", async pane => {
      pane.dataset.ready = "1";
      try {
        const d = await apiRequest("/api/staff/delivery-rates");
        let dom = { countries: [], can_edit: false };
        try { dom = await apiRequest("/api/staff/domestic-rates"); } catch (_) { /* needs permission */ }
        const cell = (v, step = "0.01") => `<input type="number" min="0" step="${step}" value="${v ?? ""}">`;
        const existing = Object.fromEntries(d.rates.map(r => [r.dest + ">" + r.origin, r]));
        const blocks = [];
        d.dests.forEach(dest => d.origins.filter(o => o.code !== dest.code).forEach(o => {
          const r = existing[dest.code + ">" + o.code] || {};
          blocks.push(`<div class="st-rate" data-dest="${esc(dest.code)}" data-origin="${esc(o.code)}"><h4>${esc(o.name)} → ${esc(dest.name)} <small class="muted">(${esc(dest.currency)})</small> ${r.base_fee == null ? tag("Not set", "warn") : tag("Set", "ok")}</h4>
            <div class="st-grid"><label>First parcel / first kg${cell(r.base_fee)}</label><label>Each extra item${cell(r.per_item ?? 0)}</label><label>Each extra kg${cell(r.per_kg ?? 0)}</label>
            <label>Free delivery above (blank = never)${cell(r.free_over)}</label><label>Days, fastest${cell(r.eta_min ?? 5, "1")}</label><label>Days, slowest${cell(r.eta_max ?? 10, "1")}</label><label>Heaviest parcel (kg)${cell(r.max_kg ?? 30, "0.1")}</label></div>
            ${d.can_edit ? '<button type="button" class="primary-button" data-cb-save>Save prices</button>' : ""}</div>`);
        }));
        const domBlocks = dom.countries.map(c => { const k = c.card || {}; return `<div class="st-rate" data-dom="${esc(c.country)}"><h4>${esc(c.name)} <small class="muted">(${esc(c.currency)})</small> ${!c.card ? tag("Not set", "warn") : k.enabled ? tag("On", "ok") : tag("Off", "warn")}</h4>
          <div class="st-grid"><label>First parcel / first kg${cell(k.base_fee)}</label><label>Each extra item${cell(k.per_item ?? 0)}</label><label>Each extra kg${cell(k.per_kg ?? 0)}</label>
          <label>Free delivery above (blank = never)${cell(k.free_over)}</label><label>Days, fastest${cell(k.eta_min ?? 1, "1")}</label><label>Days, slowest${cell(k.eta_max ?? 5, "1")}</label><label>Heaviest parcel (kg)${cell(k.max_kg ?? 30, "0.1")}</label>
          <label class="checkbox-line"><input type="checkbox" ${k.enabled ? "checked" : ""}> Use this card for deliveries inside ${esc(c.name)}</label></div>
          ${dom.can_edit ? '<button type="button" class="primary-button" data-dom-save>Save prices</button>' : ""}</div>`; }).join("");
        const domSection = dom.countries.length ? `<section class="panel-list"><h2>Delivery inside your country</h2><p class="muted">One card for shops and shoppers in the same country. When it is on, it replaces each trader's own delivery fee. A trader who offers free delivery stays free. Shoppers see this price at checkout and the fee goes to the trader, as before. Off means traders' own fees apply. Nigeria uses the distance engine instead.</p>${domBlocks}</section>` : "";
        pane.innerHTML = domSection + `<section class="panel-list"><h2>Delivery prices into your country</h2><p class="muted">What it costs a buyer to receive a cross-border parcel. Pickup is from the trader's pickup address in their own country. Amounts are in the destination country's money. Shoppers see this price at checkout and it goes to the platform.</p>${blocks.join("") || '<p class="muted">No other launched countries yet.</p>'}</section>`;
        pane.querySelectorAll("[data-dom-save]").forEach(btn => btn.onclick = async () => {
          const box = btn.closest(".st-rate"), v = box.querySelectorAll("input");
          try { showToast((await post(`/api/staff/domestic-rates/${box.dataset.dom}`, { base_fee: v[0].value, per_item: v[1].value, per_kg: v[2].value, free_over: v[3].value, eta_min: Number(v[4].value), eta_max: Number(v[5].value), max_kg: v[6].value, enabled: v[7].checked }, "PUT")).message || "Saved."); S.refreshTab("cbrates"); } catch (e) { fail(e); }
        });
        pane.querySelectorAll("[data-cb-save]").forEach(btn => btn.onclick = async () => {
          const box = btn.closest(".st-rate"), v = box.querySelectorAll("input");
          try { showToast((await post(`/api/staff/delivery-rates/${box.dataset.dest}/${box.dataset.origin}`, { base_fee: v[0].value, per_item: v[1].value, per_kg: v[2].value, free_over: v[3].value, eta_min: Number(v[4].value), eta_max: Number(v[5].value), max_kg: v[6].value }, "PUT")).message || "Saved."); S.refreshTab("cbrates"); } catch (e) { fail(e); }
        });
      } catch (e) { pane.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    });

    /* ---------- payments, currencies, exchange rates (super admin) */
    S.register("payments", async pane => {
      pane.dataset.ready = "1";
      try {
        const [pay, cs, fx] = await Promise.all([apiRequest("/api/staff/payments"), apiRequest("/api/staff/countries"), apiRequest("/api/staff/fx-rates")]);
        let subs = { countries: [] };
        try { subs = await apiRequest("/api/staff/subscriptions"); } catch (_) { /* no plan.manage permission */ }
        const subRows = subs.countries.map(c => `<div class="st-rate" data-sub="${esc(c.country)}"><h4>${esc(c.name)} <small class="muted">${esc(c.currency)} · ${c.traders} traders</small> ${tag(c.open ? "Paid plans on" : "Free", c.open ? "ok" : "warn")} ${tag(c.recurring ? "Auto-renew available" : "One-time payments only", c.recurring ? "ok" : "")}</h4>
          <div class="st-grid"><label>Monthly (${esc(c.symbol)})<input data-s="monthly" type="number" min="0" step="0.01" value="${c.prices.monthly ?? ""}"></label><label>Yearly (${esc(c.symbol)})<input data-s="yearly" type="number" min="0" step="0.01" value="${c.prices.yearly ?? ""}"></label>
          <label>Charging starts on<input data-s="start" type="date" value="${c.start_at ? esc(c.start_at.slice(0, 10)) : ""}"></label>
          <label class="checkbox-line"><input type="checkbox" data-s="open" ${c.open ? "checked" : ""}> Charge traders here for Pro</label></div>
          <button type="button" class="primary-button" data-sub-save>Save ${esc(c.name)} plans</button></div>`).join("");
        const provOpts = sel => `<option value="">No provider</option>${pay.providers.map(p => `<option value="${esc(p.name)}" ${p.name === sel ? "selected" : ""} ${p.ready ? "" : "disabled"}>${esc(p.label)}${p.ready ? "" : p.adapter ? " (keys missing)" : " (adapter not installed)"}</option>`).join("")}`;
        const provRows = pay.providers.map(p => `<div class="st-trow"><span class="st-grow"><b>${esc(p.label)}</b><small>Slot ${p.slot} · ${p.currencies.length ? p.currencies.join(", ") : "no adapter yet"}</small></span>${tag(p.ready ? "Ready" : p.adapter ? "Keys missing" : "Adapter not installed", p.ready ? "ok" : "warn")}</div>`).join("") || '<p class="muted">No provider is configured on Render yet.</p>';
        const limits = {};
        await Promise.all(cs.countries.map(async c => { try { limits[c.country] = await apiRequest(`/api/staff/countries/${c.country}/payout-limits`); } catch (_) { /* no payout.limits permission */ } }));
        const limitBox = c => { const L = limits[c.country]; if (!L) return ""; const v = k => L.saved[k] ?? "", ph = k => L.applies[k] == null ? "Not set" : "Default " + L.applies[k];
          return `<h5 class="st-sub">Automatic payout limits (${esc(L.currency)}) ${tag(L.applies.per_unverified == null ? "Not set: every payout waits for an admin" : "Set", L.applies.per_unverified == null ? "warn" : "ok")}</h5>
          <p class="muted">Payouts above a limit wait for an admin. Leave a box empty to use the default (naira countries only). Other countries must set all four.</p>
          <div class="st-grid" data-limits><label>Per payout, not verified<input data-l="per_unverified" type="number" min="1" step="0.01" value="${v("per_unverified")}" placeholder="${ph("per_unverified")}"></label>
          <label>Per day, not verified<input data-l="daily_unverified" type="number" min="1" step="0.01" value="${v("daily_unverified")}" placeholder="${ph("daily_unverified")}"></label>
          <label>Per payout, verified<input data-l="per_verified" type="number" min="1" step="0.01" value="${v("per_verified")}" placeholder="${ph("per_verified")}"></label>
          <label>Per day, verified<input data-l="daily_verified" type="number" min="1" step="0.01" value="${v("daily_verified")}" placeholder="${ph("daily_verified")}"></label></div>
          <button type="button" class="outline-button" data-limits-save>Save payout limits</button>
          <h5 class="st-sub">Automatic bank transfers ${tag(L.auto_payout ? "ON" : "OFF", L.auto_payout ? "ok" : "warn")}</h5>
          <p class="muted">${L.transfers_ready ? "When on, payouts that pass every check are sent to the trader's bank straight away. Everything else waits for an admin." : "Not available yet: the provider cannot send transfers here, or AUTO_PAYOUT_ENABLED=1 is not set on Render."}</p>
          ${L.auto_payout ? '<button type="button" class="outline-button" data-auto-switch="0">Turn automatic payouts OFF</button>' : (L.can_switch_on && L.transfers_ready ? '<button type="button" class="primary-button" data-auto-switch="1">Turn automatic payouts ON</button>' : "")}`; };
        const countryRows = cs.countries.map(c => `<div class="st-rate" data-country="${esc(c.country)}"><h4>${esc(c.name)} <small class="muted">${esc(c.country.toUpperCase())} · ${c.traders} traders</small> ${tag(c.payments_ready ? "Can take payments" : "Payments off", c.payments_ready ? "ok" : "warn")}</h4>
          <div class="st-grid"><label>Currency<input data-f="currency" maxlength="3" value="${esc(c.currency)}" ${c.traders ? "disabled" : ""}></label><label>Symbol<input data-f="symbol" maxlength="6" value="${esc(c.currency_symbol)}"></label>
          <label>Phone code (digits)<input data-f="dial" maxlength="4" value="${esc(c.dial_code)}"></label><label>Payment provider<select data-f="provider">${provOpts(c.payment_provider)}</select></label>
          <label class="checkbox-line"><input type="checkbox" data-f="launched" ${c.launched ? "checked" : ""}> Open to shoppers and traders</label></div>
          <h5 class="st-sub">Trader payouts ${tag(c.payouts_ready ? "Open" : "Closed", c.payouts_ready ? "ok" : "warn")}</h5>
          <div class="st-grid"><label class="checkbox-line"><input type="checkbox" data-f="payouts_open" ${c.payouts_open ? "checked" : ""}> Traders here can request payouts</label>
          <label>Provider's name for the country<input data-f="bank_country" maxlength="40" placeholder="ghana" value="${esc(c.payout_bank_country || "")}"></label>
          <label>Smallest payout (${esc(c.currency)})<input data-f="min_payout" type="number" min="0" step="0.01" value="${c.min_payout ?? ""}"></label>
          <label>Account digits, fewest<input data-f="acc_min" type="number" min="4" max="30" value="${c.account_min}"></label><label>Account digits, most<input data-f="acc_max" type="number" min="4" max="30" value="${c.account_max}"></label>
          <label class="checkbox-line"><input type="checkbox" data-f="resolve" ${c.resolve_accounts ? "checked" : ""}> Provider can check the account name</label></div>
          <button type="button" class="primary-button" data-cb-country>Save ${esc(c.name)}</button>${limitBox(c)}</div>`).join("");
        const addOpts = cs.catalogue.filter(k => !cs.countries.some(c => c.country === k.code)).map(k => `<option value="${esc(k.code)}">${esc(k.name)} (${esc(k.currency)})</option>`).join("");
        const cur = fx.currencies;
        const fxRows = fx.rates.map(r => `<div class="st-trow"><span class="st-grow"><b>1 ${esc(r.base)} = ${r.rate} ${esc(r.quote)}</b><small>+${r.margin_pct}% margin · ${esc(ago(r.updated_at))}</small></span></div>`).join("") || '<p class="muted">No rates yet. Cross-border selling needs one for each pair of currencies.</p>';
        pane.innerHTML = `<section class="panel-list"><h2>Payment providers</h2><p class="muted">Providers are switched on in Render: <code>PAYMENT_PROVIDER_2=stripe</code> then <code>PAYMENT_PROVIDER_2_SECRET_KEY=…</code> (also <code>_PUBLIC_KEY</code>, <code>_WEBHOOK_SECRET</code>, <code>_MERCHANT</code> where needed) and redeploy. Keys never appear here. A country without a ready provider cannot take payments, and nothing falls back to another provider.</p><div class="st-table">${provRows}</div></section>
          <section class="panel-list"><h2>Countries, currencies and providers</h2>${countryRows}
          ${addOpts ? `<h3>Add a country</h3><div class="st-grid"><select id="cb-add">${addOpts}</select></div><button type="button" class="outline-button" id="cb-add-go">Add country</button>` : ""}<p class="muted">Saving needs your password and PIN. A currency cannot change once a country has traders.</p></section>
          ${subs.countries.length ? `<section class="panel-list"><h2>Trader subscriptions</h2><p class="muted">Prices are in each country's own money. Until paid plans are switched on and the start date passes, traders there keep Pro free. We check with the provider that it accepts the currency before saving. Traders are told before charging starts. Existing subscribers keep their old price until they renew on a new plan. Saving needs your password and PIN.</p>${subRows}</section>` : ""}
          <section class="panel-list"><h2>Exchange rates</h2><div class="st-table">${fxRows}</div>
          <div class="st-grid"><label>From<select id="fx-base">${cur.map(c => `<option>${esc(c)}</option>`).join("")}</select></label><label>To<select id="fx-quote">${cur.map((c, i) => `<option ${i === 1 ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>
          <label>1 unit of "From" equals<input id="fx-rate" type="number" min="0" step="any"></label><label>Margin % (0–15, covers rate swings and fees)<input id="fx-margin" type="number" min="0" max="15" step="0.1" value="3"></label></div>
          <button type="button" class="primary-button" id="fx-save">Save rate</button></section>`;
        pane.querySelectorAll("[data-cb-country]").forEach(btn => btn.onclick = async () => {
          const box = btn.closest(".st-rate"), f = n => box.querySelector(`[data-f=${n}]`);
          try { showToast((await post(`/api/staff/countries/${box.dataset.country}`, { currency: f("currency").value, currency_symbol: f("symbol").value, dial_code: f("dial").value, payment_provider: f("provider").value, launched: f("launched").checked,
            payouts_open: f("payouts_open").checked, payout_bank_country: f("bank_country").value.trim().toLowerCase(), min_payout: f("min_payout").value, account_min: Number(f("acc_min").value), account_max: Number(f("acc_max").value), resolve_accounts: f("resolve").checked }, "PUT")).message); S.refreshTab("payments"); } catch (e) { fail(e); }
        });
        pane.querySelectorAll("[data-limits-save]").forEach(btn => btn.onclick = async () => {
          const box = btn.closest(".st-rate"), body = {};
          box.querySelectorAll("[data-l]").forEach(i => { body[i.dataset.l] = i.value; });
          try { showToast((await post(`/api/staff/countries/${box.dataset.country}/payout-limits`, body, "PUT")).message); S.refreshTab("payments"); } catch (e) { fail(e); }
        });
        pane.querySelectorAll("[data-auto-switch]").forEach(btn => btn.onclick = async () => {
          const box = btn.closest(".st-rate");
          try { showToast((await post(`/api/staff/countries/${box.dataset.country}/auto-payout`, { enabled: btn.dataset.autoSwitch === "1" }, "PUT")).message); S.refreshTab("payments"); } catch (e) { fail(e); }
        });
        pane.querySelectorAll("[data-sub-save]").forEach(btn => btn.onclick = async () => {
          const box = btn.closest("[data-sub]"), f = n => box.querySelector(`[data-s=${n}]`);
          try { showToast((await post(`/api/staff/subscriptions/${box.dataset.sub}`, { monthly: f("monthly").value, yearly: f("yearly").value, start_at: f("start").value, open: f("open").checked }, "PUT")).message || "Saved."); S.refreshTab("payments"); } catch (e) { fail(e); }
        });
        const addGo = document.getElementById("cb-add-go");
        if (addGo) addGo.onclick = async () => { try { showToast((await post(`/api/staff/countries/${document.getElementById("cb-add").value}`, { launched: false, admin_limit: 1 }, "PUT")).message); S.refreshTab("payments"); } catch (e) { fail(e); } };
        document.getElementById("fx-save").onclick = async () => {
          try { showToast((await post("/api/staff/fx-rates", { base: document.getElementById("fx-base").value, quote: document.getElementById("fx-quote").value, rate: document.getElementById("fx-rate").value, margin_pct: document.getElementById("fx-margin").value }, "PUT")).message); S.refreshTab("payments"); } catch (e) { fail(e); }
        };
      } catch (e) { pane.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    });
    /* ---------- payments health */
    S.register("payhealth", async pane => {
      pane.dataset.ready = "1";
      try {
        const d = await apiRequest("/api/staff/payments-health");
        const lastRows = d.last.map(l => `<div class="st-trow"><span class="st-grow"><b>${esc(l.provider)} · ${l.source === "webhook" ? "webhook" : "buyer return"}</b><small>last seen ${esc(ago(l.at))}</small></span></div>`).join("") || '<p class="muted">No payment signal yet. Make a test payment (see PAYMENT-TESTING.md).</p>';
        const tally = d.tally.map(t => `${esc(t.result)}: <b>${t.n}</b>`).join(" · ") || "nothing in the last 7 days";
        const order = (o, extra) => `<div class="st-trow"><span class="st-grow"><b>Order #${o.id}</b><small>${esc(o.payment_reference || "")} · ${formatPrice(o.total, o.buyer_currency || o.currency)} ${extra}</small></span></div>`;
        pane.innerHTML = `<section class="panel-list"><h2>Payments health</h2><p class="muted">Shows that money is arriving and settling. If a webhook is missing, check the webhook address and secret in your payment dashboard.</p><div class="st-table">${lastRows}</div>
          <p>Last 7 days — ${tally}</p>${d.mismatches ? `<p class="form-error">${d.mismatches} payment(s) with the wrong amount or currency in the last 30 days.</p>` : ""}</section>
          <section class="panel-list"><h3>Possibly paid but not confirmed (${d.silent.length})</h3><p class="muted">Payment started over 20 minutes ago and never confirmed. Check these in the provider dashboard.</p><div class="st-table">${d.silent.map(o => order(o, esc(ago(o.created_at)))).join("") || '<p class="muted">None.</p>'}</div></section>
          <section class="panel-list"><h3>Refund needed (${d.refunds.length})</h3><div class="st-table">${d.refunds.map(o => order(o, "")).join("") || '<p class="muted">None.</p>'}</div></section>
          <section class="panel-list"><h3>Recent signals</h3><div class="st-table">${d.recent.map(r => `<div class="st-trow"><span class="st-grow"><b>${esc(r.event)}</b> <small>${esc(r.source)} · ${esc(r.reference)}${r.order_id ? " · order #" + r.order_id : ""} · ${esc(ago(r.at))}</small></span>${tag(r.result || "—", ["Paid", "ok"].includes(r.result) ? "ok" : /mismatch|rejected|no such/i.test(r.result) ? "bad" : "")}</div>`).join("") || '<p class="muted">Nothing yet.</p>'}</div></section>`;
      } catch (e) { pane.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    });
    S.cbReady = true;
  }
})();
