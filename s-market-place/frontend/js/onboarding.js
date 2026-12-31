/* ============================================================================
   onboarding.js: "Finish setting up your account" slides.
   Shown once right after sign-up (and any time from the "Finish setting up" chip). Only what the account still
   lacks becomes a slide, so a buyer sees fewer slides than a trader. Every slide has Skip; Next stays blurred and
   disabled until the slide is filled in. What the person fills in is saved with the same endpoints Settings uses.
   ============================================================================ */
(function () {
  const OB = { steps: [], i: 0, el: null, busy: false, checkedFor: null, mode: "auto" };
  const $ = sel => OB.el?.querySelector(sel);
  const ICON = {
    photo: '<circle cx="12" cy="9" r="4"/><path d="M4 21c0-4 4-6.500 8-6.500s8 2.500 8 6.500"/>',
    banner: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15l5-5 4 4 3-3 6 6"/>',
    bio: '<path d="M4 6h16M4 12h16M4 18h9"/>', shop: '<path d="M4 9l1.400-4.500h13.200L20 9M4 9h16M5.500 9v10.500h13V9"/>',
    pickup: '<path d="M12 21s-6.500-5.700-6.500-11A6.500 6.500 0 0112 3.500 6.500 6.500 0 0118.500 10c0 5.300-6.500 11-6.500 11z"/><circle cx="12" cy="10" r="2.300"/>',
    payout: '<rect x="2" y="6" width="20" height="13" rx="2"/><path d="M2 11h20"/>',
    email: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>', phone: '<rect x="7" y="2.500" width="10" height="19" rx="2"/><path d="M11 18.500h2"/>'
  };
  const svg = key => `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.800" stroke-linecap="round" stroke-linejoin="round">${ICON[key] || ICON.photo}</svg>`;

  function close() { OB.el?.classList.remove("is-open"); const el = OB.el; setTimeout(() => el?.remove(), 260); OB.el = null; document.body.classList.remove("ob-open"); }

  function build() {
    document.querySelector(".ob")?.remove();
    OB.el = document.createElement("div");
    OB.el.className = "ob"; OB.el.setAttribute("role", "dialog"); OB.el.setAttribute("aria-modal", "true"); OB.el.setAttribute("aria-label", "Finish setting up your account");
    OB.el.innerHTML = `<div class="ob-top"><div class="ob-count" id="ob-count"></div><button type="button" class="ob-skip" id="ob-skip">Skip</button></div>
      <div class="ob-bar" aria-hidden="true"><i id="ob-bar"></i></div>
      <div class="ob-stage" id="ob-stage" aria-live="polite"></div>
      <div class="ob-foot"><button type="button" class="ob-next is-blur" id="ob-next" disabled>Next</button></div>`;
    document.body.appendChild(OB.el); document.body.classList.add("ob-open");
    requestAnimationFrame(() => OB.el?.classList.add("is-open"));
  }

  const ready = () => OB.steps[OB.i]?.ok === true;
  function setReady(on) { const n = $("#ob-next"); if (!n) return; OB.steps[OB.i].ok = !!on; n.disabled = !on; n.classList.toggle("is-blur", !on); }

  function render(direction = 1) {
    const step = OB.steps[OB.i], stage = $("#ob-stage"), last = OB.i === OB.steps.length - 1;
    $("#ob-count").textContent = `Step ${OB.i + 1} of ${OB.steps.length}`;
    $("#ob-bar").style.width = `${((OB.i + 1) / OB.steps.length) * 100}%`;
    $("#ob-next").textContent = last ? "Finish" : "Next";
    const slide = document.createElement("section");
    slide.className = "ob-slide " + (direction >= 0 ? "from-right" : "from-left");
    slide.innerHTML = `<div class="ob-ico">${svg(step.key)}</div><h2>${escapeHTML(step.title)}</h2><p class="ob-text">${escapeHTML(step.text)}</p><div class="ob-body">${bodyHTML(step)}</div><p class="ob-msg" id="ob-msg" role="status"></p>`;
    stage.innerHTML = ""; stage.appendChild(slide);
    requestAnimationFrame(() => slide.classList.add("is-in"));
    setReady(step.done || step.ok === true);
    wire(step, slide);
  }

  function bodyHTML(step) {
    if (step.kind === "image") return `<label class="ob-photo" id="ob-pick"><span class="ob-preview" id="ob-preview">${step.preview ? `<img src="${escapeHTML(step.preview)}" alt="">` : "+"}</span><span class="ob-link">Choose a picture</span><input type="file" id="ob-file" accept="image/png,image/jpeg,image/webp" hidden></label>`;
    if (step.kind === "banner") return `<label class="ob-banner" id="ob-pick"><span class="ob-bpreview" id="ob-preview">${step.preview ? `<img src="${escapeHTML(step.preview)}" alt="">` : "+"}</span><span class="ob-link">Choose a wide picture</span><input type="file" id="ob-file" accept="image/png,image/jpeg,image/webp" hidden></label>`;
    if (step.kind === "text") return `<textarea id="ob-field" rows="${step.long ? 5 : 2}" maxlength="${step.max}" placeholder="Type here…">${escapeHTML(step.value || "")}</textarea><small class="ob-counter" id="ob-counter">0 / ${step.max}</small>`;
    if (step.kind === "email" || step.kind === "phone") return `<div class="ob-verify"><button type="button" class="ob-secondary" id="ob-send">Send code</button><input id="ob-code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="6-digit code" disabled><button type="button" class="ob-secondary" id="ob-confirm" disabled>Confirm</button></div>`;
    if (step.kind === "link") return `<div class="ob-linkbox"><a href="#" class="dir-link ob-cta" id="ob-go">${escapeHTML(step.cta)} →</a><button type="button" class="ob-secondary" id="ob-recheck">I have done it, check again</button></div>`;
    return "";
  }

  function say(text, bad) { const m = $("#ob-msg"); if (m) { m.textContent = text || ""; m.classList.toggle("is-bad", !!bad); } }

  function wire(step, slide) {
    if (step.kind === "image" || step.kind === "banner") {
      slide.querySelector("#ob-file").addEventListener("change", async e => {
        const file = e.target.files[0]; e.target.value = ""; if (!file) return;
        const blob = await prepareChosenFile(file, step.kind === "banner" ? { aspect: 3, title: "Shop banner" } : { aspect: 1, title: "Profile photo" });
        if (!blob) return;
        say("Uploading…");
        try {
          const url = await uploadPicture(blob, step.kind === "banner" ? "banner.jpg" : "photo.jpg");
          const r = await apiRequest(step.kind === "banner" ? "/api/profile/banner" : "/api/profile/image", { method: "PATCH", body: JSON.stringify(step.kind === "banner" ? { banner_image: url } : { profile_image: url }) });
          if (r.user) currentUser = r.user;
          step.preview = url; slide.querySelector("#ob-preview").innerHTML = `<img src="${escapeHTML(url)}" alt="">`;
          say("Saved."); setReady(true);
        } catch (err) { say(err.message, true); }
      });
    } else if (step.kind === "text") {
      const f = slide.querySelector("#ob-field"), c = slide.querySelector("#ob-counter");
      const upd = () => { c.textContent = `${f.value.length} / ${step.max}`; setReady(f.value.trim().length > 0); };
      f.addEventListener("input", upd); upd(); setReady(f.value.trim().length > 0);
    } else if (step.kind === "email" || step.kind === "phone") {
      const base = step.kind === "email" ? "/api/email" : "/api/phone", code = slide.querySelector("#ob-code"), conf = slide.querySelector("#ob-confirm"), send = slide.querySelector("#ob-send");
      send.addEventListener("click", async () => {
        send.disabled = true; say("Sending…");
        try { const r = await apiRequest(step.kind === "email" ? "/api/email/verify/send" : "/api/phone/send", { method: "POST" }); say(r.message || "Code sent."); code.disabled = false; conf.disabled = false; code.focus(); setTimeout(() => { send.disabled = false; send.textContent = "Send again"; }, 30000); }
        catch (err) { say(err.message, true); send.disabled = false; }
      });
      conf.addEventListener("click", async () => {
        if (code.value.trim().length < 4) { say("Enter the code we sent.", true); return; }
        conf.disabled = true;
        try { const r = await apiRequest(step.kind === "email" ? "/api/email/verify" : "/api/phone/verify", { method: "POST", body: JSON.stringify({ code: code.value.trim() }) }); if (r.user) currentUser = r.user; say("Verified."); setReady(true); }
        catch (err) { say(err.message, true); conf.disabled = false; }
      });
    } else if (step.kind === "link") {
      slide.querySelector("#ob-go").addEventListener("click", e => { e.preventDefault(); close(); setTimeout(() => window.gotoSetting?.(step.goto), 280); });
      slide.querySelector("#ob-recheck").addEventListener("click", async () => {
        const fresh = (await apiRequest("/api/onboarding")).steps.find(x => x.key === step.key);
        if (fresh?.done) { step.done = true; say("Done, thank you."); setReady(true); } else say("Not finished yet. Open the link above and save it there.", true);
      });
    }
  }

  async function saveCurrent() {
    const step = OB.steps[OB.i];
    if (step.kind !== "text") return;
    const value = $("#ob-field").value.trim();
    const r = await apiRequest("/api/profile/edit", { method: "PATCH", body: JSON.stringify({ [step.field]: value }) });
    if (r.user) currentUser = r.user;
  }

  async function go(delta) {
    if (OB.busy) return; OB.busy = true;
    try {
      if (delta > 0 && ready()) await saveCurrent();
      if (OB.i + delta >= OB.steps.length) { await finishAll(); return; }
      OB.i = Math.max(0, OB.i + delta); render(delta);
    } catch (err) { say(err.message, true); }
    finally { OB.busy = false; }
  }

  async function skip() {
    if (OB.busy) return; OB.busy = true;
    try { await apiRequest("/api/onboarding/skip", { method: "POST", body: JSON.stringify({ key: OB.steps[OB.i].key }) }); } catch (_) { /* skipping never blocks */ }
    OB.busy = false;
    if (OB.i + 1 >= OB.steps.length) await finishAll(); else { OB.i++; render(1); }
  }

  async function finishAll() {
    try { await apiRequest("/api/onboarding/finish", { method: "POST" }); } catch (_) { /* ignore */ }
    const stage = $("#ob-stage"); if (!stage) return;
    $(".ob-foot").innerHTML = `<button type="button" class="ob-next" id="ob-done">Start shopping</button>`;
    $("#ob-skip").hidden = true; $("#ob-count").textContent = "All set";
    stage.innerHTML = `<section class="ob-slide is-in ob-final"><svg class="ob-check" viewBox="0 0 270 270" aria-hidden="true"><path d="M37 177 Q56 205 75 240 C92 165 165 88 235 58"/></svg><h2>You are all set</h2><p class="ob-text">Anything you skipped can still be finished later: we will remind you now and then, or change it in Settings.</p></section>`;
    $("#ob-done").addEventListener("click", close);
  }

  /* ---- start ---- */
  async function start({ manual = false } = {}) {
    if (!currentUser || OB.el) return;
    let data;
    try { if (manual) await apiRequest("/api/onboarding/unskip", { method: "POST" }); data = await apiRequest("/api/onboarding"); } catch (_) { return; }
    const todo = data.steps.filter(s => !s.done && (manual || !s.skipped));
    if (!todo.length) { if (manual) showToast("Everything is set up. Nice work."); return; }
    if (!manual && !data.auto) return;
    OB.steps = todo.map(s => ({ ...s, ok: false, preview: s.kind === "image" ? currentUser.profile_image : s.kind === "banner" ? currentUser.banner_image : "", value: s.field ? currentUser[s.field] || "" : "" }));
    OB.i = 0; OB.mode = manual ? "manual" : "auto";
    build(); render(1);
    $("#ob-next").addEventListener("click", () => go(1));
    $("#ob-skip").addEventListener("click", skip);
    document.addEventListener("keydown", function esc(e) { if (!OB.el) { document.removeEventListener("keydown", esc); return; } if (e.key === "Escape") { /* slides are not dismissed by accident: use Skip */ } });
  }

  /* ---- reminder pop-up: at most twice a day, until "Don't show again" ---- */
  const dayKey = () => { const d = new Date(); return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`; };
  function shownToday() { try { const r = JSON.parse(localStorage.getItem("stech-ob-nag") || "{}"); return r.u === currentUser.id && r.d === dayKey() ? r.n : 0; } catch (_) { return 0; } }
  function markShown() { try { localStorage.setItem("stech-ob-nag", JSON.stringify({ u: currentUser.id, d: dayKey(), n: shownToday() + 1 })); } catch (_) { /* fine */ } }

  function closeNag() { const n = document.querySelector(".ob-nag"); n?.classList.remove("is-open"); setTimeout(() => n?.remove(), 250); }
  function showNag(data) {
    if (document.querySelector(".ob-nag") || OB.el) return;
    const wrap = document.createElement("div");
    wrap.className = "ob-nag"; wrap.setAttribute("role", "dialog"); wrap.setAttribute("aria-modal", "true"); wrap.setAttribute("aria-labelledby", "ob-nag-title");
    const list = data.titles.map(t => `<li>${escapeHTML(t)}</li>`).join("");
    wrap.innerHTML = `<div class="ob-nag-card"><div class="ob-ico">${svg("photo")}</div><h3 id="ob-nag-title">Finish setting up your account</h3>
      <p class="ob-text">${data.remaining} ${data.remaining === 1 ? "thing is" : "things are"} still missing. It only takes a minute.</p>
      <ul class="ob-nag-list">${list}${data.remaining > data.titles.length ? "<li>and more</li>" : ""}</ul>
      <button type="button" class="ob-next" id="ob-nag-go">Continue</button>
      <div class="ob-nag-row"><button type="button" class="ob-secondary" id="ob-nag-cancel">Later</button><button type="button" class="ob-quiet" id="ob-nag-off">Don't show again</button></div></div>`;
    document.body.appendChild(wrap);
    requestAnimationFrame(() => wrap.classList.add("is-open"));
    wrap.addEventListener("click", e => { if (e.target === wrap) closeNag(); });
    wrap.querySelector("#ob-nag-cancel").addEventListener("click", closeNag);
    wrap.querySelector("#ob-nag-go").addEventListener("click", () => { closeNag(); start({ manual: true }); });
    wrap.querySelector("#ob-nag-off").addEventListener("click", async () => { closeNag(); try { await apiRequest("/api/onboarding/nag-off", { method: "POST" }); } catch (_) { /* it will simply ask again */ } showToast("OK, we will not remind you again."); });
    markShown();
  }
  async function maybeNag() {
    if (!currentUser || OB.el || shownToday() >= 2) return;
    let data; try { data = await apiRequest("/api/onboarding"); } catch (_) { return; }
    if (data.remaining && !data.nag_off && !data.auto) showNag(data);
  }

  window.openOnboarding = start;
  window.maybeShowOnboardingReminder = maybeNag;

  /* when the signed-in person changes (sign-up, sign-in, page load) look once per person */
  function check() {
    if (!currentUser || OB.checkedFor === currentUser.id) return;
    OB.checkedFor = currentUser.id;
    setTimeout(async () => { await start(); maybeNag(); }, 1800);
  }
  const base = window.updateHeaderAccount;
  if (typeof base === "function") window.updateHeaderAccount = function () { const r = base.apply(this, arguments); try { check(); } catch (_) { /* never breaks the header */ } return r; };
})();
