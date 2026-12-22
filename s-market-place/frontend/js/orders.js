"use strict";
/* ============================================================================
   orders.js — buying: the delivery form, paying with Paystack, and "My orders".
   ============================================================================ */

/* How each order status and delivery status is labelled (and coloured) on screen. */
const ORDER_STATUS = {
  "Awaiting payment": ["Awaiting payment", "badge-pending"],
  "Paid": ["Paid", "badge-paid"],
  "Cancelled": ["Cancelled", "badge-bad"],
  "Expired": ["Expired", "badge-bad"],
  "Refund needed": ["Refund pending", "badge-bad"]
};
const FULFILMENT = { "Pending": "Waiting for trader", "Processing": "Preparing", "Shipped": "Shipped", "Delivered": "Delivered" };

/* ----------------------------------------------------------------------------
   Checkout
   ---------------------------------------------------------------------------- */
/** Show the delivery form (with the order total) before sending the buyer to Paystack. */
async function openCheckout() {
  if (!currentUser) return;
  try {
    const cart = await getCartSummary();
    updateCartCount(cart.count);
    if (!cart.items.length) {
      showToast("Your cart is empty or its items are no longer available.");
      await renderCart();
      return;
    }
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem("smpShipping") || "{}"); } catch (_) { /* nothing saved yet */ }
    const fill = (id, value) => { document.getElementById(id).value = value || ""; };
    fill("ship-name", saved.name || `${currentUser.first_name} ${currentUser.last_name}`);
    fill("ship-phone", saved.phone || currentUser.phone);
    fill("ship-address", saved.address);
    fill("ship-city", saved.city);
    fill("ship-state", saved.state);
    checkoutItemsSubtotal = Number(cart.total) - Number(cart.delivery || 0);
    document.getElementById("checkout-total").textContent = formatPrice(cart.total) + (cart.delivery > 0 ? " (includes " + formatPrice(cart.delivery) + " delivery)" : "");
    document.getElementById("checkout-feedback").textContent = "";
    document.getElementById("checkout-submit").disabled = true;
    document.getElementById("checkout-overlay").hidden = false;
    setCheckoutGeo(saved);                       // remembered pin (if any) and the first delivery price
  } catch (error) {
    showToast(error.message);
  }
}

/** Reserve the items, create the order, then send the buyer to Paystack's payment page. */
async function submitCheckout(event) {
  event.preventDefault();
  const feedback = document.getElementById("checkout-feedback");
  const button = document.getElementById("checkout-submit");
  const value = id => document.getElementById(id).value.trim();
  const shipping = checkoutShipping();
  const items = checkoutCartItems();
  if (!checkoutQuote) { feedback.textContent = "Please wait for the delivery price, or set your delivery location."; return; }

  button.disabled = true;
  feedback.textContent = "Reserving your items…";
  try {
    const result = await apiRequest("/api/checkout", { method: "POST", body: JSON.stringify({ items, shipping, quote_id: checkoutQuote.quote_id }) });
    if (!/^https:\/\//.test(result.authorization_url || "")) {
      throw new Error("The payment page could not be opened. Please try again from My orders.");
    }
    try { localStorage.setItem("smpShipping", JSON.stringify(shipping)); } catch (_) { /* remembering the address is optional */ }
    saveGuestCart({});                 // the items now belong to the order
    updateCartCount(0);
    feedback.textContent = "Redirecting to Paystack…";
    window.location.href = result.authorization_url;
  } catch (error) {
    button.disabled = false;
    if (error.status === 401) {        // the login expired while they were on the form
      document.getElementById("checkout-overlay").hidden = true;
      window.checkoutPending = true;
      openAuth("login");
      document.getElementById("auth-feedback").textContent = "Your session expired. Please log in to continue checkout.";
    } else if (error.status === 409 && /delivery|price|location/i.test(error.message || "")) {
      await refreshCheckoutQuote(error.message);       // the price moved on: show the new one and let the buyer confirm
    } else {
      feedback.textContent = error.message;
      await refreshCartCount();
    }
  }
}

/* ---- delivery price at checkout (the server prices it; this only shows the result) ---- */
let checkoutGeo = {};
let checkoutQuote = null;
let checkoutItemsSubtotal = 0;

