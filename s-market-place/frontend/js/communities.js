/* Communities: find traders by place and shop type (see backend/routes/communities.py).
   Screens: main (state, search, near you, shop types) -> shop type page / area community page. Traders also get "Your communities"
   and a Join form. Shoppers only ever see a shop's AREA; the address and pin a trader gives stay private. No group chat. */
const comm = { screen: "main", state: "", main: null, mine: null, area: null, type: null, tab: "shops", q: "", allTypes: false, offset: 0, ticket: 0, timer: null };
const commEsc = value => escapeHTML(String(value ?? ""));
const commIsTrader = () => typeof currentUser !== "undefined" && currentUser && currentUser.role === "trader";
const commIcon = {
  pin: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s7-6.2 7-12a7 7 0 1 0-14 0c0 5.8 7 12 7 12z"/><circle cx="12" cy="10" r="2.5"/></svg>',
  search: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>',
  back: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>',
  down: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>',
};

const commNeed = d => `needs ${d.target} verified${d.need_unverified ? ` + ${d.need_unverified} not yet verified` : ""} shops`;
function commFormingHTML(list) {
  return `<div class="comm-forming">${list.map(f => `<div class="comm-form"><div><b>${commEsc(f.name)}</b><small>${commEsc(f.city)}</small></div><div class="comm-bar" role="img" aria-label="${f.progress}% there"><i style="width:${f.progress}%"></i></div><small>${f.verified} of ${f.need_verified} verified${f.need_unverified ? ` · ${f.unverified} of ${f.need_unverified} not yet verified` : ""}</small></div>`).join("")}</div>`;
}

function commSearchBox(placeholder, value, area) {
  return `<div class="comm-search ${area ? "on-blue" : ""}">${commIcon.search}<input type="search" id="comm-search" autocomplete="off" maxlength="60" placeholder="${commEsc(placeholder)}" value="${commEsc(value)}" aria-label="${commEsc(placeholder)}"><div class="comm-suggest" id="comm-suggest" hidden></div></div>`;
}

/* ------------------------------------------------------------------ entry point (called by loadHome) */
async function renderCommunities(grid) {
  const ticket = ++comm.ticket;
  grid.innerHTML = '<div class="comm"><p class="muted">Loading communities…</p></div>';
  try {
    if (comm.screen === "area" && comm.area) return await commShowArea(grid, ticket, false);
    if (comm.screen === "type" && comm.type) return await commShowType(grid, ticket);
    comm.screen = "main";
    const qs = comm.state ? `?state=${encodeURIComponent(comm.state)}` : "";
    const [main, mine] = await Promise.all([apiRequest(`/api/communities${qs}`), commIsTrader() ? apiRequest("/api/communities/mine").catch(() => null) : null]);
    if (ticket !== comm.ticket) return;
    comm.main = main; comm.mine = mine; comm.state = main.state;
    grid.innerHTML = commMainHTML();
  } catch (error) {
    if (ticket === comm.ticket) grid.innerHTML = `<div class="comm"><div class="empty-state"><h2>Communities could not load.</h2><p>${commEsc(error.message)}</p></div></div>`;
  }
}

function commStateSelect(d) {
  const states = d.states.length ? d.states : (d.state ? [d.state] : []);
  if (!states.length) return "";
  return `<label class="comm-state">${commIcon.pin}<select id="comm-state" aria-label="State">${states.map(s => `<option ${s === d.state ? "selected" : ""}>${commEsc(s)}</option>`).join("")}</select>${commIcon.down}</label>`;
}

function commAreaCardHTML(c) {
  return `<button class="comm-area-card" type="button" data-comm-area="${commEsc(c.slug)}"><span class="comm-card-top"><span class="comm-pill">AREA COMMUNITY</span><span class="comm-card-where">${commEsc(c.area)}, ${commEsc(c.city)}</span></span>
    <strong>${commEsc(c.name)}</strong><span class="comm-card-foot"><span>${c.traders} traders, ${c.products} products</span><span class="comm-open">Open</span></span></button>`;
}

