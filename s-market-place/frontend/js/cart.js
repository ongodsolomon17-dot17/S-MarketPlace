"use strict";
/* ============================================================================
   cart.js — the shopping cart. It lives in this browser, so visitors can shop
   without an account; an account is only needed at checkout.

   The cart is stored as { key: quantity }. A key is either
       "12"  → product number 12
       "d5"  → Fast Finger deal number 5   (the "d" tells them apart)
   ============================================================================ */

const CART_KEY = "smpGuestCart";
const DEAL_PREFIX = "d";

/** True for a Fast Finger deal key such as "d5". */
const OFFER_PREFIX = "o";                       // a price agreed in chat: key "o12" = accepted offer #12
function isOfferKey(key) { return String(key).startsWith(OFFER_PREFIX); }

/** "Buy at the agreed price" in a chat puts the accepted offer in the cart. The server checks it again at checkout. */
function addOfferToCart(offerId, quantity) {
  const cart = getGuestCart();
  cart[OFFER_PREFIX + Number(offerId)] = Math.max(1, Number(quantity) || 1);
  saveGuestCart(cart);
  if (typeof getCartSummary === "function") getCartSummary().then((summary) => updateCartCount(summary.count)).catch(() => {});
}

function isDealKey(key) {
  return String(key).startsWith(DEAL_PREFIX);
}

function dealKey(dealId) {
  return DEAL_PREFIX + dealId;
}

function getGuestCart() {
  try { return JSON.parse(localStorage.getItem(CART_KEY) || "{}"); } catch (_) { return {}; }
}

function saveGuestCart(cart) {
  localStorage.setItem(CART_KEY, JSON.stringify(cart));
}

/** Load only the products we need from the server (by id). */
async function fetchProductsByIds(ids) {
  if (!ids.length) return [];
  const data = await apiRequest(`/api/products?ids=${ids.map(encodeURIComponent).join(",")}&limit=100`);
  return data.products;
}

/** Load only the Fast Finger deals we need (by id). */
async function fetchDealsByIds(ids) {
  if (!ids.length) return [];
  const data = await apiRequest(`/api/deals?ids=${ids.map(encodeURIComponent).join(",")}`);
  return data.deals;
}

/**
 * Combine the saved quantities with fresh details from the server (price, stock, picture, deal status).
 * Also tidies the cart: quantities are trimmed to what is left, and anything that can no longer
 * be bought (product removed, deal ended or sold out) is dropped.
 */