function checkoutCartItems() {
  // A cart key is a product id ("12"), a Fast Finger deal ("d5") or an agreed price; the server needs to know which.
  return Object.entries(getGuestCart()).map(([key, quantity]) => isOfferKey(key)
    ? { offer_id: Number(key.slice(OFFER_PREFIX.length)), quantity: Number(quantity) }
    : isDealKey(key)
    ? { deal_id: Number(key.slice(DEAL_PREFIX.length)), quantity: Number(quantity) }
    : { product_id: Number(key), quantity: Number(quantity) });
}

function checkoutShipping() {
  const value = id => document.getElementById(id).value.trim();
  return { name: value("ship-name"), phone: value("ship-phone"), address: value("ship-address"), city: value("ship-city"), state: value("ship-state"),
           latitude: checkoutGeo.latitude ?? null, longitude: checkoutGeo.longitude ?? null, geo_source: checkoutGeo.geo_source || "",
           area: checkoutGeo.area || "", landmark: checkoutGeo.landmark || "" };
}

/** Remember the pin chosen on the map (or saved with an address) and get a fresh delivery price for it. */
function setCheckoutGeo(source) {
  const has = source && source.latitude != null && source.longitude != null;
  checkoutGeo = has ? { latitude: Number(source.latitude), longitude: Number(source.longitude), geo_source: source.geo_source || "", area: source.area || "", landmark: source.landmark || "" } : {};
  const status = document.getElementById("checkout-geo-status");
  if (status) status.textContent = has ? "Exact location set. You can change it on the map." : "Needed so delivery can be priced by distance.";
  return refreshCheckoutQuote();
}
window.setCheckoutGeo = setCheckoutGeo;

