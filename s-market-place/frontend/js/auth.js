"use strict";
/* ============================================================================
   auth.js — sign up / log in, the account screen and the Settings screen.

   Where does the account button take you?
     • guests  → the sign-up / log-in window
     • traders → the ADD-ITEM screen (trader dashboard). Their profile details are
                 tucked behind the "Settings" button.
     • buyers  → a small account screen (orders, cart) with a Settings button.
   ============================================================================ */

let activeAuthRole = "buyer";
let adminMfaChallenge = null;
let mfaEndpoint = "/api/admin/mfa/login";     // admins and everyone else use different endpoints; the server says which

/* ----------------------------------------------------------------------------
   The sign-up / log-in window
   ---------------------------------------------------------------------------- */
/** Open the window. `role` is "choices", "buyer", "trader" or "login". */
function openAuth(role = "choices") {
  document.getElementById("auth-overlay").hidden = false;
  document.getElementById("auth-form-wrap").hidden = true;
  document.getElementById("role-choices").hidden = false;
  document.getElementById("auth-feedback").textContent = "";
  activeAuthRole = role;
  if (role === "login") showAuthForm("login", "buyer");
  else if (role === "buyer" || role === "trader") showAuthForm("signup", role);
  else document.getElementById("auth-title").textContent = "How would you like to continue?";
}

/** Switch the form between "signup" and "login" for the chosen role. */
function showAuthForm(mode, role) {
  activeAuthRole = role;
  adminMfaChallenge = null;

  const signup = mode === "signup";
  const byId = id => document.getElementById(id);

  byId("role-choices").hidden = true;
  byId("auth-form-wrap").hidden = false;
  byId("auth-mode").value = mode;
  byId("auth-role").value = role;
  byId("signup-fields").hidden = !signup;
  byId("login-fields").hidden = signup;
  byId("admin-mfa-login-fields").hidden = true;
  byId("admin-mfa-login-code").required = false;
  byId("admin-mfa-login-code").value = "";

  document.querySelectorAll("#signup-fields input").forEach(input => { input.disabled = !signup; });
  document.querySelectorAll("#login-fields input").forEach(input => { input.disabled = signup; });

  byId("auth-password-label").hidden = !signup;
  byId("auth-password").hidden = !signup;
  byId("auth-password").required = signup;
  byId("login-password").required = !signup;
  byId("login-identity").required = !signup;
  byId("store-name-field").hidden = !(signup && role === "trader");
  byId("auth-store-name").required = signup && role === "trader";
  byId("signup-tab").classList.toggle("active", signup);
  byId("login-tab").classList.toggle("active", !signup);
  byId("auth-title").textContent = signup
    ? (role === "trader" ? "Create your trader account" : "Create your buyer account")
    : "Welcome back";
  byId("auth-submit").textContent = signup
    ? (role === "trader" ? "Create trader account" : "Create buyer account")
    : "Log in";
  byId("auth-feedback").textContent = "";
}

function closeAuth() {
  document.getElementById("auth-overlay").hidden = true;
}