function commMainHTML() {
  const d = comm.main, mine = comm.mine;
  const near = d.areas.filter(a => a.near), other = d.areas.filter(a => !a.near);
  const types = comm.allTypes ? d.types : d.types.slice(0, 4);
  return `<div class="comm">
    <div class="comm-head"><div><p class="eyebrow">BY PLACE AND SHOP TYPE</p><div class="comm-title-row"><h2>Communities</h2>${commStateSelect(d)}</div></div></div>
    ${commSearchBox("Search communities, areas, shops", comm.q, false)}
    ${mine ? commMineHTML(mine) : ""}
    ${d.areas.length ? `<div class="comm-row"><b>${near.length ? "Near you" : "Area communities"}</b>${near.length && d.city ? `<span>${commEsc(d.city)}</span>` : ""}</div>${(near.length ? near : d.areas).map(commAreaCardHTML).join("")}${near.length && other.length ? `<div class="comm-row"><b>More in ${commEsc(d.state)}</b></div>${other.map(commAreaCardHTML).join("")}` : ""}` : ""}
    ${d.forming.length ? `<div class="comm-row"><b>Opening soon</b><span>${commNeed(d)}</span></div>${commFormingHTML(d.forming.slice(0, 6))}` : ""}
    <div class="comm-row"><b>All shop types in ${commEsc(d.state || "your state")}</b></div>
    <div class="comm-types">${types.map(t => `<button type="button" class="comm-type" data-comm-type="${commEsc(t.category)}"><b>${commEsc(t.category)}</b><span>${t.traders ? `${t.traders} ${t.traders === 1 ? "trader" : "traders"} in ${t.cities} ${t.cities === 1 ? "city" : "cities"}` : "Be the first here"}</span><em>${t.areas ? `${t.areas} area ${t.areas === 1 ? "community" : "communities"}` : "Growing"}</em></button>`).join("")}</div>
    ${d.types.length > 4 ? `<button type="button" class="comm-wide" data-comm-more-types>${comm.allTypes ? "Show fewer" : "See all shop types"}</button>` : ""}
  </div>`;
}

function commMineHTML(m) {
  const items = m.memberships.map(x => `<li><div><b>${commEsc(x.category)}</b><small>${commEsc(x.area)}, ${commEsc(x.city)} · ${x.counts ? (x.community ? `<a href="#" data-comm-area="${commEsc(x.community.slug)}">${commEsc(x.community.name)}</a>` : `${x.traders_in_area} of ${x.target} shops`) : "Not counted yet: add at least one product"}</small></div><button type="button" class="comm-link" data-comm-leave="${x.id}">Leave</button></li>`).join("");
  let ask = "";
  if (m.pending_request) ask = '<p class="comm-note">Your request to join more is waiting for approval.</p>';
  else if (m.can_request) ask = `<button type="button" class="comm-wide" data-comm-request>Ask for approval to join more</button>${m.last_request === "rejected" ? '<p class="comm-note">Your last request was declined.</p>' : ""}`;
  const room = m.memberships.length < m.allowed;
  return `<section class="comm-mine"><div class="comm-row"><b>Your communities</b><span>${m.memberships.length} of ${m.allowed} used</span></div>${items ? `<ul>${items}</ul>` : '<p class="comm-note">You have not joined one yet. Shoppers find you by place and shop type.</p>'}
    ${room ? '<button type="button" class="comm-wide primary" data-comm-join>Join a community</button>' : ask}</section>`;
}

/* ------------------------------------------------------------------ shop type + area pages */
function commHeader(kind, title, crumb, stats) {
  return `<div class="comm-hero"><div class="comm-hero-top"><button type="button" class="comm-back" data-comm-back aria-label="Back">${commIcon.back}</button><span class="comm-crumb">${commEsc(crumb)}</span></div>
    <span class="comm-pill">${kind}</span><h2 class="comm-h1" title="${commEsc(title)}">${commEsc(title)}</h2>
    ${commSearchBox(kind === "AREA COMMUNITY" ? "Search shops and products here" : "Search shops in this type", comm.q, true)}
    <div class="comm-stats">${stats}</div></div>`;
}

/* the list under the search box: shops, or product cards. Used when a page opens and when the search changes (only this part is replaced,
   so the search box keeps focus and the phone keyboard stays up). */