async function getCartSummary() {
  const cart = getGuestCart();
  const keys = Object.keys(cart);
  if (!keys.length) return { items: [], count: 0, subtotal: 0, delivery: 0, total: 0, endedDeals: 0, endedOffers: 0, shopFee: {} };

  const productIds = keys.filter(key => !isDealKey(key) && !isOfferKey(key));
  const dealIds = keys.filter(isDealKey).map(key => key.slice(DEAL_PREFIX.length));
  const [products, deals] = await Promise.all([fetchProductsByIds(productIds), fetchDealsByIds(dealIds)]);

  const found = new Set();
  const items = [];
  let subtotal = 0;
  let changed = false;
  let endedDeals = 0;
  let endedOffers = 0;

  // --- products
  for (const product of products) {
    const key = String(product.id);
    found.add(key);
    const wanted = Number(cart[key] || 0);
    // stock is null when the trader hides the quantity: the server checks the real limit at checkout.
    const limit = !product.available ? 0 : (product.stock === null ? Infinity : Number(product.stock));
    const quantity = Math.min(wanted, limit);
    if (quantity !== wanted) {
      changed = true;
      if (quantity > 0) cart[key] = quantity; else delete cart[key];
    }
    if (quantity > 0) {
      const lineTotal = shopPrice(product) * quantity;
      subtotal += lineTotal;
      items.push({ ...product, price: shopPrice(product), key, kind: "product", quantity, line_total: lineTotal, shop: product.trader_id, fee: product.cross_border ? 0 : Number(product.delivery_fee || 0), dyn: Boolean(product.dynamic_delivery) && !product.cross_border, crossBorder: Boolean(product.cross_border) });
    }
  }

  // --- Fast Finger deals (only while live and not sold out)
  for (const deal of deals) {
    const key = dealKey(deal.id);
    found.add(key);
    const wanted = Number(cart[key] || 0);
    const buyable = deal.status === "live" && Number(deal.quantity) > 0;
    const quantity = buyable ? Math.min(wanted, Number(deal.quantity)) : 0;
    if (!buyable) endedDeals += 1;
    if (quantity !== wanted) {
      changed = true;
      if (quantity > 0) cart[key] = quantity; else delete cart[key];
    }
    if (quantity > 0) {
      const lineTotal = Number(deal.price) * quantity;
      subtotal += lineTotal;
      items.push({
        key, kind: "deal", id: deal.id, name: deal.title, price: deal.price, original_price: deal.original_price,
        discount_percent: deal.discount_percent, image: deal.image, store_name: deal.store_name,
        ends_at: deal.ends_at, quantity, line_total: lineTotal
      });
    }
  }

  // --- prices agreed in a chat ("Buy at the agreed price"): only the signed-in buyer's accepted, unexpired offers count
  const offerKeys = keys.filter(isOfferKey);
  if (offerKeys.length) {
    let offers = null;
    try { offers = currentUser ? (await apiRequest("/api/chat/offers/mine")).offers : []; } catch (_) { offers = null; }   // server unreachable: keep them for now
    for (const key of offerKeys) {
      if (offers === null) { found.add(key); continue; }
      const offer = offers.find(o => OFFER_PREFIX + o.id === key);
      if (!offer) { endedOffers += 1; continue; }                     // expired, used or not yours: removed below
      found.add(key);
      const quantity = Math.min(Number(cart[key]), offer.quantity);
      if (quantity !== Number(cart[key])) { cart[key] = quantity; changed = true; }
      const lineTotal = offer.amount * quantity;
      subtotal += lineTotal;
      items.push({ key, kind: "offer", id: offer.id, name: offer.name, price: offer.amount, original_price: offer.list_price, image: offer.image,
                   store_name: "Agreed price", ends_at: offer.expires_at, quantity, line_total: lineTotal, max_quantity: offer.quantity,
                   shop: offer.trader_id, fee: Number(offer.delivery_fee || 0) });
    }
  }

  // --- anything the server no longer returns was deleted
  for (const key of keys) {
    if (!found.has(key)) {
      delete cart[key];
      changed = true;
      if (isDealKey(key)) endedDeals += 1;
    }
  }
  if (changed) saveGuestCart(cart);
  // Delivery: the highest fee among a shop's items, charged once per shop (same rule as the server).
  // Shops on Stech Mart's dynamic delivery: paid items are priced at checkout from the buyer's location, so no flat fee is added here.
  const shopFee = {}, shopDynamic = {};
  // In a country with a delivery price card the server prices delivery at checkout, so no flat fee is shown here.
  const cardCountry = typeof countryList !== "undefined" && countryList && (countryList.find(c => c.code === ((currentUser && currentUser.country) || "ng")) || {}).domestic_card;
  for (const item of items) {
    if (!item.shop || !(item.fee > 0)) continue;
    if (item.dyn || (cardCountry && !item.crossBorder)) { shopDynamic[item.shop] = true; continue; }
    shopFee[item.shop] = Math.max(shopFee[item.shop] || 0, item.fee);
  }
  const delivery = Object.values(shopFee).reduce((a, b) => a + b, 0);
  return { items, count: items.reduce((total, item) => total + item.quantity, 0), subtotal, delivery, total: subtotal + delivery, endedDeals, endedOffers, shopFee, shopDynamic,
           pendingDelivery: Object.keys(shopDynamic).length > 0 };
}