/** Send the sign-up or log-in details to the backend. */
async function submitAuth(event) {
  event.preventDefault();
  const mode = document.getElementById("auth-mode").value;
  const feedback = document.getElementById("auth-feedback");
  const submitButton = document.getElementById("auth-submit");
  const value = id => document.getElementById(id).value.trim();

  const payload = mode === "signup"
    ? {
        role: activeAuthRole,
        first_name: value("auth-first"),
        last_name: value("auth-last"),
        username: value("auth-username"),
        email: value("auth-email"),
        country: document.getElementById("auth-country").value,
        ...(value("auth-national") ? { phone_national: value("auth-national") } : {}),
        password: document.getElementById("auth-password").value,
        store_name: value("auth-store-name")
      }
    : adminMfaChallenge
      ? {
          challenge: adminMfaChallenge,
          ...( /^\d{6}$/.test(value("admin-mfa-login-code"))
            ? { code: value("admin-mfa-login-code") }
            : { recovery_code: value("admin-mfa-login-code").toUpperCase() })
        }
      : {
          identity: value("login-identity"),
          password: document.getElementById("login-password").value
        };

  const endpoint = mode === "signup"
    ? "/api/register"
    : adminMfaChallenge
      ? mfaEndpoint
      : "/api/login";

  submitButton.disabled = true;
  feedback.textContent = "Please wait…";

  try {
    const result = await apiRequest(endpoint, {
      method: "POST",
      body: JSON.stringify(payload)
    });

    if (result.mfa_required) {
      adminMfaChallenge = result.challenge;
      mfaEndpoint = result.mfa_endpoint || "/api/admin/mfa/login";
      document.getElementById("login-fields").hidden = true;
      document.getElementById("admin-mfa-login-fields").hidden = false;
      document.getElementById("admin-mfa-login-code").required = true;
      document.getElementById("auth-title").textContent = "Verify it's you";
      submitButton.textContent = "Verify code";
      feedback.textContent = result.message;
      focusIfDesktop(document.getElementById("admin-mfa-login-code"));
      return;
    }

    if (result.token) {
      localStorage.setItem(TOKEN_KEY, result.token);
    }

    currentUser = result.user || (await apiRequest("/api/me")).user;
    adminMfaChallenge = null;

    closeAuth();
    updateHeaderAccount();
    renderAccount();
    showToast(result.message);
    loadHome();
    if (mode === "signup") offerSchatAccount();      // new members: offer an S-Chat account (see schat-bridge.js)

    if (currentUser.role === "trader") {
      showPage("trader-dashboard");
      const pendingSubscriptionReference =
        sessionStorage.getItem("smpPendingSubscriptionReference");

      if (pendingSubscriptionReference) {
        await confirmTraderSubscriptionPayment(pendingSubscriptionReference);
      } else if (sessionStorage.getItem("smpPendingReference")) {   // traders buy from other shops too
        await confirmPayment(sessionStorage.getItem("smpPendingReference"));
      } else if (window.checkoutPending) {
        window.checkoutPending = false;
        showPage("cart");
        await openCheckout();
      }
    } else if (sessionStorage.getItem("smpPendingReference")) {
      await confirmPayment(sessionStorage.getItem("smpPendingReference"));
    } else if (window.checkoutPending) {
      window.checkoutPending = false;
      await openCheckout();
    }
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    submitButton.disabled = false;
  }
}

/* ----------------------------------------------------------------------------
   Header / menu
   ---------------------------------------------------------------------------- */
/** Keep the header button and the bottom-menu label in step with who is signed in. */
function updateHeaderAccount() {
  if (typeof refreshMyLikes === "function") refreshMyLikes();      // fill in the hearts for this person
  if (typeof refreshNotificationBadge === "function") refreshNotificationBadge();
  const button = document.getElementById("header-account-button");
  if (button) button.title = currentUser ? `${currentUser.first_name} · ${currentUser.role}` : "Sign in / Join";
  if (typeof syncSubscriptionCrown === "function") syncSubscriptionCrown();
  else {
    const subscriptionButton = document.getElementById("header-subscription-button");
    if (subscriptionButton) subscriptionButton.hidden = !currentUser || currentUser.role !== "trader";
  }
  if ((!currentUser || currentUser.role !== "trader") && typeof closeTraderSubscriptionModal === "function") closeTraderSubscriptionModal();
  const label = document.getElementById("nav-account-label");
  if (label) label.textContent = currentUser && currentUser.role === "trader" ? "My shop" : "Account";
}

/** The header account button: sign in, or go to the right place for this account type. */
function openAccountArea() {
  if (!currentUser) openAuth("choices");
  else showPage(currentUser.role === "trader" ? "trader-dashboard" : "account");
}

async function logout() {
  try {
    await apiRequest("/api/logout", { method: "POST", body: JSON.stringify({}) });
    currentUser = null;
    localStorage.removeItem(TOKEN_KEY);
    updateHeaderAccount();
    renderAccount();
    showToast("Signed out.");
    showPage("home");
    loadHome();
  } catch (error) {
    showToast(error.message);
  }
}

/* ----------------------------------------------------------------------------
   Account screen (buyers; guests see a welcome)
   ---------------------------------------------------------------------------- */