function commBodyHTML(d, kind) {
  const tab = comm.tab, place = kind === "area" ? d.community.area : d.state;
  let body;
  if (tab === "shops") body = `<div class="comm-row"><b>${kind === "area" ? `Shops in ${commEsc(place)}` : "Shops"}</b><span>${kind === "area" ? "Most items first" : commEsc(place)}</span></div>${commShopsHTML(d.shops)}`;
  else body = `<div class="comm-row"><b>${tab === "hot" ? "Hot in " : "Products in "}${commEsc(place)}</b></div>${d.products.length ? `<div class="product-grid comm-products">${d.products.map(productCardHTML).join("")}</div>` : `<div class="empty-state"><h3>${comm.q ? "Nothing matches that." : tab === "hot" ? "Nothing is hot here yet." : "No products yet."}</h3></div>`}`;
  return body + (d.has_more ? '<button type="button" class="comm-wide" data-comm-page>Show more</button>' : "");
}

function commListURL() {
  const q = comm.q ? `&q=${encodeURIComponent(comm.q)}` : "";
  if (comm.screen === "type") return `/api/communities/type?state=${encodeURIComponent(comm.type.state)}&category=${encodeURIComponent(comm.type.category)}&tab=${comm.tab}&limit=20&offset=${comm.offset}${q}`;
  return `/api/communities/area/${encodeURIComponent(comm.area)}?tab=${comm.tab}&limit=20&offset=${comm.offset}${q}`;
}

let commSearchTicket = 0;
async function commSearchInPlace() {
  const body = document.getElementById("comm-body"); if (!body) return loadHome();
  const mine = ++commSearchTicket, kind = comm.screen;
  try {
    const d = await apiRequest(commListURL());
    if (mine !== commSearchTicket || comm.screen !== kind) return;
    body.innerHTML = commBodyHTML(d, kind);
    document.getElementById("comm-extra")?.toggleAttribute("hidden", Boolean(comm.q));
  } catch (error) { if (mine === commSearchTicket) body.innerHTML = `<p class="muted">${commEsc(error.message)}</p>`; }
}

async function commShowType(grid, ticket) {
  const t = comm.type, tab = comm.tab;
  const d = await apiRequest(`/api/communities/type?state=${encodeURIComponent(t.state)}&category=${encodeURIComponent(t.category)}&tab=${tab}&limit=20&offset=${comm.offset}${comm.q ? `&q=${encodeURIComponent(comm.q)}` : ""}`);
  if (ticket !== comm.ticket) return;
  const tabs = [["shops", "Shops"], ["products", "Products"], ["hot", "Hot here"]].map(([k, l]) => `<button type="button" class="${tab === k ? "is-active" : ""}" data-comm-tab="${k}">${l}</button>`).join("");
  const joinBtn = commIsTrader() ? `<div class="comm-join-bar"><span>Own a ${commEsc(t.category)} shop in ${commEsc(t.state)}?</span><button type="button" class="comm-cta" data-comm-join="${commEsc(t.category)}">Join community</button></div>` : "";
  grid.innerHTML = `<div class="comm">${commHeader("SHOP TYPE", `${t.category} in ${t.state}`, `${t.state} › ${t.category}`, `<span><b>${d.traders}</b> traders</span><span><b>${d.cities.length}</b> cities</span><span><b>${d.areas.length}</b> area communities</span>`)}
    <div class="comm-tabs">${tabs}</div>
    <div id="comm-extra" ${comm.q ? "hidden" : ""}>${tab === "shops" ? `${d.areas.length ? `<div class="comm-row"><b>Area communities</b></div>${d.areas.map(commAreaCardHTML).join("")}` : ""}
    ${d.forming.length ? `<div class="comm-row"><b>Opening soon</b><span>${commNeed(d)}</span></div>${commFormingHTML(d.forming)}` : ""}
    ${d.cities.length ? `<div class="comm-row"><b>Cities</b></div><div class="comm-chips">${d.cities.map(c => `<span>${commEsc(c.city)} <small>${c.traders}</small></span>`).join("")}</div>` : ""}` : ""}</div>
    <div id="comm-body">${commBodyHTML(d, "type")}</div>${joinBtn}</div>`;
}

