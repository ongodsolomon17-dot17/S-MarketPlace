/* Stech AI: the product-photo refiner.
   Opens from the crop screen (the "Stech AI" button) with the picture being cropped.
     StechAI.open({ productRef, imageUrl, onUse({ url }) })
   Step 1 picks a tool, step 2 compares original and result, with presets, a refine prompt, undo/redo, Previous, Retry and Use.
   Limits, switches and the attempt count all come from the server (/api/ai-image/config); nothing here can raise them.
   Until an admin switches a tool on AND a provider is connected, every tool shows "Coming soon" and generating
   explains that, without using an attempt. */
(function () {
  "use strict";
  const TOOLS = {
    rebrand:    { title: "Rebrand Product",    icon: "🏷", text: "Give your product a professional, branded look", about: "Create a polished, professional product presentation.", tag: "REBRAND" },
    upscale:    { title: "Upscale Resolution", icon: "⇧", text: "Enhance image quality up to 4K",                 about: "Prepare a sharper, higher-resolution product image.",   tag: "UPSCALE" },
    background: { title: "Change Background",  icon: "🖼", text: "Replace with a clean studio or lifestyle background", about: "Place your product in a clean studio or lifestyle scene.", tag: "BACKGROUND" },
    effects:    { title: "Apply AI Effects",   icon: "✨", text: "Add lighting, shadows and premium effects",       about: "Add refined lighting, shadows and premium visual effects.", tag: "AI EFFECTS" },
  };
  const PRESETS = [["enhance", "AI Enhance"], ["rebrand", "Rebrand"], ["background", "Background"], ["effects", "Effects"], ["upscale", "Upscale 4K"]];
  const SAMPLE_FILTER = {   // a stand-in so the compare slider can be tried; it is NOT the AI result and is labelled as a sample
    enhance: "saturate(1.08) contrast(1.06) brightness(1.04)", rebrand: "saturate(1.18) contrast(1.08)", background: "saturate(1.05) brightness(1.12)",
    effects: "contrast(1.12) saturate(1.2)", upscale: "contrast(1.08) brightness(1.04)",
  };
  const DEFAULT_CONFIG = { enabled: false, max_prompt: 200, remaining: 3, total: 3, subscriber: false, free_total: 3, subscribed_total: 30, features: { rebrand: false, upscale: false, background: false, effects: false } };

  const S = { cfg: { ...DEFAULT_CONFIG }, blob: null, image: null, tool: "rebrand", preset: "enhance", choicePrompt: "", history: [], at: -1, busy: false, onUse: null, root: null };
  const esc = text => String(text).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = selector => S.root.querySelector(selector);
  const toast = message => (typeof showToast === "function" ? showToast(message) : alert(message));
  const live = tool => Boolean(S.cfg.features && S.cfg.features[tool]);

  function build() {
    const root = document.createElement("div");
    root.className = "sai-modal";
    root.setAttribute("role", "dialog"); root.setAttribute("aria-modal", "true"); root.setAttribute("aria-label", "Stech AI");
    root.innerHTML = `
      <div class="sai-backdrop" data-sai-close></div>
      <section class="sai-window">
        <header class="sai-top">
          <div class="sai-top-left">
            <button type="button" class="sai-back" data-sai="back" aria-label="Back"><span aria-hidden="true">←</span><b data-sai-label="back">Back to crop</b></button>
            <div class="sai-brand"><img src="icons/stech-ai-icon.png" alt="" width="30" height="30"><span>Stech <b>AI</b></span><span class="sai-beta">BETA</span></div>
          </div>
          <div class="sai-top-actions">
            <div class="sai-history" data-sai="history" hidden>
              <button type="button" class="sai-icon" data-sai="undo" aria-label="Undo" title="Undo">↶</button>
              <button type="button" class="sai-icon" data-sai="redo" aria-label="Redo" title="Redo">↷</button>
            </div>
            <button type="button" class="sai-icon sai-x" data-sai-close aria-label="Close">×</button>
          </div>
        </header>
        <div class="sai-content">
          <section data-sai="choice">
            <div class="sai-intro">
              <p class="sai-kicker">✦ PRODUCT PHOTO AI <span class="sai-beta">BETA</span></p>
              <h2>Refine this photo <em>with AI</em></h2>
              <p>Your cropped photo is ready. Pick what you want to do with it.</p>
            </div>
            <div class="sai-original"><img data-sai="thumb" alt="Your photo"></div>
            <div class="sai-tools" data-sai="tools"></div>
            <div class="sai-prompt">
              <div class="sai-prompt-head"><label for="sai-choice-prompt">✦ Prompt <small>(optional)</small></label><span data-sai="choice-count"></span></div>
              <textarea id="sai-choice-prompt" rows="2" placeholder="Describe what you want… (e.g. “clean white studio background, soft shadow”)"></textarea>
            </div>
            <p class="sai-usage"><i></i><span data-sai="choice-usage"></span><em>Limits are managed by Stech Mart</em></p>
          </section>
          <section data-sai="result" hidden>
            <div class="sai-result-head">
              <div><p class="sai-kicker">AI WORKSPACE</p><h2 data-sai="tool-title"></h2><p data-sai="tool-about"></p></div>
              <span class="sai-tag" data-sai="tool-tag"></span>
            </div>
            <div class="sai-stage" data-sai="stage">
              <span class="sai-label sai-label-a">Original</span><span class="sai-label sai-label-b" data-sai="after-label">AI preview</span>
              <div class="sai-layer sai-before"><img data-sai="before" alt="Original"></div>
              <div class="sai-layer sai-after" data-sai="after-layer"><img data-sai="after" alt="Result"></div>
              <input type="range" min="0" max="100" value="50" class="sai-compare" data-sai="compare" aria-label="Compare original and result">
              <div class="sai-line" data-sai="line"><span>‹ ›</span></div>
              <div class="sai-status" data-sai="status"></div>
            </div>
            <div class="sai-presets" data-sai="presets">${PRESETS.map(([key, label]) => `<button type="button" class="sai-preset" data-preset="${key}"><span class="sai-thumb sai-thumb-${key}"></span><b>${label}</b></button>`).join("")}</div>
            <div class="sai-prompt">
              <div class="sai-prompt-head"><label for="sai-refine-prompt">✦ Prompt <small>(optional)</small></label><span data-sai="refine-count"></span></div>
              <textarea id="sai-refine-prompt" rows="2" placeholder="Refine the result… (e.g. “darker luxury background, softer light”)"></textarea>
            </div>
            <div class="sai-foot">
              <button type="button" class="sai-prev" data-sai="prev">‹ Previous</button>
              <button type="button" class="sai-retry" data-sai="retry"></button>
              <button type="button" class="sai-use" data-sai="use">Use ✓</button>
            </div>
            <div class="sai-foot-sub"><span class="sai-left" data-sai="left"></span><a class="sai-download" data-sai="download" href="#" hidden download>⬇ Download this photo</a></div>
            <p class="sai-note" data-sai="note" role="status"></p>
          </section>
        </div>
      </section>`;
    return root;
  }

  /* -------- drawing -------- */
  function counters() {
    const max = S.cfg.max_prompt;
    for (const [id, out] of [["#sai-choice-prompt", "choice-count"], ["#sai-refine-prompt", "refine-count"]]) {
      const box = $(id); box.maxLength = max; $(`[data-sai=${out}]`).textContent = `${box.value.length} / ${max} characters`;
    }
  }
  function usage() {
    const left = Math.max(0, Number(S.cfg.remaining) || 0);
    const more = !S.cfg.subscriber && S.cfg.subscribed_total > S.cfg.free_total ? ` Subscribers get up to ${S.cfg.subscribed_total}.` : "";
    const wait = left <= 0 && S.cfg.resets_in ? ` New edits in about ${S.cfg.resets_in >= 3600 ? Math.ceil(S.cfg.resets_in / 3600) + " h" : Math.max(1, Math.ceil(S.cfg.resets_in / 60)) + " min"}.` : (left > 0 ? " Used-up edits come back 24 hours after the last one is used." : "");
    $("[data-sai=choice-usage]").textContent = `${left} of ${S.cfg.total} AI ${S.cfg.total === 1 ? "edit" : "edits"} left on your account.${left > 0 ? "" : wait}${more}`;
    $("[data-sai=left]").textContent = `${left} ${left === 1 ? "edit" : "edits"} left`;
    const retry = $("[data-sai=retry]");
    retry.textContent = S.busy ? "Working…" : S.history.some(h => h.url) ? "⟳ Retry" : "✦ Generate";
    retry.disabled = S.busy || left <= 0;
  }
  function drawTools() {
    $("[data-sai=tools]").innerHTML = Object.entries(TOOLS).map(([key, t]) => `
      <button type="button" class="sai-tool" data-tool="${key}">
        <span class="sai-tool-icon" aria-hidden="true">${t.icon}</span>
        <span class="sai-tool-copy"><strong>${t.title}</strong><small>${t.text}</small><span class="sai-pill${live(key) ? " is-live" : ""}">${live(key) ? "Beta" : "Coming soon"}</span></span>
        <span class="sai-chev" aria-hidden="true">›</span>
      </button>`).join("");
  }
  function drawHistory() {
    const item = S.history[S.at] || {};
    $("[data-sai=history]").hidden = S.history.length < 2;
    $("[data-sai=undo]").disabled = S.at <= 0;
    $("[data-sai=redo]").disabled = S.at >= S.history.length - 1;
    const after = $("[data-sai=after]");
    after.src = item.url || S.image;
    after.style.filter = item.url ? "none" : SAMPLE_FILTER[S.preset] || "none";
    $("[data-sai=after-label]").textContent = item.url ? "AI result" : "Sample preview";
    $("[data-sai=status]").innerHTML = item.url ? "✓ AI result" : `<i></i> Sample preview · ${live(S.tool) ? "press Generate" : "this tool is coming soon"}`;
    const useBtn = $("[data-sai=use]"); useBtn.disabled = !item.url; useBtn.title = item.url ? "" : "Generate a result first";
    $("[data-sai=prev]").disabled = S.at <= 0;
    const dl = $("[data-sai=download]"); dl.hidden = !item.url; if (item.url) dl.href = item.download || item.url;
    $("[data-sai-label=back]").textContent = $("[data-sai=result]").hidden ? "Back to crop" : "Back to tools";
    S.root.querySelectorAll(".sai-preset").forEach(b => b.classList.toggle("is-on", b.dataset.preset === S.preset));
  }
  function showChoice() {
    $("[data-sai=choice]").hidden = false; $("[data-sai=result]").hidden = true;
    $("[data-sai=history]").hidden = true;
    $("[data-sai-label=back]").textContent = "Back to crop";
    $("#sai-choice-prompt").value = S.choicePrompt; counters(); usage();
  }
  function showResult(tool) {
    S.tool = tool; S.choicePrompt = $("#sai-choice-prompt").value.trim();
    const t = TOOLS[tool];
    $("[data-sai=tool-title]").textContent = t.title; $("[data-sai=tool-about]").textContent = t.about; $("[data-sai=tool-tag]").textContent = t.tag;
    $("[data-sai=before]").src = S.image;
    $("[data-sai=choice]").hidden = true; $("[data-sai=result]").hidden = false;
    S.history = [{ preset: S.preset, prompt: S.choicePrompt, url: null }]; S.at = 0;
    $("#sai-refine-prompt").value = S.choicePrompt;
    setCompare(50); counters(); usage(); drawHistory();
    $("[data-sai=note]").textContent = live(tool) ? "Each Generate or Retry uses one of your AI edits." : "AI generation for this tool is not available yet. Nothing is used up while you look around.";
  }
  function setCompare(value) {
    $("[data-sai=compare]").value = value;
    $("[data-sai=before]").parentElement.style.clipPath = `inset(0 ${100 - value}% 0 0)`;
    $("[data-sai=after-layer]").style.clipPath = `inset(0 0 0 ${value}%)`;
    $("[data-sai=line]").style.left = `${value}%`;
  }

  /* -------- actions -------- */
  async function generate() {
    if (S.busy) return;
    if (!live(S.tool)) { toast(`${TOOLS[S.tool].title} is coming soon. No edit was used.`); return; }
    if (S.cfg.remaining <= 0) { toast("You have used all your AI edits for now. They come back 24 hours after the last one was used."); return; }
    S.busy = true; usage();
    const retry = $("[data-sai=retry]"); retry.textContent = "Working…";
    try {
      const form = new FormData();
      form.append("image", S.blob, "photo.jpg"); form.append("tool", S.tool); form.append("preset", S.preset); form.append("prompt", $("#sai-refine-prompt").value.trim());
      const data = await apiRequest("/api/ai-image/jobs", { method: "POST", body: form });
      S.cfg.remaining = data.remaining; S.cfg.resets_in = data.resets_in;
      S.history = S.history.slice(0, S.at + 1);
      S.history.push({ preset: S.preset, prompt: $("#sai-refine-prompt").value, url: data.job.result_url, download: data.job.download_url }); S.at = S.history.length - 1;
      setCompare(50);
    } catch (error) { toast(error.message); }
    S.busy = false; usage(); drawHistory();
  }
  function step(delta) {
    const next = S.at + delta;
    if (next < 0 || next >= S.history.length) return;
    S.at = next; const item = S.history[S.at];
    S.preset = item.preset; $("#sai-refine-prompt").value = item.prompt || ""; counters(); drawHistory();
  }
  function close() {
    if (!S.root) return;
    document.removeEventListener("keydown", onKey, true);
    URL.revokeObjectURL(S.image);
    S.root.remove(); S.root = null; document.body.classList.remove("sai-open");
  }
  const onKey = event => { if (event.key === "Escape" && S.root) { event.stopPropagation(); if ($("[data-sai=result]").hidden) close(); else showChoice(); } };

  async function open({ blob, onUse } = {}) {
    if (S.root) close();
    S.blob = blob; S.image = URL.createObjectURL(blob); S.onUse = onUse; S.choicePrompt = ""; S.preset = "enhance"; S.busy = false;
    S.cfg = { ...DEFAULT_CONFIG };
    S.root = build(); document.body.appendChild(S.root); document.body.classList.add("sai-open");
    $("[data-sai=thumb]").src = S.image;
    document.addEventListener("keydown", onKey, true);
    S.root.addEventListener("click", event => {
      const t = event.target;
      if (t.closest("[data-sai-close]")) { close(); return; }
      const tool = t.closest("[data-tool]"); if (tool) { showResult(tool.dataset.tool); return; }
      const preset = t.closest("[data-preset]"); if (preset) { S.preset = preset.dataset.preset; S.history[S.at] && (S.history[S.at].preset = S.preset); drawHistory(); return; }
      const act = t.closest("[data-sai]")?.dataset.sai;
      if (act === "back") { if ($("[data-sai=result]").hidden) close(); else showChoice(); }
      else if (act === "prev") step(-1);
      else if (act === "retry") generate();
      else if (act === "undo") step(-1);
      else if (act === "redo") step(1);
      else if (act === "use") { const item = S.history[S.at]; if (!item?.url) { toast("Generate a result first, then tap Use."); return; } if (S.onUse) S.onUse({ url: item.url }); close(); }
    });
    S.root.addEventListener("input", event => {
      if (event.target.matches("textarea")) counters();
      if (event.target.matches("[data-sai=compare]")) setCompare(Number(event.target.value));
    });
    drawTools(); counters(); usage();
    try {                                                   // the real limits; the page above works with safe defaults until they arrive
      const { config } = await apiRequest("/api/ai-image/config");
      if (!S.root) return;
      S.cfg = { ...DEFAULT_CONFIG, ...config };
      drawTools(); counters(); usage();
    } catch (_) { /* stays on "coming soon" */ }
  }

  window.StechAI = { open, close };
})();

