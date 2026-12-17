"use strict";
/* ============================================================================
   countries.js — the country picker with its phone code ("NG +234 | 801 234 5678").
   The server turns country + number into one international number and decides the shopper's currency from the country.
   ============================================================================ */
let countryList = null;

async function loadCountries() {
  if (countryList) return countryList;
  try { countryList = (await apiRequest("/api/countries")).countries || []; } catch (_) { countryList = []; }
  if (!countryList.length) countryList = [{ code: "ng", name: "Nigeria", dial: "234", currency: "NGN", symbol: "₦" }];
  return countryList;
}

/** The two inputs: a country/code select and the number. `prefix` makes the ids ("auth" → auth-country, auth-national). */
function phoneFieldsHTML(prefix, { country = "ng", national = "", locked = false, label = "Country and phone number" } = {}) {
  const options = (countryList || [{ code: "ng", name: "Nigeria", dial: "234" }])
    .map(c => `<option value="${escapeHTML(c.code)}" ${c.code === country ? "selected" : ""}>${escapeHTML(c.code.toUpperCase())} +${escapeHTML(c.dial)} · ${escapeHTML(c.name)}</option>`).join("");
  return `<label for="${prefix}-national">${escapeHTML(label)}</label>
    <div class="phone-row">
      <select id="${prefix}-country" class="phone-code" aria-label="Country and phone code" ${locked ? "disabled" : ""}>${options}</select>
      <input id="${prefix}-national" type="tel" inputmode="tel" autocomplete="tel-national" maxlength="20" placeholder="801 234 5678" value="${escapeHTML(national)}">
    </div>
    ${locked ? '<small class="muted">A shop stays in the country it was opened in.</small>' : ""}`;
}

/** An international number "+233244123456" back into the part after the country's code. */
function nationalPart(phone, country) {
  const entry = (countryList || []).find(c => c.code === country);
  const digits = String(phone || "").replace(/\D/g, "");
  if (!entry || !String(phone || "").startsWith("+") || !digits.startsWith(entry.dial)) return String(phone || "");
  return digits.slice(entry.dial.length);
}

/** Fill the sign-up form's phone box (it is rebuilt when the list arrives). */
async function initSignupPhone() {
  const box = document.getElementById("auth-phone-box");
  if (!box) return;
  await loadCountries();
  const keep = document.getElementById("auth-country")?.value || "ng";
  const typed = document.getElementById("auth-national")?.value || "";
  box.innerHTML = phoneFieldsHTML("auth", { country: keep, national: typed, label: "Country and phone number (optional)" });
}

document.addEventListener("DOMContentLoaded", initSignupPhone);