function commShopsHTML(shops) {
  if (!shops.length) return '<div class="empty-state"><h3>No shops yet.</h3><p>Verified shops with at least one product show up here.</p></div>';
  return `<div class="comm-shops">${shops.map(s => `<button type="button" class="comm-shop" data-open-store="${commEsc(s.username)}"><span class="comm-av">${s.profile_image ? `<img src="${commEsc(imageURL(s.profile_image))}" alt="" loading="lazy">` : commEsc((s.store_name || "?").trim().slice(0, 2).toUpperCase())}</span><span class="comm-shop-text"><b>${commEsc(s.store_name)}</b><small>${commEsc(s.area)}, ${commEsc(s.city)}</small></span><em>${s.items} ${s.items === 1 ? "item" : "items"}</em></button>`).join("")}</div>`;
}

async function commShowArea(grid, ticket, append) {
  const slug = comm.area, tab = comm.tab;
  const d = await apiRequest(`/api/communities/area/${encodeURIComponent(slug)}?tab=${tab}&limit=20&offset=${comm.offset}${comm.q ? `&q=${encodeURIComponent(comm.q)}` : ""}`);
  if (ticket !== comm.ticket) return;
  const c = d.community;
  const tabs = [["shops", "Shops"], ["products", "Products"], ["hot", "Hot here"]].map(([k, l]) => `<button type="button" class="${tab === k ? "is-active" : ""}" data-comm-tab="${k}">${l}</button>`).join("");
  const join = commIsTrader() ? (d.joined ? '<span class="comm-note">You are in this community.</span>' : `<button type="button" class="comm-cta" data-comm-join="${commEsc(c.category)}" data-comm-join-area="${commEsc(c.area)}" data-comm-join-city="${commEsc(c.city)}" data-comm-join-state="${commEsc(c.state)}">Join community</button>`) : "";
  grid.innerHTML = `<div class="comm">${commHeader("AREA COMMUNITY", c.name, `${c.state} › ${c.category} › ${c.city} › ${c.area}`, `<span><b>${c.traders}</b> traders</span><span><b>${c.products}</b> products</span>`)}
    <div class="comm-tabs">${tabs}</div><div id="comm-body">${commBodyHTML(d, "area")}</div>${commIsTrader() ? `<div class="comm-join-bar"><span>Own a ${commEsc(c.category)} shop in ${commEsc(c.area)}?</span>${join}</div>` : ""}</div>`;
}

/* the same forgiving matching as the server, for lists already on the screen */
function commFuzzyFilter(list, query, textOf) {
  const norm = s => String(s || "").toLowerCase().replace(/[^a-z0-9 ]/g, " ").replace(/\s+/g, " ").trim();
  const tokens = norm(query).split(" ").filter(Boolean).slice(0, 5);
  const lev = (a, b) => { const m = Array.from({ length: a.length + 1 }, (_, i) => [i]); for (let j = 1; j <= b.length; j++) m[0][j] = j; for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++) m[i][j] = Math.min(m[i - 1][j] + 1, m[i][j - 1] + 1, m[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)); return m[a.length][b.length]; };
  const ok = (q, w) => w === q || w.startsWith(q) || (q.length >= 3 && w.includes(q)) || (/^[a-z]{4,}$/.test(q) && /^[a-z]+$/.test(w) && 1 - lev(q, w) / Math.max(q.length, w.length) >= 0.75);
  return list.filter(item => { const words = norm(textOf(item)).split(" "); return tokens.every(q => words.some(w => ok(q, w))); });
}

/* ------------------------------------------------------------------ smart search box (main screen) */
async function commSuggest(text) {
  const box = document.getElementById("comm-suggest");
  if (!box) return;
  if (comm.screen !== "main") { box.hidden = true; return; }
  if (text.trim().length < 2) { box.hidden = true; box.innerHTML = ""; return; }
  try {
    const d = await apiRequest(`/api/communities/search?q=${encodeURIComponent(text.trim())}&state=${encodeURIComponent(comm.state)}`);
    if (document.getElementById("comm-search")?.value.trim() !== text.trim()) return;
    box.innerHTML = d.results.length ? d.results.map((r, i) => `<button type="button" data-comm-hit="${i}"><b>${commEsc(r.label)}</b><small>${r.kind === "area" ? "Area community" : r.kind === "type" ? "Shop type" : r.kind === "shop" ? "Shop" : "Place"} · ${commEsc(r.sub)}</small></button>`).join("") : '<p class="muted">Nothing found. Check the spelling or try a place or shop type.</p>';
    box.hidden = false; comm.hits = d.results;
  } catch (error) { box.hidden = true; }
}

