"use strict";
/* ============================================================================
   navigation.js — switching between screens ("pages") without reloading the site.
   ============================================================================ */

let activePage = "home";

/* ----------------------------------------------------------------------------
   Back-button history. Every in-app move records the screen it left; the arrow on a
   sub-screen pops that record, so it always returns to where the person really came
   from (not to a fixed screen). Screens whose content depends on an id (a product, a
   shop) are re-opened with the same id.
   ---------------------------------------------------------------------------- */
const navStack = [];            // earlier screens, newest last: { page, scroll, restore? }
let navRestoring = false;      // true while going back, so the trip itself is not recorded
let openProductId = null;      // the product / shop currently shown (set by openProduct / openStore)
let openStoreName = null;
let openDealId = null;         // the Fast Finger deal currently shown

function currentNavEntry() {
  const entry = { page: activePage, scroll: window.scrollY };
  if (activePage === "product" && openProductId !== null) { const id = openProductId; entry.restore = () => openProduct(id); }
  if (activePage === "deal" && openDealId !== null) { const id = openDealId; entry.restore = () => openDeal(id); }
  if (activePage === "store" && openStoreName) { const name = openStoreName; entry.restore = () => openStore(name); }
  return entry;
}

function pushNav(entry) {
  const top = navStack[navStack.length - 1];
  if (top && top.page === entry.page && !entry.restore) return;   // never stack the same plain screen twice in a row
  navStack.push(entry);
  if (navStack.length > 40) navStack.shift();
}

/** The arrow on a sub-screen. `fallback` is used only when there is no earlier screen (e.g. a shared link). */
function goBack(fallback = "home") {
  let entry = navStack.pop();
  while (entry && entry.page === activePage && !entry.restore) entry = navStack.pop();   // skip a screen we are already on
  navRestoring = true;
  try {
    if (!entry) showPage(fallback, { noHistory: true });
    else if (entry.restore) entry.restore();
    else showPage(entry.page, { restoreScroll: entry.scroll });
  } finally { navRestoring = false; }
}

/* Which bottom-menu tab each screen belongs to (so the right tab stays highlighted). */
const ACCOUNT_TAB_PAGES = new Set(["account", "wishlist", "saved", "chat", "settings", "trader-dashboard", "trader-finance", "trader-management", "trader-notifications", "trader-away", "trader-quick", "trader-products", "trader-orders", "trader-fulfilled", "orders", "admin", "activity", "liked", "following"]);
const HOME_TAB_PAGES = new Set(["home", "services", "product", "store"]);

/* Screens that use the flat "trader layout" (see the TRADER LAYOUT block at the end of style.css). */
const TRADER_LAYOUT_PAGES = new Set(["trader-dashboard", "trader-finance", "trader-management", "trader-away", "trader-quick", "saved", "trader-notifications", "trader-products", "trader-orders", "trader-fulfilled", "store", "settings", "activity", "orders", "notifications", "liked", "following", "account"]);

function tabFor(page) {
  if (page === "deal") return "deals";
  if (ACCOUNT_TAB_PAGES.has(page)) return "account";
  if (HOME_TAB_PAGES.has(page)) return "home";
  return page;
}

/**
 * Show one screen and hide the others.
 * options.restoreScroll — jump back to this scroll position instead of scrolling to the top.
 */
function showPage(name, options = {}) {
  // A trader who taps "Account" lands on the add-item screen; account details live under Settings.
  if (name === "account" && currentUser && currentUser.role === "trader") name = "trader-dashboard";
  // Remember the screen we are leaving, so the back arrow can return to it. Bottom-menu tabs start a fresh trail.
  if (options.root) navStack.length = 0;
  else if (!navRestoring && !options.noHistory && name !== activePage) pushNav(currentNavEntry());
  activePage = name;
  if (name !== "chat") document.body.classList.remove("chat-thread-open");   // never leave the bottom menu hidden after a chat
  document.body.classList.add("trader-layout");   // the flat "trader" look now applies to every screen
  stopDealTimer();                       // the Fast Finger countdown only runs while its screen is open

  document.querySelectorAll(".page-panel").forEach(panel => {
    const isActive = panel.dataset.page === name;
    panel.hidden = !isActive;
    panel.classList.toggle("is-active", isActive);
  });
  document.querySelectorAll("[data-page-link]").forEach(link => {
    link.classList.toggle("is-current", tabFor(link.dataset.pageLink) === tabFor(name));
  });

  // Screens that load their content when opened:
  if (name === "cart") renderCart();
  if (name === "orders") renderOrders();
  if (name === "account") renderAccount();
  if (name === "settings") renderSettings();
  if (name === "trader-dashboard") loadTraderDashboard();
  if (name === "trader-finance") loadTraderFinance();
  if (name === "trader-management") loadTraderManagement();
  if (name === "trader-notifications") loadTraderNotificationsPage();
  if (name === "trader-away" && typeof loadShopStatus === "function") loadShopStatus();
  if (name === "trader-quick" && typeof loadQuickReplies === "function") loadQuickReplies();
  if (name === "trader-products") loadOwnedProducts();
  if (name === "trader-orders" || name === "trader-fulfilled") loadTraderOrders();
  if (name === "trader-orders" && typeof loadTraderShipments === "function") loadTraderShipments();
  if (name === "deals") renderDeals();
  if (name === "admin") renderAdmin();
  if (name === "activity") loadActivity();
  if (name === "notifications") loadNotificationsPage();
  if (name === "liked") loadLikedPage();
  if (name === "saved") loadSavedPage();
  if (name === "following") loadFollowingPage();
  if (name === "services" && typeof onServicesOpen === "function") onServicesOpen();
  if (name === "wishlist" && typeof onWishlistOpen === "function") onWishlistOpen();
  if (typeof syncModeSwitch === "function") syncModeSwitch(name);

  if (options.restoreScroll !== undefined) window.scrollTo(0, options.restoreScroll);
  else window.scrollTo({ top: 0, behavior: "smooth" });
}

/* Wishlist and Collection open from Account (buyers) or from the More tab (traders): Back returns to where the person came from. */
document.addEventListener("click", event => {
  if (!event.target.closest?.("[data-back-account]")) return;
  showPage(typeof currentUser !== "undefined" && currentUser && currentUser.role === "trader" ? "trader-management" : "account");
});