/** Update the little number on the cart icon in the header. */
function updateCartCount(count) {
  document.getElementById("cart-count").textContent = String(count ?? 0);
}

async function refreshCartCount() {
  try { updateCartCount((await getCartSummary()).count); } catch (error) { console.error(error); }
}

/** Add one product to the cart (checks stock first) and tell the feed the shopper wants it. */
async function addToCart(id) {
  try {
    const [product] = await fetchProductsByIds([id]);
    if (!product || !product.available) throw new Error("Sorry, this item is sold out.");
    const cart = getGuestCart();
    const next = Number(cart[id] || 0) + 1;
    if (product.stock !== null && next > Number(product.stock)) throw new Error(`Only ${product.stock} item(s) are currently in stock.`);
    cart[id] = next;
    saveGuestCart(cart);
    updateCartCount((await getCartSummary()).count);
    trackInteraction("cart", { product_id: Number(id) });
    showToast("Added to your cart. You can keep browsing as a guest.");
  } catch (error) {
    showToast(error.message);
  }
}

/** Add one Fast Finger deal to the cart (only while it is live and has some left). */
async function addDealToCart(id) {
  try {
    const [deal] = await fetchDealsByIds([id]);
    if (!deal || deal.status !== "live" || Number(deal.quantity) < 1) throw new Error("Sorry, this deal has ended or sold out.");
    const key = dealKey(id);
    const cart = getGuestCart();
    const next = Number(cart[key] || 0) + 1;
    if (next > Number(deal.quantity)) throw new Error(`Only ${deal.quantity} left at this deal price.`);
    cart[key] = next;
    saveGuestCart(cart);
    updateCartCount((await getCartSummary()).count);
    showToast("Deal added to your cart. Check out before the countdown ends!");
  } catch (error) {
    showToast(error.message);
  }
}

/** Change a cart line to an exact quantity (0 removes it), respecting what is left. `key` is a product id or "d<dealId>". */
async function changeCartQuantity(key, quantity) {
  try {
    const cart = getGuestCart();
    if (quantity <= 0) {
      delete cart[key];
    } else if (isOfferKey(key)) {
      cart[key] = quantity;                                   // the most allowed is applied when the cart is drawn
    } else if (isDealKey(key)) {
      const [deal] = await fetchDealsByIds([key.slice(DEAL_PREFIX.length)]);
      if (!deal || deal.status !== "live" || Number(deal.quantity) < 1) throw new Error("Sorry, this deal has ended or sold out.");
      if (quantity > Number(deal.quantity)) throw new Error(`Only ${deal.quantity} left at this deal price.`);
      cart[key] = quantity;
    } else {
      const [product] = await fetchProductsByIds([key]);
      if (!product || !product.available) throw new Error("Sorry, this item is sold out.");
      if (product.stock !== null && quantity > product.stock) throw new Error(`Only ${product.stock} item(s) are in stock.`);
      cart[key] = quantity;
    }
    saveGuestCart(cart);
    updateCartCount((await getCartSummary()).count);
    renderCart();
  } catch (error) {
    showToast(error.message);
  }
}

async function removeCartItem(key) {
  const cart = getGuestCart();
  delete cart[key];
  saveGuestCart(cart);
  await renderCart();
  showToast("Item removed.");
}