function commGo(kind, props) {
  comm.q = ""; comm.offset = 0; comm.tab = "shops";
  if (kind === "area") { comm.screen = "area"; comm.area = props.slug; }
  else { comm.screen = "type"; comm.type = { category: props.category, state: props.state || comm.state }; }
  loadHome();
  window.scrollTo({ top: document.getElementById("market-products")?.offsetTop - 80 || 0, behavior: "smooth" });
}

document.addEventListener("input", event => {
  if (event.target.id !== "comm-search") return;
  const text = event.target.value;
  clearTimeout(comm.timer);
  if (comm.screen === "main") { comm.q = text; comm.timer = setTimeout(() => commSuggest(text), 220); return; }
  comm.timer = setTimeout(() => { comm.q = text.trim(); comm.offset = 0; commSearchInPlace(); }, 300);
});

document.addEventListener("change", event => {
  if (event.target.id === "comm-state") { comm.state = event.target.value; comm.q = ""; loadHome(); }
});

document.addEventListener("click", async event => {
  const t = event.target.closest?.("[data-comm-area],[data-comm-type],[data-comm-more-types],[data-comm-back],[data-comm-tab],[data-comm-page],[data-comm-hit],[data-comm-join],[data-comm-leave],[data-comm-request]");
  if (!t) { if (!event.target.closest?.(".comm-search")) document.getElementById("comm-suggest")?.setAttribute("hidden", ""); return; }
  if (t.matches("a")) event.preventDefault();
  if (t.dataset.commArea) return commGo("area", { slug: t.dataset.commArea });
  if (t.dataset.commType) return commGo("type", { category: t.dataset.commType });
  if (t.hasAttribute("data-comm-more-types")) { comm.allTypes = !comm.allTypes; document.getElementById("market-products").innerHTML = commMainHTML(); return; }
  if (t.hasAttribute("data-comm-back")) { comm.screen = "main"; comm.q = ""; comm.offset = 0; loadHome(); return; }
  if (t.dataset.commTab) { comm.tab = t.dataset.commTab; comm.offset = 0; loadHome(); return; }
  if (t.hasAttribute("data-comm-page")) { comm.offset += 20; await commAppend(); return; }
  if (t.dataset.commHit !== undefined) {
    const r = comm.hits?.[Number(t.dataset.commHit)]; if (!r) return;
    if (r.kind === "area") return commGo("area", { slug: r.slug });
    if (r.kind === "type") return commGo("type", { category: r.category, state: r.state });
    if (r.kind === "shop") { document.querySelector(`#market-products`)?.insertAdjacentHTML("afterbegin", `<span hidden data-open-store="${commEsc(r.username)}" id="comm-tmp"></span>`); document.getElementById("comm-tmp")?.click(); document.getElementById("comm-tmp")?.remove(); return; }
    if (r.kind === "place" && r.category) return commGo("type", { category: r.category, state: r.state });
    const input = document.getElementById("comm-search"); if (input) input.value = r.label; return;
  }
  if (t.hasAttribute("data-comm-join")) return commOpenJoin(t.dataset);
  if (t.dataset.commLeave) return commLeave(Number(t.dataset.commLeave));
  if (t.hasAttribute("data-comm-request")) return commRequestMore();
});

async function commAppend() {
  const body = document.getElementById("comm-body"); if (!body) return;
  const d = await apiRequest(commListURL());
  body.querySelector("[data-comm-page]")?.remove();
  if (comm.tab === "shops") body.querySelector(".comm-shops")?.insertAdjacentHTML("beforeend", commShopsHTML(d.shops).replace(/^<div class="comm-shops">|<\/div>$/g, ""));
  else body.querySelector(".comm-products")?.insertAdjacentHTML("beforeend", d.products.map(productCardHTML).join(""));
  if (d.has_more) body.insertAdjacentHTML("beforeend", '<button type="button" class="comm-wide" data-comm-page>Show more</button>');
}