/** Round profile picture, or a circle with the first letter of the name. */
function avatarHTML(user) {
  return user.profile_image
    ? `<img src="${escapeHTML(user.profile_image)}" alt="Profile picture" class="profile-picture">`
    : `<div class="account-avatar">${escapeHTML(user.first_name.slice(0, 1).toUpperCase())}</div>`;
}

function guestPromptHTML() {
  return `<h2>Welcome!</h2>
    <p>You can browse and add products without an account. Create a buyer account when you are ready to check out, or join as a trader to open a shop.</p>
    <div class="hero-actions">
      <button class="primary-button" type="button" data-open-auth="buyer">Create buyer account</button>
      <button class="outline-button" type="button" data-open-auth="trader">Create trader account</button>
      <button class="text-button" type="button" data-open-auth="login">Log in</button>
    </div>`;
}

function renderAccount() {
  const target = document.getElementById("account-content");
  if (!currentUser) { target.innerHTML = guestPromptHTML(); return; }
  const trader = currentUser.role === "trader";
  target.classList.toggle("is-buyer-home", !trader);
  if (!trader) {
    target.innerHTML = buyerAccountHTML(currentUser);
    fillAccountNumbers();
    return;
  }
  target.innerHTML = `
    <div class="profile-summary">${avatarHTML(currentUser)}
      <div><h2>Welcome back, ${escapeHTML(currentUser.first_name)}.</h2>
        <p><strong>${trader ? "Trader account" : "Buyer account"}</strong> · @${escapeHTML(currentUser.username)}</p></div>
    </div>
    <div class="hero-actions">
      ${trader
        ? '<button class="primary-button" type="button" data-page-link="trader-dashboard">Add an item</button>'
        : '<button class="primary-button" type="button" data-page-link="orders">My orders</button><button class="outline-button" type="button" data-page-link="cart">Go to cart</button>'}
      <button class="outline-button" type="button" data-page-link="activity">◷ Activity center</button>
      <button class="outline-button" type="button" data-page-link="settings">⚙ Settings</button>
      ${currentUser.is_admin ? '<button class="outline-button" type="button" data-page-link="admin">🛠 Admin</button>' : ""}
      <button class="text-button" type="button" data-logout>Log out</button>
    </div>`;
}

/* ----------------------------------------------------------------------------
   Settings screen: edit profile, picture and password
   ---------------------------------------------------------------------------- */
