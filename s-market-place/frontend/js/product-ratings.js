/* Ratings of one product: the rating button in the enlarged product view opens a card with the latest 3 ratings and "View all".
   Anyone signed in can reply to a rating, like the shop owner does. The X closes the card. */
const prState = { id: 0, offset: 0, loaded: [], all: false };
const prEsc = value => escapeHTML(String(value ?? ""));

function ratingButtonHTML(product) {
  const has = product.rating != null;
  const label = has ? `${Number(product.rating).toFixed(1)} (${Number(product.rating_count) || 0})` : "– (0)";
  return `<button type="button" class="social-button rating-button${has ? "" : " is-unrated"}" data-open-ratings="${Number(product.id)}" aria-haspopup="dialog" aria-label="${has ? `Rated ${Number(product.rating).toFixed(1)} out of 5 by ${Number(product.rating_count) || 0} buyers. Open ratings` : "No ratings yet"}"><svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true"><path d="M12 2.8l2.8 5.9 6.4.8-4.7 4.4 1.2 6.4L12 17.2 6.3 20.3l1.2-6.4L2.8 9.5l6.4-.8z" fill="currentColor"/></svg><span>${label}</span></button>`;
}

function prThreadHTML(r) {
  const replies = (r.replies || []).map(x => `<div class="pr-reply${x.is_owner ? " is-owner" : ""}"><b>${prEsc(x.name)}</b>${x.is_owner ? '<em>Shop owner</em>' : ""} <small>${x.created_at ? new Date(x.created_at).toLocaleDateString() : ""}</small>${x.mine ? `<button type="button" class="pr-del" data-pr-del="${x.id}" aria-label="Delete my reply">Delete</button>` : ""}<p>${prEsc(x.text)}</p></div>`).join("");
  const signedIn = typeof currentUser !== "undefined" && currentUser;
  return `<article class="pr-item" data-pr-id="${r.id}"><div class="pr-head"><span class="pr-stars" aria-label="${r.stars} out of 5">${"★".repeat(r.stars)}${"☆".repeat(5 - r.stars)}</span><b>${prEsc(r.buyer)}</b><small>${new Date(r.created_at).toLocaleDateString()}</small></div>
    ${r.comment ? `<p class="pr-comment">${prEsc(r.comment)}</p>` : '<p class="pr-comment muted">No comment.</p>'}
    ${replies ? `<div class="pr-replies">${replies}</div>` : ""}
    ${signedIn ? `<form class="pr-form" data-pr-form="${r.id}"><input maxlength="300" placeholder="Reply…" aria-label="Reply to this rating"><button type="submit">Reply</button></form>` : '<button type="button" class="pr-login" data-pr-login>Log in to reply</button>'}</article>`;
}

function prRender(data) {
  const box = document.getElementById("pr-body"); if (!box) return;
  box.innerHTML = `<div class="pr-sum"><span class="pr-big">★ ${data.rating != null ? Number(data.rating).toFixed(1) : "–"}</span><small>${data.count} ${data.count === 1 ? "rating" : "ratings"}</small></div>
    ${prState.loaded.length ? prState.loaded.map(prThreadHTML).join("") : '<p class="muted">No ratings yet. Buyers can rate a product after it is delivered.</p>'}
    ${data.has_more && !prState.all ? '<button type="button" class="pr-all" data-pr-all>View all</button>' : ""}`;
}

async function prLoad(all) {
  const url = `/api/products/${prState.id}/ratings?limit=${all ? 30 : 3}&offset=${all ? prState.loaded.length : 0}`;
  const data = await apiRequest(url);
  prState.loaded = all ? prState.loaded.concat(data.ratings) : data.ratings;
  if (all) prState.all = !data.has_more ? true : false;
  prState.last = data;
  prRender(data);
  return data;
}

async function openProductRatings(productId) {
  prClose();
  prState.id = productId; prState.loaded = []; prState.all = false;
  const wrap = document.createElement("div");
  wrap.id = "pr-overlay"; wrap.className = "pr-overlay"; wrap.setAttribute("role", "dialog"); wrap.setAttribute("aria-modal", "true"); wrap.setAttribute("aria-label", "Product ratings");
  wrap.innerHTML = '<div class="pr-card"><div class="pr-top"><h3>Ratings</h3><button type="button" class="pr-x" data-pr-close aria-label="Close">✕</button></div><div id="pr-body"><p class="muted">Loading…</p></div></div>';
  document.body.appendChild(wrap);
  requestAnimationFrame(() => wrap.classList.add("is-in"));
  try { await prLoad(false); } catch (error) { document.getElementById("pr-body").innerHTML = `<p class="muted">${prEsc(error.message)}</p>`; }
}
function prClose() { document.getElementById("pr-overlay")?.remove(); }

document.addEventListener("click", async event => {
  const t = event.target.closest?.("[data-open-ratings],[data-pr-close],[data-pr-all],[data-pr-del],[data-pr-login],.pr-overlay");
  if (!t) return;
  if (t.dataset.openRatings) { openProductRatings(Number(t.dataset.openRatings)); return; }
  if (t.hasAttribute("data-pr-close") || (t.classList.contains("pr-overlay") && event.target === t)) { prClose(); return; }
  if (t.hasAttribute("data-pr-login")) { prClose(); if (typeof openAuth === "function") openAuth("buyer"); return; }
  try {
    if (t.hasAttribute("data-pr-all")) { t.disabled = true; prState.all = false; await prLoad(true); }
    else if (t.dataset.prDel) { await apiRequest(`/api/ratings/replies/${t.dataset.prDel}`, { method: "DELETE" }); await prLoad(prState.loaded.length > 3); }
  } catch (error) { showToast(error.message); }
});

document.addEventListener("submit", async event => {
  const form = event.target.closest?.("[data-pr-form]"); if (!form) return;
  event.preventDefault();
  const input = form.querySelector("input"), text = input.value.trim(); if (text.length < 2) return;
  form.querySelector("button").disabled = true;
  try { await apiRequest(`/api/ratings/${form.dataset.prForm}/replies`, { method: "POST", body: JSON.stringify({ text }) }); await prLoad(prState.loaded.length > 3); }
  catch (error) { showToast(error.message); form.querySelector("button").disabled = false; }
});

document.addEventListener("keydown", event => { if (event.key === "Escape") prClose(); });