/* ---------------------------------------------------------------- admin: Stech AI switches and limits */
async function loadAdminAI(pane) {
  pane = pane || document.getElementById("admin-pane-ai");
  if (!pane) return;
  pane.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const d = await apiRequest("/api/admin/ai-image");
    const s = d.settings, tools = ["rebrand", "upscale", "background", "effects"];
    const names = { rebrand: "Rebrand Product", upscale: "Upscale Resolution", background: "Change Background", effects: "Apply AI Effects" };
    const used = d.usage.last_30_days;
    pane.innerHTML = `
      <section class="panel-form">
        <h3>Stech AI image studio</h3>
        <p class="muted">Providers are set on Render: <code>AI_IMAGE_PROVIDER</code> (all tools) and optionally <code>AI_IMAGE_PROVIDER_REBRAND</code>, <code>_UPSCALE</code>, <code>_BACKGROUND</code>, <code>_EFFECTS</code>; one key per provider as <code>AI_IMAGE_KEY_&lt;NAME&gt;</code>. Available: ${d.adapters.map(escapeHTML).join(", ")}. A provider without its key is off, and a tool never falls back to a different company.</p>
        <label class="switch-row"><span>Whole AI service</span><input type="checkbox" id="ai-enabled" ${s.enabled ? "checked" : ""}></label>
        ${tools.map(t => `<label class="switch-row"><span>${names[t]} <small class="muted">· ${d.providers[t].ready ? "provider: " + escapeHTML(d.providers[t].provider) : d.providers[t].unsupported ? escapeHTML(d.providers[t].provider) + " cannot do this tool" : d.providers[t].provider ? escapeHTML(d.providers[t].provider) + " is not ready (missing key, Cloudinary not set up, or unknown provider)" : "no provider"}</small></span><input type="checkbox" data-ai-tool="${t}" ${s.features[t] ? "checked" : ""}></label>`).join("")}
        <label>AI edits per trader (free) <input type="number" id="ai-tries" min="0" max="100" value="${s.max_tries}"></label>
        <label>AI edits per trader (subscribed) <input type="number" id="ai-tries-sub" min="0" max="1000" value="${s.max_tries_subscribed}"></label>
        <h3>Search by photo</h3>
        <fieldset class="engine-pick"><legend>How should photo search work?</legend>
          ${[["roboflow", "Roboflow (hosted look-alike search)"], ["siglip", "SigLIP (your own service)"], ["vision", "Vision AI (names the product, then normal search)"]].map(([k, label]) => {
            const e = d.visual.engines[k], on = k === "vision" ? d.vision.ready : e.ready;
            return `<label class="switch-row"><span><input type="radio" name="ps-engine" value="${k}" ${s.photo_search_engine === k ? "checked" : ""}> ${label} <small class="muted">· ${on ? "connected" : "not connected on Render"}${e ? " · " + e.indexed + " of " + e.eligible + " pictures fingerprinted" + (e.pending ? ", " + e.pending + " waiting" : "") : ""}</small></span></label>`; }).join("")}
        </fieldset>
        <p class="muted">${d.visual.pgvector ? "pgvector: on." : "<b>pgvector is not enabled</b> on the database, so look-alike search is off. Run <code>backend/sql/enable_pgvector.sql</code> once (Neon → SQL Editor)."} Roboflow: <code>ROBOFLOW_API_KEY</code>. SigLIP: <code>SIGLIP_URL</code> + <code>SIGLIP_TOKEN</code> (see <code>siglip_service/README.md</code>). Switching engine fingerprints the products again once; new and changed pictures are done automatically a few at a time.</p>
        <label>Minimum similarity for look-alikes (0.30–0.95) <input type="number" id="ps-minsim" min="0.3" max="0.95" step="0.01" value="${s.visual_min_similarity}"></label>
        <div class="row-actions"><button type="button" class="outline-button" id="ps-index">Index products now</button> <span class="muted" id="ps-index-out" role="status"></span></div>
        <p class="muted">Vision provider on Render: <code>AI_VISION_PROVIDER</code> (${d.vision.adapters.map(escapeHTML).join(" or ")}) with <code>AI_VISION_KEY_&lt;NAME&gt;</code> (or the same company's <code>AI_IMAGE_KEY_&lt;NAME&gt;</code>). Now: ${d.vision.ready ? "ready (" + escapeHTML(d.vision.provider) + ")" : "not ready (no provider or key)"}. Photos are never stored.</p>
        <label class="switch-row"><span>Photo search</span><input type="checkbox" id="ps-enabled" ${s.photo_search ? "checked" : ""}></label>
        <label>Photo searches per person per day <input type="number" id="ps-daily" min="1" max="500" value="${s.photo_search_daily}"></label>
        <label>"Identify with AI" in the product editor, per trader per day <input type="number" id="ps-ident" min="1" max="1000" value="${s.product_identify_daily}"></label>
        <label>Longest prompt (characters) <input type="number" id="ai-prompt" min="20" max="500" value="${s.max_prompt}"></label>
        <button type="button" class="primary-button" id="ai-save">Save</button>
        <p class="muted" id="ai-feedback" role="status"></p>
        <p class="muted">Last 30 days: ${used.jobs} requests, ${used.done} done, ${used.failed} failed. Counts only; prompts and pictures are not shown here. An edit that fails on the provider’s side is not counted against the trader.</p>
      </section>`;
    pane.querySelector("#ps-index").addEventListener("click", async event => {      // fingerprint a few at a time until none are waiting
      const button = event.currentTarget, out = pane.querySelector("#ps-index-out"); button.disabled = true;
      try {
        if (!await save()) { out.textContent = pane.querySelector("#ai-feedback").textContent; return; }   // the chosen engine is saved first
        let done = 0, failed = 0, pending = 1;
        while (pending > 0 && pane.isConnected) {
          const r = await apiRequest("/api/admin/ai-image/visual-index", { method: "POST", body: "{}" });
          done += r.done; failed += r.failed; pending = r.pending; out.textContent = `${r.engine}: ${done} done, ${failed} could not be read, ${pending} waiting…`;
          if (!r.done && !r.failed) break;
        }
        out.textContent = `Finished: ${done} done, ${failed} could not be read.`;
      } catch (error) { out.textContent = error.message; }
      finally { button.disabled = false; }
    });
    const save = async () => {
      const body = { enabled: pane.querySelector("#ai-enabled").checked, max_tries: pane.querySelector("#ai-tries").value, max_tries_subscribed: pane.querySelector("#ai-tries-sub").value, max_prompt: pane.querySelector("#ai-prompt").value, photo_search: pane.querySelector("#ps-enabled").checked, photo_search_daily: pane.querySelector("#ps-daily").value, product_identify_daily: pane.querySelector("#ps-ident").value, photo_search_engine: (pane.querySelector("[name=ps-engine]:checked") || {}).value || "vision", visual_min_similarity: pane.querySelector("#ps-minsim").value,
        features: Object.fromEntries([...pane.querySelectorAll("[data-ai-tool]")].map(b => [b.dataset.aiTool, b.checked])) };
      const out = pane.querySelector("#ai-feedback");
      try { await apiRequest("/api/admin/ai-image", { method: "PUT", body: JSON.stringify(body) }); out.textContent = "Saved."; return true; }
      catch (error) { out.textContent = error.message; return false; }
    };
    pane.querySelector("#ai-save").addEventListener("click", save);
  } catch (error) { pane.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}
document.addEventListener("DOMContentLoaded", () => { if (window.Staff) window.Staff.register("ai", pane => loadAdminAI(pane)); });
