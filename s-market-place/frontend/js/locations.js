"use strict";
/* ============================================================================
   locations.js — one location picker used for buyer addresses and the trader's collection address.
   GPS or address search, a draggable pin on the map, and editable address fields.
   Real coordinates are always sent along with the written address.
   ============================================================================ */

let mapsConfig = null;
let mapsScriptPromise = null;

async function getMapsConfig() {
  if (!mapsConfig) {
    try { mapsConfig = await apiRequest("/api/locations/config"); } catch (_) { mapsConfig = { maps_enabled: false, browser_key: "", country: "ng" }; }
  }
  return mapsConfig;
}

function loadGoogleMaps(key) {
  if (window.google && window.google.maps) return Promise.resolve();
  if (!mapsScriptPromise) {
    mapsScriptPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(key)}&v=weekly&loading=async`;
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => { mapsScriptPromise = null; reject(new Error("The map could not load.")); };
      document.head.appendChild(script);
    });
  }
  return mapsScriptPromise;
}

/** TomTom and Mapbox pictures are drawn with Leaflet (kept on our own server, so no extra script address is trusted). */
let leafletPromise = null;
function loadLeaflet() {
  if (window.L) return Promise.resolve();
  if (!leafletPromise) {
    leafletPromise = new Promise((resolve, reject) => {
      const css = document.createElement("link");
      css.rel = "stylesheet"; css.href = "vendor/leaflet/leaflet.css";
      document.head.appendChild(css);
      const script = document.createElement("script");
      script.src = "vendor/leaflet/leaflet.js";
      script.onload = () => { window.L.Icon.Default.prototype.options.imagePath = "vendor/leaflet/images/"; resolve(); };
      script.onerror = () => { leafletPromise = null; reject(new Error("The map could not load.")); };
      document.head.appendChild(script);
    });
  }
  return leafletPromise;
}

const COUNTRY_CENTRES = { ng: [6.5244, 3.3792], gh: [5.6037, -0.187], ke: [-1.2921, 36.8219], za: [-26.2041, 28.0473], bj: [6.3703, 2.3912], tg: [6.1725, 1.2314], ci: [5.36, -4.0083], sn: [14.7167, -17.4677], cm: [3.848, 11.5021], ug: [0.3476, 32.5825], tz: [-6.7924, 39.2083], rw: [-1.9441, 30.0619], et: [9.03, 38.74], zm: [-15.3875, 28.3228], zw: [-17.8252, 31.0335], bw: [-24.6282, 25.9231], eg: [30.0444, 31.2357], ma: [33.5731, -7.5898], gb: [51.5072, -0.1276], ie: [53.3498, -6.2603], fr: [48.8566, 2.3522], de: [52.52, 13.405], us: [38.9072, -77.0369], ca: [45.4215, -75.6972], in: [28.6139, 77.209], ae: [25.2048, 55.2708] };
const LOCATION_FIELDS = ["address", "area", "city", "state", "landmark"];

/**
 * Open the picker. Resolves with the chosen details, or null if cancelled.
 * options: { title, initial, withContact (name+phone), contactLabels, withLabel, withNotes, button }
 */
async function pickLocation(options = {}) {
  const initial = options.initial || {};
  const cfg = await getMapsConfig();
  const hasMap = cfg.maps_enabled && ((cfg.provider === "google" && cfg.google_browser_key) || cfg.tiles_url);
  const v = key => escapeHTML(initial[key] == null ? "" : String(initial[key]));
  const field = (id, label, extra = "") => `<label class="loc-field" for="loc-${id}">${label}<input id="loc-${id}" type="text" autocomplete="off" value="${v(id)}" ${extra}></label>`;
  const html = `<h2 id="ui-modal-title">${escapeHTML(options.title || "Choose location")}</h2>
    <div class="loc-picker">
      <div class="loc-search">
        <input id="loc-search" type="search" placeholder="Search your address" autocomplete="off" aria-label="Search address" ${cfg.maps_enabled ? "" : "disabled"}>
        <button type="button" class="outline-button" id="loc-gps">📍 Use my location</button>
        <ul id="loc-suggestions" class="loc-suggestions" hidden></ul>
      </div>
      ${hasMap ? `<div class="loc-map-wrap" id="loc-map-wrap">
        <div class="loc-full-bar"><button type="button" class="loc-back" id="loc-full-back" aria-label="Back to the form">← Back</button><strong>Pick the exact spot</strong></div>
        <div id="loc-map" class="loc-map" aria-label="Map. Tap or drag the pin to the exact spot."></div>
        <button type="button" class="loc-map-btn loc-full-btn" id="loc-full" aria-label="Open the map full screen">⛶ Full view</button>
        <button type="button" class="loc-map-btn loc-locate-btn" id="loc-locate" aria-label="Go to my location">🎯</button>
        <div class="loc-full-foot"><p id="loc-full-status" role="status"></p><button type="button" class="primary-button" id="loc-full-done">Use this spot</button></div>
      </div><p class="muted loc-hint">Tap the map or drag the pin to the exact spot. Use “Full view” for a bigger map.</p>` : ""}
      <p class="loc-status" id="loc-status" role="status">${initial.latitude != null ? "Location set. You can still adjust it." : "Choose a suggestion, use GPS or move the pin so we know exactly where it is."}</p>
      ${options.withLabel ? field("label", "Name this address (Home, Office…)", 'maxlength="40"') : ""}
      ${options.withContact ? field("name", options.contactLabels?.name || "Full name", 'maxlength="120"') + field("phone", options.contactLabels?.phone || "Phone number", 'maxlength="30" inputmode="tel"') : ""}
      ${field("address", "Building number and street", 'maxlength="300"')}
      ${field("area", "Area", 'maxlength="120"')}
      ${field("city", "City", 'maxlength="80"')}
      ${field("state", "State", 'maxlength="80"')}
      ${field("landmark", "Nearby landmark (optional)", 'maxlength="160"')}
      ${options.withNotes ? `<label class="loc-field" for="loc-notes">Notes for the courier (optional)<input id="loc-notes" type="text" maxlength="300" value="${v("pickup_notes")}"></label>` : ""}
    </div>
    <p class="ui-error" role="alert"></p>
    <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>${escapeHTML(options.button || "Save location")}</button></div>`;

  const scopeCountry = options.country || (typeof currentUser !== "undefined" && currentUser && currentUser.country) || cfg.country || "ng";   // searches and pins stay inside this country
  const state = { latitude: initial.latitude ?? null, longitude: initial.longitude ?? null, place_id: initial.place_id || "", geo_source: initial.geo_source && initial.geo_source !== "none" ? initial.geo_source : "pin", country: initial.country || scopeCountry };
  const el = id => document.getElementById("loc-" + id);
  const setStatus = text => { const s = el("status"), f = el("full-status"); if (s) s.textContent = text; if (f) f.textContent = text; };

  const result = uiDialog(html, () => {
    const val = id => (el(id) ? el(id).value.trim() : "");
    if (state.latitude == null) { setDialogError("Please choose a suggestion, use GPS or move the pin first."); return undefined; }
    for (const [id, label] of [["address", "street"], ["city", "city"], ["state", "state"]]) if (!val(id)) { setDialogError(`Please fill in the ${label}.`); return undefined; }
    if (options.withContact && (!val("name") || val("phone").length < 6)) { setDialogError("Please add a name and a phone number."); return undefined; }
    return { ...Object.fromEntries(LOCATION_FIELDS.map(id => [id, val(id)])), label: val("label"), name: val("name"), phone: val("phone"), pickup_notes: val("notes"),
             latitude: state.latitude, longitude: state.longitude, place_id: state.place_id, geo_source: state.geo_source, country: state.country };
  });

  let map = null;
  const applyLocation = (loc, { moveMap = true } = {}) => {
    LOCATION_FIELDS.forEach(id => { if (el(id) && (loc[id] || id === "landmark" || id === "area")) el(id).value = loc[id] || ""; });
    state.latitude = loc.latitude; state.longitude = loc.longitude; state.place_id = loc.place_id || ""; state.geo_source = loc.geo_source || "pin";
    if (loc.country) state.country = loc.country;
    setStatus(loc.formatted ? `Selected: ${loc.formatted}` : "Pin placed. Check the address below.");
    if (moveMap && map) map.moveTo(loc.latitude, loc.longitude);
  };
  const reverse = async (lat, lng, source) => {
    setStatus("Finding the address…");
    try { applyLocation((await apiRequest(`/api/locations/reverse?lat=${lat}&lng=${lng}&source=${source}&country=${scopeCountry}`)).location, { moveMap: false }); }
    catch (error) { state.latitude = lat; state.longitude = lng; state.geo_source = source; setStatus(`${error.message} The pin is saved. Please type the address.`); }
  };

  // map with a draggable pin
  const mapFailed = () => { const box = el("map"); if (box) box.outerHTML = '<p class="muted">The map could not load. You can still use search, GPS or type the address.</p>'; };
  const startPoint = () => state.latitude != null ? { lat: state.latitude, lng: state.longitude } : ((c) => ({ lat: c[0], lng: c[1] }))(COUNTRY_CENTRES[scopeCountry] || COUNTRY_CENTRES.ng);
  const onPin = (lat, lng) => reverse(lat, lng, "pin");
  if (hasMap && cfg.provider === "google") {
    loadGoogleMaps(cfg.google_browser_key).then(() => {
      const box = el("map"); if (!box) return;
      const start = startPoint();
      const g = new google.maps.Map(box, { center: start, zoom: state.latitude != null ? 17 : 11, disableDefaultUI: true, zoomControl: true, gestureHandling: "greedy" });
      const m = new google.maps.Marker({ map: g, position: start, draggable: true });
      map = { moveTo: (lat, lng) => { m.setPosition({ lat, lng }); g.panTo({ lat, lng }); g.setZoom(17); },
              resize: () => { const c = g.getCenter(); google.maps.event.trigger(g, "resize"); g.setCenter(c); } };
      m.addListener("dragend", () => { const p = m.getPosition(); onPin(p.lat(), p.lng()); });
      g.addListener("click", event => { m.setPosition(event.latLng); onPin(event.latLng.lat(), event.latLng.lng()); });
    }).catch(mapFailed);
  } else if (hasMap) {
    loadLeaflet().then(() => {
      const box = el("map"); if (!box) return;
      const start = startPoint();
      const lf = window.L.map(box, { center: [start.lat, start.lng], zoom: state.latitude != null ? 17 : 11, zoomControl: true, attributionControl: true });
      window.L.tileLayer(cfg.tiles_url, { maxZoom: cfg.max_zoom || 18, attribution: cfg.attribution || "" }).addTo(lf);
      const m = window.L.marker([start.lat, start.lng], { draggable: true }).addTo(lf);
      map = { moveTo: (lat, lng) => { m.setLatLng([lat, lng]); lf.setView([lat, lng], 17); },
              resize: () => { lf.invalidateSize(); lf.panTo(m.getLatLng()); } };
      m.on("dragend", () => { const p = m.getLatLng(); onPin(p.lat, p.lng); });
      lf.on("click", event => { m.setLatLng(event.latlng); onPin(event.latlng.lat, event.latlng.lng); });
      setTimeout(() => lf.invalidateSize(), 250);          // the map sits inside a pop-up that has just opened
    }).catch(mapFailed);
  }

  // search suggestions
  let timer = null, token = Math.random().toString(36).slice(2);
  const list = el("suggestions");
  const search = el("search");
  if (search) search.addEventListener("input", () => {
    clearTimeout(timer);
    const q = search.value.trim();
    if (q.length < 3) { list.hidden = true; return; }
    timer = setTimeout(async () => {
      try {
        const { suggestions } = await apiRequest(`/api/locations/search?q=${encodeURIComponent(q)}&token=${token}&country=${scopeCountry}`);
        list.innerHTML = suggestions.map(s => `<li><button type="button" data-loc-pick="${escapeHTML(s.place_id)}">${escapeHTML(s.text)}</button></li>`).join("") || '<li class="muted">No matches. Move the pin or type the address.</li>';
        list.hidden = false;
      } catch (error) { setStatus(error.message); list.hidden = true; }
    }, 350);
  });
  if (list) list.addEventListener("click", async event => {
    const b = event.target.closest("[data-loc-pick]");
    if (!b) return;
    list.hidden = true;
    setStatus("Getting the location…");
    try { applyLocation((await apiRequest(`/api/locations/place?place_id=${encodeURIComponent(b.dataset.locPick)}&country=${scopeCountry}`)).location); token = Math.random().toString(36).slice(2); }
    catch (error) { setStatus(error.message); }
  });

  // GPS
  const useGps = () => {
    if (!navigator.geolocation) { setStatus("This device cannot share its location. Search or type your address instead."); return; }
    setStatus("Waiting for your location… please allow access.");
    navigator.geolocation.getCurrentPosition(
      async pos => {
        const { latitude, longitude, accuracy } = pos.coords;
        if (map) map.moveTo(latitude, longitude);
        await reverse(latitude, longitude, "gps");
        /* computers often give a rough location from the internet connection, sometimes hundreds of km away: tell the user to fix the pin */
        if (accuracy > 3000) setStatus(`Your device only gave an approximate location (about ${Math.round(accuracy / 1000)} km wide). Please drag the pin to your exact address, otherwise delivery may be refused as too far.`);
      },
      () => setStatus("We could not get your location. Allow location access in your browser, or search for your address."),
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 30000 });
  };
  el("gps").addEventListener("click", useGps);
  if (el("locate")) el("locate").addEventListener("click", useGps);

  // Full view: the map takes the whole screen, with a Back button at the top left. It is moved to <body> while open, because
  // the pop-up card has an animation that would otherwise trap "fixed" positioning inside the card.
  const wrap = el("map-wrap");
  if (wrap) {
    const home = document.createComment("map"); let isFull = false;
    const onKey = event => { if (event.key === "Escape") { event.stopImmediatePropagation(); event.preventDefault(); closeFull(); } };
    const settle = () => { if (map) { map.resize(); setTimeout(map.resize, 220); } };
    const openFull = () => {
      if (isFull) return;
      isFull = true;
      wrap.before(home);
      document.body.appendChild(wrap);
      wrap.classList.add("is-full");
      document.body.classList.add("loc-full-open");
      document.addEventListener("keydown", onKey, true);
      el("full-back").focus({ preventScroll: true });
      settle();
    };
    function closeFull() {
      if (!isFull) return;
      isFull = false;
      document.removeEventListener("keydown", onKey, true);
      wrap.classList.remove("is-full");
      document.body.classList.remove("loc-full-open");
      if (home.parentNode) { home.replaceWith(wrap); }
      settle();
      el("full") && el("full").focus({ preventScroll: true });
    }
    el("full").addEventListener("click", openFull);
    el("full-back").addEventListener("click", closeFull);
    el("full-done").addEventListener("click", closeFull);
    // if the pop-up is closed (Save / Cancel) while full view is somehow open, put everything away
    result.finally(() => { if (isFull) { document.removeEventListener("keydown", onKey, true); document.body.classList.remove("loc-full-open"); } wrap.remove(); home.remove(); });
  }

  return result;
}
