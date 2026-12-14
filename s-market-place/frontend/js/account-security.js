/* Account security: optional two-step sign-in, the "where you're signed in" list, and a friendly nudge to turn two-step on. */

function securityAgo(iso) {
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 120) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} minutes ago`;
  if (seconds < 172800) return `${Math.floor(seconds / 3600)} hours ago`;
  return `${Math.floor(seconds / 86400)} days ago`;
}

/* ---------------------------------------------------------------- Settings cards */
const _renderSettingsSecurity = window.renderSettings;
window.renderSettings = function () {
  _renderSettingsSecurity.apply(this, arguments);
  const target = document.getElementById("settings-content");
  if (!currentUser || !target || document.getElementById("mfa-settings")) return;
  const holder = document.createElement("div");
  holder.innerHTML = `<section class="panel-form" id="mfa-settings"><h3>Two-step sign-in <span class="rec-badge" hidden>Recommended</span></h3><div class="fold-body"><p class="muted">Loading…</p></div></section>
    <section class="panel-form" id="devices-settings"><h3>Where you're signed in</h3><div class="fold-body"><p class="muted">Loading…</p></div></section>`;
  const anchor = document.getElementById("security-section");          // keep it next to "Sign-in safety"
  if (anchor) anchor.after(...holder.children); else target.append(...holder.children);
  loadMfaSettings(); loadDevicesSettings();
};

/** Settings sections start folded; this one starts open while two-step sign-in is off. */
function openMfaCard(box) {
  let tries = 0;
  const open = () => {
    const toggle = box.querySelector(".fold-toggle");
    if (toggle) { if (box.classList.contains("is-folded")) toggle.click(); return; }
    if (++tries < 8) setTimeout(open, 250);          // the folding script may not have run yet
  };
  open();
}

