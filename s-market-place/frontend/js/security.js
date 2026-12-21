"use strict";
/* ============================================================================
   security.js — account safety on the buyer/trader side:
   forgot password, changing the email (password + code), verifying the email,
   "Log out of all devices" and the recent sign-in activity.
   (Broken pictures are hidden here too, because the strict Content-Security-Policy
   does not allow inline onerror="" handlers.)
   ============================================================================ */

/* Pictures that fail to load: hide them (data-hide-broken) or remove them (data-remove-broken). */
document.addEventListener("error", event => {
  const image = event.target;
  if (!image || image.tagName !== "IMG") return;
  if (image.hasAttribute("data-hide-broken")) image.style.display = "none";
  else if (image.hasAttribute("data-remove-broken")) image.remove();
}, true);

/** A small pop-up that asks for one piece of text. Resolves with the text, or null when cancelled. */
function askText({ title, message = "", label = "", type = "text", inputmode = "", maxlength = 200, button = "Continue", extra = "" }) {
  const html = `
    <h2 id="ui-modal-title">${escapeHTML(title)}</h2>
    <p class="ui-message">${escapeHTML(message)}</p>
    <label class="payout-label" for="ask-text-input">${escapeHTML(label)}</label>
    <input id="ask-text-input" class="ask-text-input" type="${type}" ${inputmode ? `inputmode="${inputmode}"` : ""} maxlength="${maxlength}" autocomplete="${type === "password" ? "current-password" : "off"}" data-autofocus>
    ${extra}
    <p class="ui-error" role="alert"></p>
    <div class="ui-actions"><button type="button" class="outline-button" data-ui-cancel>Cancel</button><button type="button" class="primary-button" data-ui-ok>${escapeHTML(button)}</button></div>`;
  return uiDialog(html, () => {
    const value = document.getElementById("ask-text-input").value;
    if (!value.trim()) { setDialogError("Please fill this in."); return undefined; }
    return value;
  });
}

/* ---------------------------------------------------------------- forgot password */
async function forgotPasswordFlow() {
  const typed = document.getElementById("login-identity")?.value || "";
  const email = await askText({ title: "Reset your password", message: "Enter the email address of your account. We will email you a 6-digit code.",
                                label: "Email address", type: "email", button: "Send code" });
  if (email === null) return;
  try { showToast((await apiRequest("/api/password/forgot", { method: "POST", body: JSON.stringify({ email: email.trim() }) })).message); }
  catch (error) { showToast(error.message); return; }
  const code = await askText({ title: "Enter the code", message: "Check your email (and spam folder) for the 6-digit code.", label: "6-digit code", inputmode: "numeric", maxlength: 6, button: "Next" });
  if (code === null) return;
  const password = await askText({ title: "Choose a new password", message: "At least 8 characters.", label: "New password", type: "password", maxlength: 128, button: "Change password" });
  if (password === null) return;
  try {
    const result = await apiRequest("/api/password/reset", { method: "POST", body: JSON.stringify({ email: email.trim(), code: code.trim(), new_password: password }) });
    showToast(result.message);
    const feedback = document.getElementById("auth-feedback");
    if (feedback) feedback.textContent = result.message;
  } catch (error) { showToast(error.message); }
}

/* ---------------------------------------------------------------- changing the email */
async function finishEmailChange(newEmail) {
  const code = await askText({ title: "Confirm your new email", message: `We sent a 6-digit code to ${newEmail}. Enter it to finish the change.`, label: "6-digit code", inputmode: "numeric", maxlength: 6, button: "Confirm" });
  if (code === null) return;
  const result = await apiRequest("/api/email/change/confirm", { method: "POST", body: JSON.stringify({ code: code.trim() }) });
  currentUser = result.user;
  showToast(result.message);
}

/* ---------------------------------------------------------------- the settings card */
function securityCardHTML() {
  const verified = Boolean(currentUser.email_verified_at);
  return `<section id="security-section" class="panel-form">
    <h3>Sign-in safety</h3>
    <p class="muted">Email: <strong>${escapeHTML(currentUser.email)}</strong> ${verified ? '<span class="badge badge-paid">Verified</span>' : '<span class="badge badge-pending">Not verified</span>'}</p>
    <p class="muted" id="phone-verify-row"></p>
    <div class="pin-actions">
      ${verified ? "" : '<button type="button" class="outline-button" data-verify-email>Verify my email</button>'}
      <button type="button" class="outline-button is-danger-outline" data-logout-all>Log out of all devices</button>
    </div>
    <p class="muted">Use "Log out of all devices" if you signed in on a shared or lost phone. This device stays signed in.</p>
    <h4>Recent activity</h4>
    <div id="security-log" class="security-log"><p class="muted">Loading…</p></div>
    <p class="form-feedback" id="security-feedback" role="status"></p>
  </section>`;
}