/** Draw the cart screen: each line, the subtotal and the checkout button. */
async function renderCart() {
  const target = document.getElementById("cart-content");
  target.innerHTML = skeletonHTML(2);
  try {
    const cart = await getCartSummary();
    updateCartCount(cart.count);
    if (cart.endedDeals) showToast("A Fast Finger deal in your cart ended or sold out, so it was removed.");
    else if (cart.endedOffers) showToast("A special price in your cart expired or was already used, so it was removed.");
    if (!cart.items.length) {
      target.innerHTML = `<div class="empty-state"><h2>Your cart is empty.</h2>
        <p>Browse the marketplace and add the items you love. No account is needed yet.</p>
        <button class="primary-button" type="button" data-page-link="home">Browse products</button></div>`;
      return;
    }
    const rowHTML = item => `
      <article class="cart-row">
        ${item.image
          ? `<img src="${escapeHTML(imageURL(item.image))}" alt="${escapeHTML(item.name)}" loading="lazy" data-hide-broken>`
          : '<div class="cart-thumb">✦</div>'}
        <div class="cart-item-copy">
          <h3>${escapeHTML(item.name)}</h3>
          <p>${formatPrice(item.price)} each · ${escapeHTML(item.store_name || "Trader")}${item.kind !== "deal" ? (item.fee > 0 ? (item.dyn || (typeof countryList !== "undefined" && countryList && (countryList.find(c => c.code === ((currentUser && currentUser.country) || "ng")) || {}).domestic_card && !item.crossBorder) ? " · Paid delivery" : " · Delivery " + formatPrice(item.fee)) : " · Free delivery") : ""}</p>
          ${item.kind === "offer" ? `<span class="cart-deal-tag">💬 Agreed price · valid until ${escapeHTML(formatDate(item.ends_at))} · up to ${item.max_quantity}</span>` : ""}
          ${item.kind === "deal" ? `<span class="cart-deal-tag">⚡ Fast Finger deal · ends ${escapeHTML(formatDate(item.ends_at))}</span>` : ""}
          <div class="cart-actions">
            <button class="qty-button" type="button" data-cart-quantity="${item.key}" data-quantity="${item.quantity - 1}">−</button>
            <span>${item.quantity}</span>
            <button class="qty-button" type="button" data-cart-quantity="${item.key}" data-quantity="${item.quantity + 1}">+</button>
            <button class="remove-button" type="button" data-remove-cart="${item.key}">Remove</button>
          </div>
        </div>
        <strong class="cart-line-total">${formatPrice(item.line_total)}</strong>
      </article>`;
    // group by shop: each shop shows its own delivery fee (charged once per shop)
    const groups = new Map();
    const shopNames = {};
    cart.items.forEach(item => { if (item.shop && item.kind === "product") shopNames[item.shop] = item.store_name; });
    cart.items.forEach(item => {
      const id = item.kind === "deal" ? "deals" : item.shop || "other";
      if (!groups.has(id)) groups.set(id, []);
      groups.get(id).push(item);
    });
    const rows = [...groups.entries()].map(([id, list]) => {
      const name = id === "deals" ? "⚡ Fast Finger deals" : shopNames[id] || list[0].store_name || "Trader";
      const fee = id === "deals" || !cart.shopFee ? 0 : cart.shopFee[id] || 0;
      const head = id === "deals" ? "" : `<p class="cart-group-head"><strong>${escapeHTML(name)}</strong><span>${cart.shopDynamic && cart.shopDynamic[id] ? "Delivery priced at checkout" : fee > 0 ? "Delivery " + formatPrice(fee) : "Free delivery"}</span></p>`;
      return `<section class="cart-group">${head || `<p class="cart-group-head"><strong>${name}</strong></p>`}${list.map(rowHTML).join("")}</section>`;
    }).join("");
    target.innerHTML = `<div class="cart-list">${rows}</div>
      <div class="cart-summary"><span>Subtotal <strong>${formatPrice(cart.subtotal)}</strong>
          <small class="cart-delivery-line">Delivery <strong>${cart.pendingDelivery ? (cart.delivery > 0 ? formatPrice(cart.delivery) + " + at checkout" : "At checkout") : cart.delivery > 0 ? formatPrice(cart.delivery) : "Free"}</strong> · Total <strong>${formatPrice(cart.total)}</strong></small></span>
        <button class="primary-button" id="checkout-button" type="button">Proceed to checkout</button></div>
      <p class="muted">You can shop as a guest. A buyer account is required only when you proceed to checkout. Payment is handled securely by Paystack.</p>`;
  } catch (error) {
    target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`;
  }
}
