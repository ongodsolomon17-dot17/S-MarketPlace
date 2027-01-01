"use strict";
/* ============================================================================
   utils.js — small helpers used by every other file.
   (Scripts are loaded in order by index.html: utils → api → navigation → cart →
    products → auth → seller → orders → main.)
   ============================================================================ */

let toastTimeout;
const THEME_PREFERENCE_KEY = "smpTheme";

function getThemePreference() {
  try {
    const saved = localStorage.getItem(THEME_PREFERENCE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch (_) { /* fall through to the system setting */ }
  // Nothing chosen yet: follow the phone / computer's own light or dark setting.
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function applyThemePreference(theme = getThemePreference()) {
  const selectedTheme = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = selectedTheme;
  document.documentElement.style.colorScheme = selectedTheme;
  return selectedTheme;
}

function themeChoice() {                       // what the person picked: "light", "dark" or "auto" (follow the device)
  try { const saved = localStorage.getItem(THEME_PREFERENCE_KEY); if (saved === "light" || saved === "dark") return saved; } catch (_) { /* auto */ }
  return "auto";
}

function saveThemePreference(theme) {
  if (theme === "auto") { try { localStorage.removeItem(THEME_PREFERENCE_KEY); } catch (_) { /* fine */ } applyThemePreference(); return getThemePreference(); }
  const selectedTheme = theme === "light" ? "light" : "dark";
  try {
    localStorage.setItem(THEME_PREFERENCE_KEY, selectedTheme);
  } catch (_) {
    // Keep the current page theme if browser storage is unavailable.
  }
  applyThemePreference(selectedTheme);
}

// If the system theme changes while the user has not picked one, follow it live.
try {
  window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
    let saved = null; try { saved = localStorage.getItem(THEME_PREFERENCE_KEY); } catch (_) {}
    if (!saved) applyThemePreference();
  });
} catch (_) { /* older browsers: no live updates */ }

/** Escape text before putting it into HTML, so user-written text can never inject code. */
function escapeHTML(value) {
  const replacements = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return String(value ?? "").replace(/[&<>"']/g, char => replacements[char]);
}

/** Show prices in Nigerian naira, e.g. ₦12,500.00 */
const COUNTRY_CURRENCY = { ng: "NGN", gh: "GHS", ke: "KES", za: "ZAR", tz: "TZS", ug: "UGX", rw: "RWF", et: "ETB", eg: "EGP", ma: "MAD", sn: "XOF", ci: "XOF", cm: "XAF", bj: "XOF", tg: "XOF", zm: "ZMW", zw: "USD", bw: "BWP", gb: "GBP", us: "USD", ca: "CAD", ie: "EUR", fr: "EUR", de: "EUR", ae: "AED", in: "INR" };
const ZERO_DECIMAL_CURRENCIES = ["UGX", "RWF", "XOF", "XAF"];

/** The money the signed-in shopper sees: their own country's currency (naira when nobody is signed in). */
function shopperCurrency() {
  const user = typeof currentUser !== "undefined" ? currentUser : null;
  return COUNTRY_CURRENCY[(user && user.country) || "ng"] || "NGN";
}

const CURRENCY_SYMBOL = { NGN: "₦", GHS: "GH₵", KES: "KSh", ZAR: "R", TZS: "TSh", UGX: "USh", RWF: "FRw", ETB: "Br", EGP: "E£", MAD: "MAD", XOF: "CFA", XAF: "FCFA", ZMW: "ZK", USD: "$", BWP: "P", GBP: "£", CAD: "CA$", EUR: "€", AED: "AED", INR: "₹" };

/** The symbol of the signed-in member's own currency (₦ for Nigeria, GH₵ for Ghana…). */
function currencySymbol(currency) { return CURRENCY_SYMBOL[currency || shopperCurrency()] || (currency || shopperCurrency()); }

/** Compact money for charts: GH₵1.2m, ₦40k */
function compactMoney(amount) {
  const value = Number(amount) || 0, symbol = currencySymbol();
  if (value >= 1000000) return `${symbol}${(value / 1000000).toLocaleString("en", { maximumFractionDigits: 1 })}m`;
  if (value >= 1000) return `${symbol}${(value / 1000).toLocaleString("en", { maximumFractionDigits: 1 })}k`;
  return `${symbol}${Math.round(value).toLocaleString("en")}`;
}

/** Static form labels say "₦": swap in the member's own symbol (runs after screens draw; Nigeria's delivery engine screens are left alone). */
let relabelTimer = null;
function relabelCurrency() {
  const symbol = currencySymbol();
  if (symbol === "₦") return;
  document.querySelectorAll("label, .ui-icon, .shortcut-icon, small, p.auth-intro").forEach(el => {
    if (el.closest('[id^="admin-pane-"]') || !el.textContent.includes("₦")) return;
    el.childNodes.forEach(n => { if (n.nodeType === 3 && n.nodeValue.includes("₦")) n.nodeValue = n.nodeValue.replaceAll("₦", symbol); });
  });
  document.querySelectorAll('[placeholder*="₦"]').forEach(el => { if (!el.closest('[id^="admin-pane-"]')) el.placeholder = el.placeholder.replaceAll("₦", symbol); });
}
document.addEventListener("DOMContentLoaded", () => {
  new MutationObserver(() => { clearTimeout(relabelTimer); relabelTimer = setTimeout(relabelCurrency, 150); }).observe(document.body, { childList: true, subtree: true });
});

/** Show prices in the shopper's currency, e.g. ₦12,500.00 or GH₵120.00 */
function formatPrice(value, currency) {
  const code = currency || shopperCurrency();
  const digits = ZERO_DECIMAL_CURRENCIES.includes(code) ? 0 : 2;
  const symbol = CURRENCY_SYMBOL[code] || code;
  const number = new Intl.NumberFormat(code === "NGN" ? "en-NG" : "en", { minimumFractionDigits: digits === 0 ? 0 : 2, maximumFractionDigits: digits }).format(Number(value || 0));
  return `${symbol}${/^[A-Za-z]{2,}/.test(symbol) ? " " : ""}${number}`;
}

/** The price a shopper pays for a product: converted when the shop is in another country. */
function shopPrice(item) { return item && item.cross_border && item.buyer_price != null ? Number(item.buyer_price) : Number(item.price); }
function shopOriginalPrice(item) { return item && item.cross_border && item.buyer_original_price != null ? Number(item.buyer_original_price) : item.original_price; }

/** Show a date/time from the server in a friendly way. */
function formatDate(value) {
  return value ? new Date(value).toLocaleString("en-NG", { dateStyle: "medium", timeStyle: "short" }) : "";
}

/** Show a short message at the bottom of the screen after an action. */
function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.add("is-visible");
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => toast.classList.remove("is-visible"), 2800);
}

/** Turn a stored image value into a usable URL (uploaded https links, or files kept in /images). */
function imageURL(value) {
  if (!value) return "";
  return value.startsWith("http") ? value : `/images/${value.replace(/^images\//, "")}`;
}

/* ----------------------------------------------------------------------------
   Prices, stock labels and the "price slash" calculator
   ---------------------------------------------------------------------------- */

/** Percent taken off, e.g. (200000, 140000) → 30. Returns 0 when there is no real discount. */
function discountPercent(original, price) {
  original = Number(original);
  price = Number(price);
  if (!(original > 0) || !(price < original)) return 0;
  return Math.round(((original - price) / original) * 100);
}

/**
 * The price as HTML. With a price slash it shows:  ~~₦200,000.00~~  ₦140,000.00  [30% OFF]
 * Works for products and Fast Finger deals (anything with price / original_price).
 */
function priceHTML(item) {
  const now = shopPrice(item), was = shopOriginalPrice(item);
  const price = `<strong class="price">${formatPrice(now)}</strong>`;
  const tag = item.cross_border ? `<small class="ships-from">✈ Ships from ${escapeHTML(item.ships_from || "abroad")}</small>` : "";
  if (item.cross_border) return `<span class="price-cross">${!was || Number(was) <= Number(now) ? price : `<span class="price-block"><span class="price-old">${formatPrice(was)}</span>${price}<span class="off-badge">${item.discount_percent || discountPercent(was, now)}% OFF</span></span>`}${tag}</span>`;
  if (!was || Number(was) <= Number(now)) return price + tag;
  const percent = item.discount_percent || discountPercent(was, now);
  return `<span class="price-block"><span class="price-old">${formatPrice(was)}</span>${price}<span class="off-badge">${percent}% OFF</span></span>${tag}`;
}

/** The small "-30%" ribbon on a picture (empty text when there is no price slash). */
function ribbonHTML(item) {
  if (!item.original_price || Number(item.original_price) <= Number(item.price)) return "";
  return `<span class="off-ribbon">-${item.discount_percent || discountPercent(item.original_price, item.price)}%</span>`;
}

/**
 * What to say about the stock. When the trader chose to hide the quantity the server sends
 * stock = null, so we only say "In stock".
 */
function stockLabel(product) {
  if (!product.available) return "Sold out";
  return product.stock === null || product.stock === undefined ? "In stock" : `Available · ${Number(product.stock)} left`;
}

/** Seconds → "02:15:30" (or "15:30" under an hour). */
function formatCountdown(totalSeconds) {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const pad = number => String(number).padStart(2, "0");
  return hours > 0 ? `${pad(hours)}:${pad(minutes)}:${pad(seconds % 60)}` : `${pad(minutes)}:${pad(seconds % 60)}`;
}

/*
 * The "price slash" calculator used by BOTH the product editor and the deal form.
 * Each group has three elements whose ids start with the same prefix:
 *     <prefix>-original   the original price
 *     <prefix>-percent    the percent off
 *     <prefix>-preview    a line that shows the resulting price
 */

/** Read the group and work out the selling price. Returns { price, original, percent, error }. */
function readSlash(prefix) {
  const original = Number(document.getElementById(`${prefix}-original`).value);
  const percent = Number(document.getElementById(`${prefix}-percent`).value);
  if (!(original > 0)) return { error: "Enter the original price." };
  if (!(percent >= 1 && percent <= 95)) return { error: "Enter a discount between 1% and 95%." };
  const price = Math.round(original * (100 - percent)) / 100;   // 2 decimal places
  return { price, original, percent };
}

/** Update the preview line as the trader types. */
function refreshSlashPreview(prefix) {
  const preview = document.getElementById(`${prefix}-preview`);
  const result = readSlash(prefix);
  preview.textContent = result.error
    ? "Enter the original price and the percent off to see the new price."
    : `${result.percent}% off ${formatPrice(result.original)} = ${formatPrice(result.price)}`;
}

/* ----------------------------------------------------------------------------
   Loading big helper scripts only when they are needed
   ---------------------------------------------------------------------------- */
const loadedScripts = {};

/** Load a script file once, on demand (the QR libraries are large, so they are not loaded for every visitor). */
function loadScript(src) {
  if (!loadedScripts[src]) {
    loadedScripts[src] = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = src;
      script.onload = resolve;
      script.onerror = () => { delete loadedScripts[src]; reject(new Error("Could not load the QR tools. Check your connection and try again.")); };
      document.head.appendChild(script);
    });
  }
  return loadedScripts[src];
}

/** Grey placeholder cards shown while a list loads (calmer than a "Loading…" line, and the page does not jump). */
function skeletonHTML(count = 3) {
  return `<div class="skeleton-list" aria-busy="true" aria-label="Loading">${Array.from({ length: count }, () =>
    '<div class="skeleton-card"><span class="skeleton-line w60"></span><span class="skeleton-line w90"></span><span class="skeleton-line w40"></span></div>').join("")}</div>`;
}