async function loadMfaSettings(notice = "") {
  const box = document.getElementById("mfa-settings");
  if (!box) return;
  const body = box.querySelector(".fold-body"), badge = box.querySelector(".rec-badge");
  try {
    const status = await apiRequest("/api/account/mfa");
    if (!status.available) { box.remove(); return; }
    badge.hidden = status.enabled;
    if (!status.enabled) openMfaCard(box);          // a recommended card should not hide behind a folded heading
    if (status.enabled) {
      body.innerHTML = `<p class="mfa-state is-on"><b>On.</b> Signing in needs your password and a code from your authenticator app.</p>
        <p class="muted">${status.recovery_left} recovery code${status.recovery_left === 1 ? "" : "s"} left. Each one works once if you lose your phone.</p>
        <p class="form-feedback" role="status">${escapeHTML(notice)}</p>
        <button type="button" class="outline-button" data-mfa-action="off">Turn off</button>`;
    } else {
      const trader = currentUser && currentUser.role === "trader";
      body.innerHTML = `<p>${trader ? "Your shop holds real money, so protect it. " : ""}Two-step sign-in adds a second check: a 6-digit code from an authenticator app (Google Authenticator, Microsoft Authenticator or Authy). Even if someone learns your password, they cannot get in without your phone.</p>
        <p class="form-feedback" role="status">${escapeHTML(notice)}</p>
        <button type="button" class="primary-button" data-mfa-action="on">Turn on two-step sign-in</button>`;
    }
  } catch (error) { body.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

function mfaBodyEl() { return document.querySelector("#mfa-settings .fold-body"); }

document.addEventListener("click", async event => {
  const button = event.target.closest?.("[data-mfa-action]");
  if (!button) return;
  const action = button.dataset.mfaAction, body = mfaBodyEl();
  if (action === "on") {
    body.innerHTML = `<form data-mfa-form="start" novalidate><label class="loc-field">Confirm your password<input type="password" autocomplete="current-password" name="password" required></label>
      <p class="form-feedback" role="alert"></p><button type="submit" class="primary-button">Continue</button> <button type="button" class="outline-button" data-mfa-action="cancel">Cancel</button></form>`;
  } else if (action === "off") {
    body.innerHTML = `<form data-mfa-form="stop" novalidate><label class="loc-field">Your password<input type="password" autocomplete="current-password" name="password" required></label>
      <label class="loc-field">Authenticator code (or a recovery code)<input type="text" name="code" inputmode="text" autocomplete="one-time-code" maxlength="16" required></label>
      <p class="form-feedback" role="alert"></p><button type="submit" class="primary-button">Turn off</button> <button type="button" class="outline-button" data-mfa-action="cancel">Cancel</button></form>`;
  } else if (action === "cancel" || action === "done") {
    loadMfaSettings();
  } else if (action === "copy") {
    try { await navigator.clipboard.writeText(button.dataset.text || ""); showToast("Copied."); } catch (e) { showToast("Select the text and copy it."); }
  }
});

document.addEventListener("submit", async event => {
  const form = event.target.closest?.("[data-mfa-form]");
  if (!form) return;
  event.preventDefault();
  const kind = form.dataset.mfaForm, feedback = form.querySelector(".form-feedback"), submit = form.querySelector("[type=submit]");
  const field = name => (form.elements[name]?.value || "").trim();
  submit.disabled = true; feedback.textContent = "Please wait…";
  try {
    if (kind === "start") {
      const r = await apiRequest("/api/account/mfa/start", { method: "POST", body: JSON.stringify({ password: form.elements.password.value }) });
      const grouped = r.secret.replace(/(.{4})/g, "$1 ").trim();
      mfaBodyEl().innerHTML = `<ol class="mfa-steps"><li>Open your authenticator app and add an account with this key:<div class="mfa-key"><code>${escapeHTML(grouped)}</code> <button type="button" class="outline-button" data-mfa-action="copy" data-text="${escapeHTML(r.secret)}">Copy</button></div>
        <p class="muted">On a phone you can also <a href="${escapeHTML(r.uri)}">open it in your authenticator app</a>.</p></li>
        <li>Enter the 6-digit code the app shows:</li></ol>
        <form data-mfa-form="enable" novalidate><input type="text" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="123456" required>
        <p class="form-feedback" role="alert"></p><button type="submit" class="primary-button">Turn on</button> <button type="button" class="outline-button" data-mfa-action="cancel">Cancel</button></form>`;
      return;
    }
    if (kind === "enable") {
      const r = await apiRequest("/api/account/mfa/enable", { method: "POST", body: JSON.stringify({ code: field("code") }) });
      const codes = r.recovery_codes.join("\n");
      mfaBodyEl().innerHTML = `<p class="mfa-state is-on"><b>Two-step sign-in is on.</b> Save these recovery codes somewhere private. Each one works once.</p>
        <pre class="mfa-codes">${escapeHTML(codes)}</pre>
        <button type="button" class="outline-button" data-mfa-action="copy" data-text="${escapeHTML(codes)}">Copy codes</button>
        <button type="button" class="primary-button" data-mfa-action="done">I have saved them</button>`;
      document.querySelector("#mfa-settings .rec-badge")?.setAttribute("hidden", "");
      localStorage.removeItem("mfaPromptUntil"); document.getElementById("mfa-prompt")?.remove();
      return;
    }
    if (kind === "stop") {
      const code = field("code"), body = { password: form.elements.password.value };
      if (/^\d{6}$/.test(code)) body.code = code; else body.recovery_code = code.toUpperCase();
      const r = await apiRequest("/api/account/mfa/disable", { method: "POST", body: JSON.stringify(body) });
      loadMfaSettings(r.message);
    }
  } catch (error) { feedback.textContent = error.message; submit.disabled = false; }
});

/* ---------------------------------------------------------------- where you're signed in */
async function loadDevicesSettings(notice = "") {
  const box = document.getElementById("devices-settings");
  if (!box) return;
  const body = box.querySelector(".fold-body");
  try {
    const { sessions } = await apiRequest("/api/account/sessions");
    body.innerHTML = `<p class="muted">Devices that are signed in to your account. Sign out any you do not recognise.</p>
      <ul class="device-list">${sessions.map(s => `<li class="device-row${s.current ? " is-current" : ""}">
        <span class="device-name"><b>${escapeHTML(s.device)}</b>${s.current ? ' <span class="rec-badge is-neutral">This device</span>' : ""}<small>${s.ip ? escapeHTML(s.ip) + " · " : ""}active ${escapeHTML(securityAgo(s.last_seen))}</small></span>
        ${s.current ? "" : `<button type="button" class="outline-button" data-session-end="${s.id}">Sign out</button>`}</li>`).join("") || '<li class="muted">No devices listed yet. They appear the next time you sign in.</li>'}</ul>
      <p class="form-feedback" role="status">${escapeHTML(notice)}</p>`;
  } catch (error) { body.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}
document.addEventListener("click", async event => {
  const button = event.target.closest?.("[data-session-end]");
  if (!button) return;
  button.disabled = true;
  try { const r = await apiRequest(`/api/account/sessions/${button.dataset.sessionEnd}`, { method: "DELETE" }); loadDevicesSettings(r.message); }
  catch (error) { showToast(error.message); loadDevicesSettings(); }
});

/* ---------------------------------------------------------------- a friendly, skippable nudge */
let mfaPromptChecked = null;
async function maybeShowMfaPrompt() {
  if (!currentUser || mfaPromptChecked === currentUser.id) return;
  mfaPromptChecked = currentUser.id;
  try {
    if (Number(localStorage.getItem("mfaPromptUntil") || 0) > Date.now()) return;
  } catch (e) { /* private mode: just show it */ }
  try {
    const status = await apiRequest("/api/account/mfa");
    if (!status.available || status.enabled || document.getElementById("mfa-prompt")) return;
    const trader = currentUser.role === "trader";
    const bar = document.createElement("div");
    bar.id = "mfa-prompt"; bar.className = "mfa-prompt"; bar.setAttribute("role", "region"); bar.setAttribute("aria-label", "Security recommendation");
    bar.innerHTML = `<span><b>${trader ? "Protect your shop and your money." : "Protect your account."}</b> Turn on two-step sign-in. It takes about a minute.</span>
      <span class="mfa-prompt-actions"><button type="button" class="primary-button" data-mfa-prompt="open">Turn on</button><button type="button" class="outline-button" data-mfa-prompt="later">Later</button></span>`;
    const header = document.querySelector(".site-header");
    (header ? header.after(bar) : document.body.prepend(bar));
  } catch (e) { /* not signed in any more, or offline: no nudge */ }
}
document.addEventListener("click", event => {
  const button = event.target.closest?.("[data-mfa-prompt]");
  if (!button) return;
  document.getElementById("mfa-prompt")?.remove();
  if (button.dataset.mfaPrompt === "later") { try { localStorage.setItem("mfaPromptUntil", String(Date.now() + 7 * 86400000)); } catch (e) { /* ignore */ } return; }
  showPage("settings");
  setTimeout(() => document.getElementById("mfa-settings")?.scrollIntoView({ behavior: "smooth", block: "center" }), 400);
});
const _updateHeaderAccountSecurity = window.updateHeaderAccount;
window.updateHeaderAccount = function () {
  const result = _updateHeaderAccountSecurity.apply(this, arguments);
  if (currentUser) setTimeout(maybeShowMfaPrompt, 2500); else { mfaPromptChecked = null; document.getElementById("mfa-prompt")?.remove(); }
  return result;
};