/* ------------------------------------------------------------------ trader: join, leave, ask for more */
async function commLeave(id) {
  if (!confirm("Leave this community? Shoppers will no longer find your shop there.")) return;
  try { await apiRequest(`/api/communities/membership/${id}`, { method: "DELETE" }); showToast("You left the community."); loadHome(); }
  catch (error) { showToast(error.message); }
}

async function commRequestMore() {
  const reason = prompt("Why do you need another community? An admin reads this.");
  if (!reason || reason.trim().length < 5) return;
  try { await apiRequest("/api/communities/request-more", { method: "POST", body: JSON.stringify({ reason: reason.trim() }) }); showToast("Request sent. We will let you know."); loadHome(); }
  catch (error) { showToast(error.message); }
}

async function commOpenJoin(preset = {}) {
  let mine = comm.mine;
  try { mine = await apiRequest("/api/communities/mine"); comm.mine = mine; } catch (error) { showToast(error.message); return; }
  if (mine.memberships.length >= mine.allowed && !mine.memberships.some(m => m.category === preset.commJoin)) { showToast(`You can be in ${mine.allowed} communities. Ask for approval to join more.`); return; }
  const cats = await apiRequest("/api/categories").catch(() => []);
  const names = (Array.isArray(cats) ? cats : cats.categories || []).map(c => c.name);
  const p = mine.prefill; let pin = null;
  const sheet = document.createElement("div");
  sheet.className = "comm-sheet"; sheet.setAttribute("role", "dialog"); sheet.setAttribute("aria-modal", "true");
  const val = (a, b) => commEsc(a || b || "");
  sheet.innerHTML = `<form class="comm-form-card" novalidate><div class="comm-form-head"><div><p class="eyebrow">JOIN</p><h3>Join a community</h3></div><span class="comm-used">${mine.memberships.length} of ${mine.allowed} used</span></div>
    <button type="button" class="comm-fill" id="cj-fill">Fill in with my details</button>
    <label>Shop name<input id="cj-shop" maxlength="120" value="${val("", p.shop_name)}"></label>
    <label>Shop category<select id="cj-cat">${names.map(n => `<option ${n === (preset.commJoin || p.category) ? "selected" : ""}>${commEsc(n)}</option>`).join("")}</select></label>
    <div class="comm-two"><label>State<input id="cj-state" maxlength="80" value="${val(preset.commJoinState, comm.state || p.state)}"></label><label>City<input id="cj-city" maxlength="80" value="${val(preset.commJoinCity, p.city)}"></label></div>
    <label>Area<input id="cj-area" maxlength="120" placeholder="e.g. Garrison" value="${val(preset.commJoinArea, p.area)}"></label>
    <label>Shop location<input id="cj-addr" maxlength="300" placeholder="Street or landmark" value="${val("", p.address)}"></label>
    <div class="comm-pin"><button type="button" id="cj-pin">Use my current location</button><span id="cj-pinmsg">${mine.map_enabled ? "Optional. Saves a private pin." : "Map search is coming soon. Type your area for now."}</span></div>
    <p class="comm-note">Shoppers see your area, never your exact pin. You can join ${mine.base} communities. Need more? Ask for approval after the ${mine.base === 2 ? "second" : "last"}.</p>
    <p class="comm-error" id="cj-err" role="alert" hidden></p>
    <div class="comm-form-actions"><button type="button" id="cj-cancel">Cancel</button><button type="submit" class="comm-cta">Join community</button></div></form>`;
  document.body.appendChild(sheet);
  const q = id => sheet.querySelector(id), close = () => sheet.remove();
  q("#cj-cancel").onclick = close; sheet.addEventListener("click", e => { if (e.target === sheet) close(); });
  if (p.latitude != null) { pin = { lat: p.latitude, lng: p.longitude }; }
  q("#cj-fill").onclick = () => { q("#cj-shop").value = p.shop_name || q("#cj-shop").value; if (p.category && names.includes(p.category)) q("#cj-cat").value = p.category; q("#cj-state").value = p.state || q("#cj-state").value; q("#cj-city").value = p.city || q("#cj-city").value; q("#cj-area").value = p.area || q("#cj-area").value; q("#cj-addr").value = p.address || q("#cj-addr").value; if (p.latitude != null) { pin = { lat: p.latitude, lng: p.longitude }; q("#cj-pinmsg").textContent = "Pin from your pickup address saved privately."; } };
  q("#cj-pin").onclick = () => {
    if (!navigator.geolocation) { q("#cj-pinmsg").textContent = "This browser can't share its location. Type your area instead."; return; }
    navigator.geolocation.getCurrentPosition(pos => { pin = { lat: pos.coords.latitude, lng: pos.coords.longitude }; q("#cj-pinmsg").textContent = "Pin saved privately ✓"; }, () => { q("#cj-pinmsg").textContent = "Location not shared. Type your area instead."; }, { timeout: 10000 });
  };
  q("form").addEventListener("submit", async event => {
    event.preventDefault();
    const err = q("#cj-err"); err.hidden = true;
    const body = { shop_name: q("#cj-shop").value, category: q("#cj-cat").value, state: q("#cj-state").value, city: q("#cj-city").value, area: q("#cj-area").value, address: q("#cj-addr").value };
    if (!body.category || !body.state.trim() || !body.city.trim() || !body.area.trim()) { err.textContent = "Please fill in the shop category, state, city and area."; err.hidden = false; return; }
    if (pin) { body.latitude = pin.lat; body.longitude = pin.lng; }
    try { await apiRequest("/api/communities/join", { method: "POST", body: JSON.stringify(body) }); close(); showToast("You joined the community."); loadHome(); }
    catch (error) { err.textContent = error.message; err.hidden = false; }
  });
}

