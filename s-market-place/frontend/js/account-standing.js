"use strict";
/* account-standing.js — what members see of admin decisions: notices (everyone), and for traders the
   suspension banner, strikes, cases and the appeal form. */
(function () {
  const esc = s => escapeHTML(String(s == null ? "" : s));
  const when = v => v ? new Date(v).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const LABEL = { upheld: "Decision stands", reversed: "Reversed in your favour", partly_reversed: "Partly reversed" };
  let data = null;

  async function load() {
    const out = { notices: [], actions: [], suspended: false, suspend_reason: "", strikes: 0 };
    try {
      if (currentUser.role === "trader") Object.assign(out, await apiRequest("/api/trader/moderation"));
      else out.notices = (await apiRequest("/api/me/notices")).notices;
    } catch (_) { return null; }
    return out;
  }

  function appealLine(a) {
    if (!a) return "";
    if (a.status !== "decided") return `<p class="muted">Appeal #${a.id} ${a.level === 2 ? "(final review) " : ""}received — we reply by ${esc(when(a.due_at))}.</p>`;
    return `<p><strong>Appeal #${a.id}: ${esc(LABEL[a.outcome] || a.outcome)}.</strong> ${esc(a.reason)}</p>`;
  }
  function html(d) {
    const pending = d.notices.filter(n => n.require_ack && !n.acked);
    return `
      ${d.suspended ? `<div class="standing-alert" role="alert"><strong>Your shop is suspended.</strong> ${esc(d.suspend_reason)}<br><span class="muted">Customers can't see your shop and payouts are paused. You can still sign in and appeal below.</span></div>` : ""}
      ${pending.length ? `<div class="standing-alert" role="status"><strong>${pending.length} notice${pending.length === 1 ? "" : "s"} need${pending.length === 1 ? "s" : ""} your acknowledgement.</strong></div>` : ""}
      ${d.notices.length ? `<h4>Notices from STECH MART</h4>${d.notices.map(n => `<article class="standing-card"><strong>${esc(n.title)}</strong><p>${esc(n.message)}</p><small class="muted">${esc(when(n.created_at))}</small>
        ${n.require_ack && !n.acked ? `<div><button type="button" class="primary-button" data-stand-ack="${n.id}">I have read this</button></div>` : n.require_ack ? '<small class="muted"> · Acknowledged</small>' : ""}</article>`).join("")}` : ""}
      ${currentUser.role === "trader" ? `<h4>Decisions about your shop${d.strikes ? ` · ${d.strikes} active strike${d.strikes === 1 ? "" : "s"}` : ""}</h4>
        ${d.actions.length ? d.actions.map(a => `<article class="standing-card"><strong>${esc(a.label)}${a.product_name ? " — " + esc(a.product_name) : ""}</strong>${a.strike ? ' <span class="rec-badge">Strike</span>' : ""}${a.status === "reversed" ? ' <span class="rec-badge">Reversed</span>' : ""}
          <p>${esc(a.reason)}</p><small class="muted">Case #${a.id} · ${esc(when(a.created_at))}</small>${appealLine(a.appeal)}
          ${a.can_appeal ? `<div><button type="button" class="outline-button" data-stand-appeal="${a.id}">Appeal this decision</button> <small class="muted">${a.days_left} day${a.days_left === 1 ? "" : "s"} left</small></div>` : ""}
          ${a.appeal && a.appeal.status === "decided" && a.appeal.outcome === "upheld" && a.appeal.level === 1 ? `<div><button type="button" class="outline-button" data-stand-escalate="${a.appeal.id}">Ask for a final review</button></div>` : ""}</article>`).join("") : '<p class="muted">No decisions on your shop. Keep it up!</p>'}` : ""}`;
  }

  async function refresh() {
    const box = document.querySelector("#standing-settings .fold-body"); if (!box) return;
    data = await load(); if (!data) { box.innerHTML = '<p class="muted">Could not load right now.</p>'; return; }
    box.innerHTML = html(data);
    const sec = document.getElementById("standing-settings");
    sec.hidden = !(data.suspended || data.notices.length || data.actions.length);
    renderBanner();
  }
  function renderBanner() {
    document.getElementById("standing-banner")?.remove();
    if (!data || (!data.suspended && !data.notices.some(n => n.require_ack && !n.acked))) return;
    const bar = document.createElement("div"); bar.id = "standing-banner"; bar.className = "standing-banner"; bar.setAttribute("role", "region"); bar.setAttribute("aria-label", "Account notice");
    bar.innerHTML = `<span>${data.suspended ? "Your shop is suspended. You can read why and appeal." : "You have a notice that needs your acknowledgement."}</span><button type="button" class="primary-button" data-stand-open>View</button>`;
    const header = document.querySelector(".site-header");
    (header ? header.after(bar) : document.body.prepend(bar));
  }

  const _render = window.renderSettings;
  window.renderSettings = function () {
    _render.apply(this, arguments);
    const target = document.getElementById("settings-content");
    if (!currentUser || !target || document.getElementById("standing-settings")) return;
    const sec = document.createElement("section"); sec.className = "panel-form"; sec.id = "standing-settings"; sec.hidden = true;
    sec.innerHTML = '<h3>Account standing</h3><div class="fold-body"><p class="muted">Loading…</p></div>';
    target.prepend(sec); refresh();
  };
  const _header = window.updateHeaderAccount;
  window.updateHeaderAccount = function () {
    const r = _header.apply(this, arguments);
    if (currentUser) setTimeout(async () => { data = await load(); renderBanner(); }, 3000); else { data = null; renderBanner(); }
    return r;
  };

  async function appealForm(actionId) {
    const a = data.actions.find(x => x.id === Number(actionId)); if (!a) return;
        const res = await uiDialog(`<h2 id="ui-modal-title">Appeal case #${a.id}</h2>
      <p class="muted">${esc(a.label)}${a.product_name ? " — " + esc(a.product_name) : ""}. A different admin reviews this and replies within 72 hours.</p>
      <label class="payout-label" for="ap-statement">Your statement (50–1,500 characters)</label><textarea id="ap-statement" rows="6" maxlength="1500" placeholder="What happened, and why the decision should change."></textarea>
      <label class="payout-label" for="ap-files">Evidence pictures (optional, up to 5)</label><input id="ap-files" type="file" accept="image/*" multiple><div id="ap-thumbs" class="st-imgs"></div>
      <label class="payout-label" for="ap-contact">How should we tell you?</label><select id="ap-contact"><option value="app">In the app</option><option value="email">By email too</option></select>
      <label class="st-check"><input type="checkbox" id="ap-confirm"> I confirm this information is true.</label>
      <p class="ui-error" role="alert"></p><div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Send appeal</button></div>`,
      () => {
        const statement = document.getElementById("ap-statement").value.trim();
        if (statement.length < 50) { setDialogError("Please write at least 50 characters."); return undefined; }
        if (!document.getElementById("ap-confirm").checked) { setDialogError("Please confirm the information is true."); return undefined; }
        if (document.getElementById("ap-files").dataset.busy) { setDialogError("Wait for the pictures to finish uploading."); return undefined; }
        return { statement, contact_pref: document.getElementById("ap-contact").value, confirm: true };
      });
    return res;
  }
  /* Evidence pictures: each one shows as a preview card (tap to enlarge) with Replace and Remove; the list that is sent is window.__apPics */
  function apRender() {
    const box = document.getElementById("ap-thumbs"); if (!box) return;
    box.innerHTML = (window.__apPics || []).map((pic, i) => `<div class="fp-card"><button type="button" class="fp-thumb" data-ap-view="${i}" aria-label="Enlarge picture ${i + 1}"><img src="${esc(pic.src)}" alt="Evidence ${i + 1}"></button>
      <div class="fp-info"><strong>Picture ${i + 1}</strong><small>${pic.busy ? "Uploading…" : "Ready"}</small><div class="fp-btns"><button type="button" class="fp-replace" data-ap-replace="${i}">Replace</button><button type="button" class="fp-remove" data-ap-remove="${i}">Remove</button></div></div></div>`).join("");
    const input = document.getElementById("ap-files"); if (input) input.disabled = (window.__apPics || []).length >= 5;
  }
  async function apAdd(file, slot) {
    if (!file || !/^image\/(png|jpeg|webp)$/.test(file.type)) { showToast("Only JPG, PNG or WebP pictures are allowed."); return; }
    if (file.size > 5 * 1024 * 1024) { showToast("That picture is over 5MB. Choose a smaller one."); return; }
    const pics = window.__apPics = window.__apPics || [];
    const entry = { src: URL.createObjectURL(file), url: "", busy: true };
    if (slot === undefined) pics.push(entry); else { URL.revokeObjectURL(pics[slot].src); pics[slot] = entry; }
    apRender();
    const input = document.getElementById("ap-files"); if (input) input.dataset.busy = "1";
    try { entry.url = await uploadPicture(file); entry.busy = false; }
    catch (err) { showToast(err.message); const at = pics.indexOf(entry); if (at >= 0) pics.splice(at, 1); }
    finally { if (!pics.some(x => x.busy) && input) delete input.dataset.busy; apRender(); }
  }
  const apSwap = Object.assign(document.createElement("input"), { type: "file", accept: "image/png,image/jpeg,image/webp", hidden: true });
  document.body.appendChild(apSwap); let apSwapSlot = 0;
  apSwap.addEventListener("change", () => { const f = apSwap.files[0]; apSwap.value = ""; if (f) apAdd(f, apSwapSlot); });
  document.addEventListener("change", async e => {
    if (e.target.id !== "ap-files") return;
    const room = 5 - (window.__apPics || []).length;
    const files = [...e.target.files].slice(0, room); e.target.value = "";
    for (const f of files) await apAdd(f);
  });
  document.addEventListener("click", e => {
    const r = e.target.closest?.("[data-ap-replace]"), x = e.target.closest?.("[data-ap-remove]"), v = e.target.closest?.("[data-ap-view]");
    if (r) { apSwapSlot = Number(r.dataset.apReplace); apSwap.click(); }
    else if (x) { const pics = window.__apPics || [], i = Number(x.dataset.apRemove); if (pics[i]) { URL.revokeObjectURL(pics[i].src); pics.splice(i, 1); apRender(); } }
    else if (v) { const pics = window.__apPics || []; openViewer(pics.map(p => p.src), Number(v.dataset.apView), "Evidence"); }
  });

  document.addEventListener("click", async e => {
    const ack = e.target.closest?.("[data-stand-ack]");
    if (ack) { try { await apiRequest(`/api/me/notices/${ack.dataset.standAck}/ack`, { method: "POST", body: "{}" }); refresh(); } catch (err) { showToast(err.message); } return; }
    if (e.target.closest?.("[data-stand-open]")) { showPage("settings"); setTimeout(() => document.getElementById("standing-settings")?.scrollIntoView({ behavior: "smooth" }), 300); return; }
    const ap = e.target.closest?.("[data-stand-appeal]");
    if (ap) {
      window.__apPics = [];
      const body = await appealForm(ap.dataset.standAppeal); if (!body) return;
      body.action_id = Number(ap.dataset.standAppeal); body.evidence = (window.__apPics || []).filter(x => x.url).map(x => x.url).slice(0, 5);
      try { showToast((await apiRequest("/api/trader/appeals", { method: "POST", body: JSON.stringify(body) })).message); refresh(); } catch (err) { showToast(err.message); }
      return;
    }
    const esca = e.target.closest?.("[data-stand-escalate]");
    if (esca) {
      const text = await askText({ title: "Ask for a final review", label: "What should be looked at again? (20–1,500 characters)", multiline: true });
      if (!text) return;
      try { showToast((await apiRequest(`/api/trader/appeals/${esca.dataset.standEscalate}/escalate`, { method: "POST", body: JSON.stringify({ statement: text }) })).message); refresh(); } catch (err) { showToast(err.message); }
    }
  });
})();
