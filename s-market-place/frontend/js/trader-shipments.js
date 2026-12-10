"use strict";
/* trader-shipments.js — a seller's own shipments (no courier cost or margin: those are admin-only). */
const SHIPMENT_LABELS = { pending: "Awaiting payment", awaiting_pickup: "Ready for pickup", picked_up: "Picked up", in_transit: "On the way", delivered: "Delivered", failed: "Failed", cancelled: "Cancelled" };

function shipmentCardHTML(s) {
  const flat = s.pricing_mode !== "dynamic";
  const items = (s.items || []).map(i => `${escapeHTML(i.name)} × ${Number(i.quantity)}`).join(", ");
  const money = v => formatPrice(Number(v || 0));
  const lines = flat
    ? `<p class="muted">You deliver this order yourself. Buyer paid ${money(s.buyer_paid)} delivery.</p>`
    : `<dl class="ship-grid">
        <div><dt>Distance</dt><dd>${Number(s.distance_km)} km</dd></div>
        <div><dt>Weight</dt><dd>${Number(s.chargeable_kg)} kg · ${(s.packages || []).length} pack${(s.packages || []).length === 1 ? "" : "s"}</dd></div>
        <div><dt>Delivery fee</dt><dd>${money(s.delivery_fee)}</dd></div>
        <div><dt>Buyer paid</dt><dd>${money(s.buyer_paid)}</dd></div>
        <div><dt>Sponsored by you</dt><dd>${money(s.sponsored_by_you)}</dd></div>
        <div><dt>Sponsored by Stech Mart</dt><dd>${money(s.sponsored_by_platform)}</dd></div>
        ${s.plan_seq ? `<div><dt>Pickup order</dt><dd>Stop ${Number(s.plan_seq)}</dd></div>` : ""}
        ${s.courier_name ? `<div><dt>Courier</dt><dd>${escapeHTML(s.courier_name)}</dd></div>` : ""}
        ${s.tracking_ref ? `<div><dt>Tracking</dt><dd>${escapeHTML(s.tracking_ref)}</dd></div>` : ""}
      </dl>`;
  return `<article class="order-card ship-card"><div class="ship-head"><strong>Order #${Number(s.order_id)}</strong>
    <span class="ship-status ship-${escapeHTML(s.status)}">${escapeHTML(SHIPMENT_LABELS[s.status] || s.status)}</span></div>
    <p class="muted">${items || "—"}</p>${lines}</article>`;
}

async function loadTraderShipments() {
  const box = document.getElementById("trader-shipments");
  if (!box) return;
  box.innerHTML = skeletonHTML(2);
  try {
    const { shipments, has_more } = await apiRequest("/api/trader/shipments");
    box.innerHTML = shipments.length
      ? shipments.map(shipmentCardHTML).join("") + (has_more ? '<p class="muted">Showing your latest 30 shipments.</p>' : "")
      : '<p class="muted">No shipments yet. They appear here when a buyer orders from you.</p>';
  } catch (error) { box.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}
