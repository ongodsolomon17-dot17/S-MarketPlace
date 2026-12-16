"use strict";
/* ============================================================================
   external-auth.js — Cloudflare Turnstile ("are you human?") and "Continue with Google".
   Both stay completely invisible until the server reports their keys (set on Render):
   TURNSTILE_SITE_KEY + TURNSTILE_SECRET_KEY, and GOOGLE_CLIENT_ID.
   ============================================================================ */
(function () {
  let cfg = { turnstile_site_key: "", google_client_id: "" };
  let tsWidget = null, tsToken = "";

  const loadScript = src => new Promise((resolve, reject) => {
    const s = document.createElement("script"); s.src = src; s.async = true; s.onload = resolve; s.onerror = reject; document.head.appendChild(s);
  });

  /* ---- Turnstile: the token is added to sign up, log in and forgot-password requests ---- */
  const GUARDED = ["/api/login", "/api/register", "/api/password/forgot"];
  const plainApiRequest = window.apiRequest;
  window.apiRequest = async function (url, options = {}) {
    if (cfg.turnstile_site_key && GUARDED.includes(url) && typeof options.body === "string") {
      try { options = { ...options, body: JSON.stringify({ ...JSON.parse(options.body), turnstile_token: tsToken }) }; } catch (_) { /* leave as is */ }
      try { return await plainApiRequest(url, options); }
      finally { resetTurnstile(); }                // a token works once
    }
    return plainApiRequest(url, options);
  };

  function resetTurnstile() {
    tsToken = "";
    try { if (window.turnstile && tsWidget !== null) window.turnstile.reset(tsWidget); } catch (_) { /* ignore */ }
  }

  async function setupTurnstile() {
    const submit = document.getElementById("auth-submit"); if (!submit) return;
    const box = document.createElement("div"); box.id = "auth-turnstile"; box.className = "auth-turnstile";
    submit.insertAdjacentElement("beforebegin", box);
    await loadScript("https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit");
    tsWidget = window.turnstile.render(box, {
      sitekey: cfg.turnstile_site_key, theme: "auto", appearance: "interaction-only",
      callback: token => { tsToken = token; }, "expired-callback": () => { tsToken = ""; }, "error-callback": () => { tsToken = ""; }
    });
  }

  /* ---- Google ---- */
  function finishSignIn(result) {
    if (result.token) localStorage.setItem(TOKEN_KEY, result.token);
    return (result.user ? Promise.resolve(result.user) : apiRequest("/api/me").then(r => r.user)).then(user => {
      currentUser = user; adminMfaChallenge = null;
      closeAuth(); updateHeaderAccount(); renderAccount(); showToast(result.message || "You are now signed in."); loadHome();
      if (user.role === "trader") showPage("trader-dashboard");
    });
  }

  async function askRole(profile) {
    const html = `
      <h3 id="ui-modal-title">Welcome${profile.first_name ? ", " + escapeHTML(profile.first_name) : ""}!</h3>
      <p class="muted">${escapeHTML(profile.email || "")}</p>
      <p>Are you here to buy or to sell?</p>
      <label class="check-row"><input type="radio" name="g-role" value="buyer" checked> I want to buy</label>
      <label class="check-row"><input type="radio" name="g-role" value="trader"> I want to sell (trader)</label>
      <div id="g-store-wrap" hidden><label for="g-store">Shop name</label><input id="g-store" maxlength="120" autocomplete="organization"></div>
      <p class="ui-error" role="alert"></p>
      <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>Continue</button></div>`;
    const pending = uiDialog(html, () => {
      const role = document.querySelector('#ui-modal input[name="g-role"]:checked').value;
      const store = document.getElementById("g-store").value.trim();
      if (role === "trader" && !store) { setDialogError("Enter your shop name."); return undefined; }
      return { role, store_name: store };
    });
    document.querySelectorAll('#ui-modal input[name="g-role"]').forEach(r => r.addEventListener("change", () => {
      document.getElementById("g-store-wrap").hidden = document.querySelector('#ui-modal input[name="g-role"]:checked').value !== "trader";
    }));
    return pending;
  }

  async function onGoogleCredential(response) {
    const feedback = document.getElementById("auth-feedback");
    try {
      let body = { credential: response.credential };
      let result = await plainApiRequest("/api/auth/google", { method: "POST", body: JSON.stringify(body) });
      if (result.needs_profile) {
        const choice = await askRole(result);
        if (!choice) return;
        body = { ...body, ...choice };
        result = await plainApiRequest("/api/auth/google", { method: "POST", body: JSON.stringify(body) });
        if (result.token) offerSchatAccount?.();
      }
      if (result.mfa_required) {                      // two-step sign-in is on for this account
        showAuthForm("login", "buyer");
        adminMfaChallenge = result.challenge; mfaEndpoint = result.mfa_endpoint || mfaEndpoint;
        document.getElementById("login-fields").hidden = true;
        document.getElementById("admin-mfa-login-fields").hidden = false;
        document.getElementById("admin-mfa-login-code").required = true;
        document.getElementById("auth-title").textContent = "Verify it's you";
        document.getElementById("auth-submit").textContent = "Verify code";
        if (feedback) feedback.textContent = result.message;
        return;
      }
      await finishSignIn(result);
    } catch (error) { if (feedback) feedback.textContent = error.message; showToast(error.message); }
  }

  async function setupGoogle() {
    const feedback = document.getElementById("auth-feedback"); if (!feedback) return;
    const box = document.createElement("div"); box.id = "auth-external"; box.className = "auth-external";
    box.innerHTML = '<div class="auth-or"><span>or</span></div><div id="auth-google-btn" class="auth-google-btn"></div>';
    feedback.insertAdjacentElement("afterend", box);
    await loadScript("https://accounts.google.com/gsi/client");
    window.google.accounts.id.initialize({ client_id: cfg.google_client_id, callback: onGoogleCredential, ux_mode: "popup" });
    const draw = () => window.google.accounts.id.renderButton(document.getElementById("auth-google-btn"),
      { theme: "outline", size: "large", shape: "pill", text: "continue_with", width: Math.min(320, Math.max(220, (box.parentElement?.clientWidth || 300) - 8)) });
    draw();
    const mfa = document.getElementById("admin-mfa-login-fields");      // hide the Google button during the code step
    if (mfa) new MutationObserver(() => { box.hidden = !mfa.hidden; }).observe(mfa, { attributes: true, attributeFilter: ["hidden"] });
  }

  async function start() {
    try { cfg = { ...cfg, ...(await plainApiRequest("/api/public-config")) }; } catch (_) { return; }      // server unreachable: nothing changes
    if (cfg.turnstile_site_key) setupTurnstile().catch(() => { cfg.turnstile_site_key = ""; });             // (if Cloudflare is blocked, do not block people from typing)
    if (cfg.google_client_id) setupGoogle().catch(() => { document.getElementById("auth-external")?.remove(); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