async function refreshCheckoutQuote(note) {
  const box = document.getElementById("checkout-quote"), submit = document.getElementById("checkout-submit"), feedback = document.getElementById("checkout-feedback");
  if (!box) return;
  checkoutQuote = null;
  submit.disabled = true;
  box.innerHTML = '<p class="muted">Working out delivery…</p>';
  try {
    const quote = await apiRequest("/api/checkout/quote", { method: "POST", body: JSON.stringify({ items: checkoutCartItems(), shipping: checkoutShipping() }) });
    checkoutQuote = quote;
    if (quote.cross_border) {
      const money = n => formatPrice(n, quote.currency);
      const when = quote.eta_min ? ` · cargo arrives in about ${quote.eta_min}–${quote.eta_max} days` : "";
      const parts = (quote.parts || []).map(x => `<p class="quote-total"><span>${escapeHTML(x.label)}</span><strong>${x.amount > 0 ? money(x.amount) : "Free"}</strong></p>`).join("");
      box.innerHTML = `<h3>International delivery</h3><p class="muted">Ships from ${escapeHTML(quote.ships_from)}${when}.</p>
        <p class="quote-total"><span>Items</span><strong>${money(quote.items_total)}</strong></p>
        ${parts || `<p class="quote-total"><span>Delivery</span><strong>${quote.delivery_total > 0 ? money(quote.delivery_total) : "Free"}</strong></p>`}
        <p class="quote-total"><span>Delivery total</span><strong>${quote.delivery_total > 0 ? money(quote.delivery_total) : "Free"}</strong></p>
        <p class="muted">You pay in ${escapeHTML(quote.currency)}. The price includes the exchange rate.</p>
        ${quote.customs_note ? '<p class="muted">Customs: import duties or taxes may apply when the parcel enters your country. They are your responsibility and are not included in this price.</p>' : ""}`;
      document.getElementById("checkout-total").textContent = `${money(quote.charge_total)} (includes ${money(quote.delivery_total)} delivery)`;
      submit.disabled = false;
      feedback.textContent = "";
      return;
    }
    const rows = quote.shipments.map(s => {
      const items = s.items.map(i => `${escapeHTML(i.name)} × ${i.quantity}`).join(", ");
      const detail = s.mode === "dynamic" ? `${s.distance_km} km · ${s.weight_kg} kg` : quote.eta_min ? `Delivery in about ${quote.eta_min}–${quote.eta_max} days` : "Seller's delivery fee";
      const price = s.discount > 0 ? `<s>${formatPrice(s.delivery_fee)}</s> <strong>${s.you_pay > 0 ? formatPrice(s.you_pay) : "Free"}</strong>` : `<strong>${s.you_pay > 0 ? formatPrice(s.you_pay) : "Free"}</strong>`;
      return `<li><div><strong>${escapeHTML(s.shop)}</strong><small class="muted">${items}</small><small class="muted">${escapeHTML(detail)}</small></div><span>${price}</span></li>`;
    }).join("");
    const until = new Date(quote.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    box.innerHTML = `<h3>Delivery</h3><ul class="quote-list">${rows}</ul>
      <p class="quote-total"><span>Delivery total</span><strong>${formatPrice(quote.delivery_total)}</strong></p>
      ${quote.discount_total > 0 ? `<p class="muted">You save ${formatPrice(quote.discount_total)} on delivery.</p>` : ""}
      <p class="muted">This price is held until ${escapeHTML(until)}.</p>`;
    document.getElementById("checkout-total").textContent = `${formatPrice(checkoutItemsSubtotal + quote.delivery_total)} (includes ${formatPrice(quote.delivery_total)} delivery)`;
    submit.disabled = false;
    feedback.textContent = note ? `${note} The new delivery price is shown above.` : "";
  } catch (error) {
    box.innerHTML = `<p class="form-error">${escapeHTML(error.message)}</p>`;
    feedback.textContent = note || "";
  }
}

document.addEventListener("click", async event => {
  if (!event.target.closest?.("#checkout-pin")) return;
  const v = id => document.getElementById(id).value.trim();
  const picked = await pickLocation({ title: "Delivery location", withContact: true,
    initial: { name: v("ship-name"), phone: v("ship-phone"), address: v("ship-address"), city: v("ship-city"), state: v("ship-state"), ...checkoutGeo } });
  if (!picked) return;
  [["ship-name", picked.name], ["ship-phone", picked.phone], ["ship-address", picked.address], ["ship-city", picked.city], ["ship-state", picked.state]]
    .forEach(([id, val]) => { if (val) document.getElementById(id).value = val; });
  setCheckoutGeo(picked);
});

/** Paystack sent the buyer back with a payment reference: ask the server to confirm it, then show the result. */
async function confirmPayment(reference) {
  if (reference.startsWith("SMP-SUB-")) {
    return confirmTraderSubscriptionPayment(reference);
  }

  if (!currentUser) {
    try { sessionStorage.setItem("smpPendingReference", reference); } catch (_) { /* ignore */ }
    showToast("Please log in to confirm your payment.");
    openAuth("login");
    return;
  }

  try { sessionStorage.removeItem("smpPendingReference"); } catch (_) { /* ignore */ }
  showPage("orders");

  try {
    const result = await apiRequest("/api/orders/verify", {
      method: "POST",
      body: JSON.stringify({ reference })
    });
    showToast(result.message);
    if (result.paid) showPaymentSuccess("Payment successful", "Thank you! Your payment is received and the trader has been told to prepare your order.");
  } catch (error) {
    showToast(error.message);
  }

  renderOrders();
  loadHome();
}

async function confirmTraderSubscriptionPayment(reference) {
  if (!currentUser || currentUser.role !== "trader") {
    try {
      sessionStorage.setItem("smpPendingSubscriptionReference", reference);
    } catch (_) { /* ignore */ }

    showToast("Sign in with your trader account to confirm the subscription payment.");
    openAuth("login");
    return;
  }

  showPage("trader-dashboard");

  try {
    const result = await apiRequest("/api/trader/subscription/verify", {
      method: "POST",
      body: JSON.stringify({ reference })
    });

    if (result.paid) {
      try { sessionStorage.removeItem("smpPendingSubscriptionReference"); } catch (_) { /* ignore */ }
      closeTraderSubscriptionModal();
      showPaymentSuccess("Subscription active", "Your payment is received and your Pro features are active. A receipt is in your notifications.");
    }

    showToast(result.message);
    await loadTraderSubscription();
    loadOwnedProducts();
  } catch (error) {
    showToast(error.message);
  }
}

/* ----------------------------------------------------------------------------
   My orders
   ---------------------------------------------------------------------------- */
/** One order card: items, total, delivery address and (if unpaid) Pay now / Cancel. */
function orderCardHTML(order) {
  const [label, css] = ORDER_STATUS[order.status] || [order.status, ""];
  const unpaid = order.status === "Awaiting payment";
  const items = order.items.map(item => {
    orderItems[item.id] = { ...item, order_id: order.id, order_status: order.status };     // remembered for the delivery sheet
    return `<li>
      <div class="order-item-row"><span>${escapeHTML(item.name)} × ${item.quantity} <small>· ${escapeHTML(item.store_name)}</small></span>
        <span>${order.status === "Paid" ? `<span class="badge">${escapeHTML(FULFILMENT[item.fulfilment_status] || item.fulfilment_status)}</span> ` : ""}${formatPrice(item.unit_price * item.quantity)}</span></div>
      ${Number(item.delivery_fee) >= 1 ? `<small class="muted">+ ${formatPrice(item.delivery_fee)} delivery from ${escapeHTML(item.store_name)}</small>` : ""}
      ${escrowHTML(order, item)}
      ${order.status === "Paid" ? `<button type="button" class="outline-button order-chat-button" data-chat-order-item="${item.id}">💬 Message ${escapeHTML(item.store_name || "the trader")}</button>` : ""}
      ${Array.isArray(item.trader_messages) && item.trader_messages.length ? `<div class="trader-note"><strong>Message from ${escapeHTML(item.store_name)}</strong>${item.trader_messages.map(note => `<p>${escapeHTML(note.text)} <small>${escapeHTML(formatDate(note.created_at))}</small></p>`).join("")}<small class="muted">You cannot reply to this message.</small></div>` : ""}
    </li>`;
  }).join("");
  return `
    <article class="order-card">
      <div class="order-head"><h3>Order #${order.id}</h3><span class="badge ${css}">${escapeHTML(label)}</span></div>
      <ul class="order-items">${items}</ul>
      <p class="order-meta"><strong>Total ${formatPrice(order.total)}</strong> · placed ${escapeHTML(formatDate(order.created_at))}<br>
        Deliver to: ${escapeHTML(order.shipping_name)}, ${escapeHTML(order.shipping_address)}, ${escapeHTML(order.shipping_city)}, ${escapeHTML(order.shipping_state)}
        ${unpaid && order.expires_at ? `<br>Your items are held until ${escapeHTML(formatDate(order.expires_at))}.` : ""}
        ${order.status === "Refund needed" ? "<br>Your payment arrived after the items sold out. It will be refunded." : ""}</p>
      ${unpaid ? `<div class="order-actions">
        <button class="primary-button" type="button" data-pay-order="${order.id}">Pay now</button>
        <button class="outline-button" type="button" data-cancel-order="${order.id}">Cancel order</button></div>` : ""}
    </article>`;
}

/* ---- the four tabs above the purchases ---- */
const BUYER_ORDER_TABS = [["all", "All"], ["way", "On the way"], ["delivered", "Delivered"], ["issues", "Issues"]];
let buyerOrderTab = "all";
let buyerOrders = [];
let buyerOrderSearch = "";
let buyerOrdersHasMore = false;
const ORDERS_PAGE = 20;

async function fetchBuyerOrders(append) {
  const params = new URLSearchParams({ limit: ORDERS_PAGE });
  if (buyerOrderSearch) params.set("q", buyerOrderSearch);
  if (append && buyerOrders.length) params.set("before", buyerOrders[buyerOrders.length - 1].id);
  const page = await apiRequest("/api/orders?" + params.toString());
  buyerOrders = append ? buyerOrders.concat(page) : page;
  buyerOrdersHasMore = page.length === ORDERS_PAGE;
}

/** Which tab (besides "All") an order belongs to; cancelled and expired orders are only under "All". */
function buyerOrderStage(order) {
  const troubled = item => item.escrow_status === "disputed" || item.escrow_status === "refunded" || item.dispute_status === "open";
  if (order.status === "Refund needed" || order.items.some(troubled)) return "issues";
  if (order.status === "Paid" && order.items.every(item => item.fulfilment_status === "Delivered")) return "delivered";
  if (order.status === "Paid" || order.status === "Awaiting payment") return "way";
  return "all";
}

function drawBuyerOrders() {
  const counts = { all: buyerOrders.length, way: 0, delivered: 0, issues: 0 };
  buyerOrders.forEach(order => { const stage = buyerOrderStage(order); if (stage !== "all") counts[stage] += 1; });
  const searchBox = `<form class="orders-search" data-orders-search-form role="search"><input type="search" id="orders-search" value="${escapeHTML(buyerOrderSearch)}" placeholder="Search by order number or product" aria-label="Search your orders" maxlength="60"><button type="submit" class="outline-button">Search</button></form>`;
  document.getElementById("orders-tabs").innerHTML = '<div class="orders-toolbar">' + searchBox + (buyerOrders.length ? `<div class="order-tabs" role="tablist" aria-label="Order stage">${BUYER_ORDER_TABS.map(([key, label]) =>
    `<button type="button" role="tab" class="order-tab" aria-selected="${key === buyerOrderTab}" data-buyer-order-tab="${key}">${label}<span class="order-tab-count">${counts[key]}</span></button>`).join("")}</div>` : "") + "</div>";
  const shown = buyerOrderTab === "all" ? buyerOrders : buyerOrders.filter(order => buyerOrderStage(order) === buyerOrderTab);
  const empty = { way: "Nothing is on the way right now.", delivered: "Delivered orders will appear here.", issues: "No orders with problems." };
  document.getElementById("orders-content").innerHTML = shown.length
    ? shown.map(orderCardHTML).join("") + (buyerOrdersHasMore ? '<button type="button" class="outline-button load-more" data-orders-more>Load more orders</button>' : "")
    : buyerOrders.length
      ? `<p class="muted">${empty[buyerOrderTab]}</p>`
      : buyerOrderSearch ? `<p class="muted">No orders match “${escapeHTML(buyerOrderSearch)}”.</p>` : '<div class="empty-state"><h2>No orders yet.</h2><p>When you check out, your orders and their delivery progress will appear here.</p><button class="primary-button" type="button" data-page-link="home">Browse products</button></div>';
}

document.addEventListener("click", event => {
  const tab = event.target.closest?.("[data-buyer-order-tab]");
  if (tab) { buyerOrderTab = tab.dataset.buyerOrderTab; drawBuyerOrders(); }
  const more = event.target.closest?.("[data-orders-more]");
  if (more) {
    more.disabled = true;
    fetchBuyerOrders(true).then(drawBuyerOrders).catch(error => { showToast(error.message); more.disabled = false; });
  }
});
document.addEventListener("submit", event => {
  if (!event.target.matches?.("[data-orders-search-form]")) return;
  event.preventDefault();
  buyerOrderSearch = document.getElementById("orders-search").value.trim();
  document.getElementById("orders-content").innerHTML = '<p class="muted">Searching…</p>';
  fetchBuyerOrders(false).then(drawBuyerOrders).then(() => { const box = document.getElementById("orders-search"); if (box) focusIfDesktop(box); }).catch(error => showToast(error.message));
});

/** Draw the buyer's order history. */
async function renderOrders() {
  const target = document.getElementById("orders-content");
  if (!currentUser) {
    document.getElementById("orders-tabs").innerHTML = "";
    target.innerHTML = '<div class="empty-state"><h2>Log in to see your orders.</h2><p>Your purchases are kept with your account.</p><button class="primary-button" type="button" data-open-auth="login">Log in</button></div>';
    return;
  }
  target.innerHTML = skeletonHTML(3);
  try {
    buyerOrderSearch = "";
    await fetchBuyerOrders(false);
    drawBuyerOrders();
  } catch (error) {
    document.getElementById("orders-tabs").innerHTML = "";
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}

/** Go back to Paystack for an unpaid order that is still being held. */
async function payOrder(id) {
  try {
    const result = await apiRequest(`/api/orders/${id}/pay`, { method: "POST", body: JSON.stringify({}) });
    if (!/^https:\/\//.test(result.authorization_url || "")) throw new Error("The payment page could not be opened.");
    window.location.href = result.authorization_url;
  } catch (error) {
    showToast(error.message);
    renderOrders();
  }
}

/** Cancel an unpaid order so its items go back on sale. */
async function cancelOrder(id) {
  if (!confirm("Cancel this unpaid order? The items will go back on sale.")) return;
  try {
    const result = await apiRequest(`/api/orders/${id}/cancel`, { method: "POST", body: JSON.stringify({}) });
    showToast(result.message);
  } catch (error) {
    showToast(error.message);
  }
  renderOrders();
  loadHome();
}