function renderSettings() {
  const target = document.getElementById("settings-content");
  if (!currentUser) { target.innerHTML = guestPromptHTML(); return; }
  if (typeof countryList !== "undefined" && !countryList) loadCountries().then(() => renderSettings());
  const trader = currentUser.role === "trader";
  const user = currentUser;
  target.innerHTML = `
    <div class="profile-summary">${avatarHTML(user)}
      <div><h2>${escapeHTML(user.first_name)} ${escapeHTML(user.last_name)}</h2>
        <p><strong>${trader ? "Trader account" : "Buyer account"}</strong> · @${escapeHTML(user.username)} · Account ID ${user.id}</p></div>
    </div>

    <section class="theme-preferences panel-form" id="theme-preferences" aria-labelledby="theme-preferences-title">
      <div class="theme-preferences-copy">
        <p class="eyebrow">DISPLAY</p>
        <h3 id="theme-preferences-title">Theme</h3>
        <p>Choose the look that feels right. Your choice is saved on this device.</p>
      </div>
      <fieldset class="theme-switcher" role="group" aria-label="Theme switcher">
        <legend>Choose a theme</legend>
        <label class="theme-btn" data-tooltip="Light Mode">
          <input type="radio" name="theme-preference" data-theme-choice value="light" aria-label="Switch to light theme" ${getThemePreference() === "light" ? "checked" : ""}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.3M12 19.2v2.3M2.5 12h2.3M19.2 12h2.3M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6"/></svg>
        </label>
        <label class="theme-btn" data-tooltip="Dark Mode">
          <input type="radio" name="theme-preference" data-theme-choice value="dark" aria-label="Switch to dark theme" ${getThemePreference() === "dark" ? "checked" : ""}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 14.2A8.6 8.6 0 0 1 9.8 3.5a8.6 8.6 0 1 0 10.7 10.7z"/></svg>
        </label>
      </fieldset>
    </section>

    <form id="profile-edit-form" class="panel-form">
      <h3>Edit your profile</h3>
      <label for="edit-first-name">First name</label>
      <input id="edit-first-name" name="first_name" value="${escapeHTML(user.first_name)}" minlength="2" required>
      <label for="edit-last-name">Last name</label>
      <input id="edit-last-name" name="last_name" value="${escapeHTML(user.last_name)}" minlength="2" required>
      <label for="edit-email">Email</label>
      <input id="edit-email" name="email" type="email" value="${escapeHTML(user.email)}" required>
      ${phoneFieldsHTML("edit", { country: user.country || "ng", national: nationalPart(user.phone, user.country || "ng"), locked: trader, label: "Country and phone number" })}
      ${trader ? `
        <label for="edit-store-name">Shop name</label>
        <input id="edit-store-name" name="store_name" value="${escapeHTML(user.store_name || "")}" required>
        <label for="edit-bio">Bio <small class="muted" id="edit-bio-count">${(user.bio || "").length}/120</small></label>
        <textarea id="edit-bio" name="bio" rows="2" maxlength="120" placeholder="A short line about you or your shop">${escapeHTML(user.bio || "")}</textarea>
        <label for="edit-store-description">Shop description</label>
        <textarea id="edit-store-description" name="store_description" rows="3">${escapeHTML(user.store_description || "")}</textarea>
        <label for="edit-shop-hashtags">Shop hashtags <small class="muted">(up to 10, help shoppers find your shop)</small></label>
        <input id="edit-shop-hashtags" name="shop_hashtags" maxlength="320" placeholder="#cosmetics #skincare #portharcourt" autocomplete="off" value="${escapeHTML((user.shop_hashtags || []).map(tag => "#" + tag).join(" "))}">` : ""}
      <label for="profile-picture-file">Profile picture</label>
      <input id="profile-picture-file" type="file" accept="image/png,image/jpeg,image/webp">
      <button class="primary-button" type="submit">Save profile changes</button>
      <p id="profile-feedback" class="form-feedback" role="status"></p>
    </form>

    ${trader ? bannerFormHTML(user) : ""}

    ${trader ? payoutFormHTML() : ""}

    <form id="password-form" class="panel-form">
      <h3>Change password</h3>
      <label for="current-password">Current password</label>
      <input id="current-password" type="password" autocomplete="current-password" required>
      <label for="new-password">New password (minimum 8 characters)</label>
      <input id="new-password" type="password" minlength="8" autocomplete="new-password" required>
      <button class="primary-button" type="submit">Change password</button>
      <p id="password-feedback" class="form-feedback" role="status"></p>
    </form>

    <div class="hero-actions">
      <button class="outline-button" type="button" data-page-link="${trader ? "trader-dashboard" : "account"}">← Back</button>
      ${user.is_admin ? '<button class="outline-button" type="button" data-page-link="admin">🛠 Admin</button>' : ""}
      <button class="text-button" type="button" data-logout>Log out</button>
    </div>`;
  if (trader) initBannerForm();                           // profile banner on the shop page
  document.getElementById("edit-bio")?.addEventListener("input", event => {
    document.getElementById("edit-bio-count").textContent = `${event.target.value.length}/120`;
  });
  if (trader) initPayoutAccountForm();                    // load the bank list and the saved account
  if (trader) initPinSection();                           // Security PIN card (see trader-tools.js)
  document.getElementById("profile-edit-form").addEventListener("submit", saveProfile);
  document.getElementById("password-form").addEventListener("submit", changePassword);
  if (typeof initSecuritySection === "function") initSecuritySection();   // sign-in safety card (see security.js)
}

/* ---- profile banner (the strip across the top of the shop page) ---- */
function bannerFormHTML(user) {
  return `
    <section id="banner-section" class="panel-form">
      <h3>Profile banner</h3>
      <p class="muted">The picture across the top of your shop page. The default colours stay until you set one.</p>
      <div class="store-cover banner-preview" aria-hidden="true">${user.banner_image ? `<img src="${escapeHTML(user.banner_image)}" alt="">` : ""}</div>
      <label for="banner-file">${user.banner_image ? "Change" : "Choose"} banner picture (wide pictures work best, max 5MB)</label>
      <input id="banner-file" type="file" accept="image/png,image/jpeg,image/webp">
      ${user.banner_image ? '<button class="outline-button" type="button" id="banner-remove">Use the default banner</button>' : ""}
      <p id="banner-feedback" class="form-feedback" role="status"></p>
    </section>`;
}

function initBannerForm() {
  const input = document.getElementById("banner-file");
  const feedback = document.getElementById("banner-feedback");
  async function save(url) {
    const result = await apiRequest("/api/profile/banner", { method: "PATCH", body: JSON.stringify({ banner_image: url }) });
    currentUser = result.user;
    const section = document.getElementById("banner-section");
    if (section) {                                       // redraw just this card, keeping the rest of the form as typed
      const open = !section.classList.contains("is-folded");
      const holder = document.createElement("div");
      holder.innerHTML = bannerFormHTML(currentUser);
      const fresh = holder.firstElementChild;
      section.replaceWith(fresh);
      initBannerForm();
      if (open) requestAnimationFrame(() => fresh.querySelector(".fold-toggle")?.click());
    }
    showToast(result.message);
  }
  input.addEventListener("change", async () => {
    const file = input.files[0];
    input.value = "";
    const blob = await prepareChosenFile(file, { aspect: 3, title: "Profile banner" });
    if (!blob) return;
    feedback.textContent = "Uploading…";
    try {
      await save(await uploadPicture(blob, "banner.jpg"));
    } catch (error) {
      feedback.textContent = error.message;
    }
  });
  document.getElementById("banner-remove")?.addEventListener("click", async () => {
    try { await save(""); } catch (error) { feedback.textContent = error.message; }
  });
}

/** Save profile details; if a picture was chosen, upload it to Cloudinary and save its link too. */
async function saveProfile(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const feedback = document.getElementById("profile-feedback");
  const payload = Object.fromEntries(new FormData(form).entries());
  const national = document.getElementById("edit-national").value.trim();
  if (national) payload.phone_national = national;
  if (!document.getElementById("edit-country").disabled) payload.country = document.getElementById("edit-country").value;
  const file = document.getElementById("profile-picture-file").files[0];
  try {
    if (String(payload.email || "").trim().toLowerCase() !== String(currentUser.email).toLowerCase()) {
      const password = await askText({ title: "Confirm it is you", message: "Enter your password to change your email. We will send a code to the new address.", label: "Your password", type: "password" });
      if (password === null) return;
      payload.current_password = password;
    }
    const result = await apiRequest("/api/profile/edit", { method: "PATCH", body: JSON.stringify(payload) });
    currentUser = result.user;
    if (result.email_pending) await finishEmailChange(result.email_pending);
    if (file) {
      const body = new FormData();
      body.append("image", file);
      const uploaded = await apiRequest("/api/upload-image", { method: "POST", body });
      const updated = await apiRequest("/api/profile/image", { method: "PATCH", body: JSON.stringify({ profile_image: uploaded.url }) });
      currentUser = updated.user;
    }
    renderSettings();
    renderAccount();
    updateHeaderAccount();
    showToast("Profile saved successfully.");
  } catch (error) {
    feedback.textContent = error.message;
  }
}

/** Change the password. The backend signs other devices out and gives this one a fresh token. */
async function changePassword(event) {
  event.preventDefault();
  const form = event.currentTarget;   // read it now: it is gone after the first `await`
  const feedback = document.getElementById("password-feedback");
  const sure = await confirmDanger({ title: "Change your password?", message: "You will use the new password the next time you log in." });
  if (!sure) return;
  const traderAccount = currentUser && currentUser.role === "trader";
  const pin = traderAccount ? await requirePin("Enter your PIN to change your password.") : "";
  if (pin === null) return;
  try {
    const payload = { current_password: document.getElementById("current-password").value, new_password: document.getElementById("new-password").value };
    if (pin) payload.pin = pin;
    const result = await apiRequest("/api/profile/password", { method: "POST", body: JSON.stringify(payload) });
    localStorage.setItem(TOKEN_KEY, result.token);
    form.reset();
    feedback.textContent = result.message;
    showToast(result.message);
  } catch (error) {
    feedback.textContent = error.message;
  }
}
