/* ============================================================================
   guide-links.js: wherever the app tells someone WHERE to do something ("Settings → Pickup address",
   "add your bank details in Settings"), that wording is a link that takes them there.
   gotoSetting(selector) opens Settings, opens the right card for traders, and highlights the section.
   linkifyDirections(root) turns direction phrases found in text into links (toasts, messages and notes).
   ============================================================================ */
(function () {
  /* phrase (case-insensitive)                                   → settings section it points to */
  const RULES = [
    [/Settings\s*(?:→|->|>)\s*Security\s*(?:→|->|>)\s*Verify my phone/i, "#security-section"],
    [/Settings\s*(?:→|->|>)\s*Pickup address/i, "#pickup-settings"],
    [/Settings\s*(?:→|->|>)\s*Payout account/i, "#payout-form"],
    [/Settings\s*(?:→|->|>)\s*Delivery pricing/i, "#delivery-mode-settings"],
    [/Settings\s*(?:→|->|>)\s*Profile/i, "#profile-edit-form"],
    [/Settings\s*(?:→|->|>)\s*Account/i, "#standing-settings"],
    [/(?:your )?bank details in Settings/i, "#payout-form"],
    [/Settings/, ""]                                                   // any other "Settings": the Settings page itself
  ];
  /* earliest direction phrase in a piece of text: [index, text, selector] or null */
  function findNext(text) {
    let best = null;
    RULES.forEach(([re, sel]) => { const m = re.exec(text); if (m && (!best || m.index < best[0] || (m.index === best[0] && m[0].length > best[1].length))) best = [m.index, m[0], sel]; });
    return best;
  }
  const ANY = { test: text => !!findNext(String(text)) };

  function gotoSetting(selector) {
    if (typeof showPage !== "function") return;
    showPage("settings");
    if (!selector) return;
    let tries = 0;
    const open = () => {
      const el = document.querySelector(selector);
      if (!el && tries++ < 12) { setTimeout(open, 120); return; }
      if (!el) return;
      const hubSection = el.closest("[data-sh-id]");                       // traders: the Settings cards, open the card holding it
      if (hubSection) document.querySelector(`[data-sh-open="${CSS.escape(hubSection.dataset.shId)}"]`)?.click();
      setTimeout(() => { el.scrollIntoView({ behavior: "smooth", block: "center" }); el.classList.add("sh-flash"); setTimeout(() => el.classList.remove("sh-flash"), 1800); }, 160);
    };
    setTimeout(open, 80);
  }

  /** Plain text in, safe HTML out, with the direction phrases as links. */
  function linkifyText(text) {
    let out = "", rest = String(text), m;
    while ((m = findNext(rest))) {
      out += escapeHTML(rest.slice(0, m[0])) + `<a href="#" class="dir-link" data-goto-setting="${m[2]}">${escapeHTML(m[1])}</a>`;
      rest = rest.slice(m[0] + m[1].length);
    }
    return out + escapeHTML(rest);
  }

  /** Link the direction phrases inside the text nodes under root (skips inputs, scripts and existing links). */
  function linkifyDirections(root) {
    if (!root || root.nodeType !== 1) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n => {
      if (!ANY.test(n.nodeValue) || n.nodeValue.length > 400) return NodeFilter.FILTER_REJECT;
      const p = n.parentElement; if (!p || p.closest("#page-settings, #page-trader-management, a, button, textarea, input, select, script, style, h1, h2, h3, label, .sh-hit, .sh-row, [data-no-linkify]")) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT; } });
    const hits = []; while (walker.nextNode()) hits.push(walker.currentNode);
    hits.forEach(node => { const span = document.createElement("span"); span.innerHTML = linkifyText(node.nodeValue); node.replaceWith(span); });
  }

  document.addEventListener("click", e => {
    const a = e.target.closest?.("[data-goto-setting]");
    if (!a) return;
    e.preventDefault(); e.stopPropagation();
    document.querySelector(".ob")?.remove(); document.body.classList.remove("ob-open");
    gotoSetting(a.dataset.gotoSetting);
  }, true);

  /* toasts: same text, with the direction as a link (the toast then accepts taps) */
  const baseToast = window.showToast;
  if (typeof baseToast === "function") {
    window.showToast = function (message) {
      baseToast.apply(this, arguments);
      const toast = document.getElementById("toast");
      if (toast && ANY.test(String(message))) { toast.innerHTML = linkifyText(message); toast.classList.add("has-link"); } else toast?.classList.remove("has-link");
    };
  }

  /* everything drawn later (error lines, notes, notifications) */
  let pending = new Set(), queued = false;
  new MutationObserver(list => {
    list.forEach(m => m.addedNodes.forEach(n => { if (n.nodeType === 1) pending.add(n); else if (n.nodeType === 3 && n.parentElement) pending.add(n.parentElement); }));
    if (queued) return; queued = true;
    requestAnimationFrame(() => { queued = false; const nodes = [...pending]; pending = new Set(); nodes.forEach(n => { if (n.isConnected && ANY.test(n.textContent || "")) linkifyDirections(n); }); });
  }).observe(document.body, { childList: true, subtree: true });

  window.gotoSetting = gotoSetting; window.linkifyDirections = linkifyDirections; window.linkifyText = linkifyText;
  linkifyDirections(document.body);
})();