async function loadSecurityLog() {
  const target = document.getElementById("security-log");
  if (!target) return;
  try {
    const { events } = await apiRequest("/api/security/log");
    target.innerHTML = events.length
      ? events.slice(0, 10).map(e => `<p class="security-log-row"><span>${escapeHTML(e.label)}${e.device ? ` <small class="muted">· ${escapeHTML(e.device)}</small>` : ""}</span><small class="muted">${escapeHTML(formatDate(e.created_at))}</small></p>`).join("")
      : '<p class="muted">Nothing yet.</p>';
  } catch (error) { target.innerHTML = `<p class="muted">${escapeHTML(error.message)}</p>`; }
}

/* ---------------------------------------------------------------- phone verification (text message) */
async function phoneVerifyFlow() {
  try {
    const status = await apiRequest("/api/phone/status");
    if (!status.enabled) { showToast("Phone verification is not switched on yet."); return false; }
    if (status.verified) { showToast("Your phone is already verified."); return true; }
    if (!status.has_phone) { showToast("Add a valid phone number in Settings → Profile first."); return false; }
    if (status.resend_in <= 0) showToast((await apiRequest("/api/phone/send", { method: "POST" })).message);
    for (;;) {
      const code = await askText({ title: "Verify your phone", message: `Enter the 6-digit code we texted to ${status.phone}.`, label: "6-digit code", inputmode: "numeric", maxlength: 6, button: "Verify" });
      if (code === null) return false;
      try {
        const result = await apiRequest("/api/phone/verify", { method: "POST", body: JSON.stringify({ code: code.trim() }) });
        currentUser = result.user;
        showToast(result.message);
        document.getElementById("security-section")?.remove();
        initSecuritySection();
        return true;
      } catch (error) { showToast(error.message); if (error.status !== 400) return false; }
    }
  } catch (error) { showToast(error.message); return false; }
}
window.phoneVerifyFlow = phoneVerifyFlow;

async function fillPhoneRow() {
  const row = document.getElementById("phone-verify-row");
  if (!row) return;
  try {
    const status = await apiRequest("/api/phone/status");
    if (!status.enabled) { row.remove(); return; }
    row.innerHTML = `Phone: <strong>${escapeHTML(status.phone || "not added")}</strong> ${status.verified ? '<span class="badge badge-paid">Verified</span>' : '<span class="badge badge-pending">Not verified</span>'}
      ${status.verified ? "" : '<div class="pin-actions"><button type="button" class="outline-button" data-verify-phone>Verify my phone</button></div>'}`;
  } catch (_) { row.remove(); }
}

function initSecuritySection() {
  const anchor = document.getElementById("password-form");
  if (!anchor || !currentUser || document.getElementById("security-section")) return;
  anchor.insertAdjacentHTML("afterend", securityCardHTML());
  loadSecurityLog();
  fillPhoneRow();
}

document.addEventListener("click", async event => {
  if (!event.target.closest) return;
  if (event.target.closest("[data-forgot-password]")) { forgotPasswordFlow(); return; }

  if (event.target.closest("[data-verify-phone]")) { await phoneVerifyFlow(); return; }

  if (event.target.closest("[data-verify-email]")) {
    try {
      showToast((await apiRequest("/api/email/verify/send", { method: "POST" })).message);
      const code = await askText({ title: "Verify your email", message: `Enter the 6-digit code we sent to ${currentUser.email}.`, label: "6-digit code", inputmode: "numeric", maxlength: 6, button: "Verify" });
      if (code === null) return;
      const result = await apiRequest("/api/email/verify", { method: "POST", body: JSON.stringify({ code: code.trim() }) });
      currentUser = result.user;
      showToast(result.message);
      document.getElementById("security-section")?.remove();
      initSecuritySection();
    } catch (error) { showToast(error.message); }
    return;
  }

  if (event.target.closest("[data-logout-all]")) {
    const sure = await confirmDanger({ title: "Log out of all devices?", message: "Every phone and computer signed in to your account will be signed out. This device stays signed in.", confirmLabel: "Log out everywhere" });
    if (!sure) return;
    try {
      const result = await apiRequest("/api/logout-all", { method: "POST" });
      localStorage.setItem(TOKEN_KEY, result.token);
      showToast(result.message);
      loadSecurityLog();
    } catch (error) { showToast(error.message); }
  }
});