/* ------------------------------------------------------------------ admin: requests to join more than two */
async function loadAdminCommunities(pane) {
  pane.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const [d, st] = await Promise.all([apiRequest("/api/admin/communities/requests"), apiRequest("/api/admin/communities/settings")]);
    pane.innerHTML = `<section class="panel-form"><h3>When a community opens</h3>
      <p class="muted">An area community opens when one area and shop type has at least these many shops. Communities already open stay open. ${st.opened} open now.</p>
      <div class="comm-two"><label>Verified shops needed<input id="cs-v" type="number" min="0" max="500" value="${st.min_verified}"></label><label>Not-yet-verified shops needed<input id="cs-u" type="number" min="0" max="500" value="${st.min_unverified}"></label></div>
      <p class="muted">Set the second number to 0 to count verified shops only. Shops must be real: not suspended and with at least one product.</p>
      <button type="button" class="primary-button" id="cs-save">Save</button> <span id="cs-msg" class="muted"></span></section>
      <section class="panel-form"><h3>Join requests</h3><p class="muted">Traders can join 2 communities. These ask for more.</p>${d.requests.length ? d.requests.map(r => `<div class="comm-req"><div><b>${commEsc(r.store_name || r.username)}</b> <small>@${commEsc(r.username)} · in ${r.joined} communities</small><p>${commEsc(r.reason)}</p></div><div><button type="button" class="outline-button" data-comm-decide="approved" data-id="${r.id}">Approve</button> <button type="button" class="outline-button" data-comm-decide="rejected" data-id="${r.id}">Decline</button></div></div>`).join("") : '<p class="muted">No requests waiting.</p>'}</section>`;
    pane.onclick = async event => {
      if (event.target.id === "cs-save") {
        const msg = pane.querySelector("#cs-msg"); msg.textContent = "Saving…";
        try { await apiRequest("/api/admin/communities/settings", { method: "PUT", body: JSON.stringify({ min_verified: Number(pane.querySelector("#cs-v").value), min_unverified: Number(pane.querySelector("#cs-u").value) }) }); msg.textContent = "Saved."; showToast("Saved."); }
        catch (error) { msg.textContent = error.message; }
        return;
      }
      const b = event.target.closest("[data-comm-decide]"); if (!b) return;
      b.disabled = true;
      try { await apiRequest(`/api/admin/communities/requests/${b.dataset.id}`, { method: "POST", body: JSON.stringify({ decision: b.dataset.commDecide }) }); showToast("Done."); loadAdminCommunities(pane); }
      catch (error) { showToast(error.message); b.disabled = false; }
    };
  } catch (error) { pane.innerHTML = `<p class="error">${commEsc(error.message)}</p>`; }
}
document.addEventListener("DOMContentLoaded", () => { if (window.Staff) window.Staff.register("communities", pane => loadAdminCommunities(pane)); });
