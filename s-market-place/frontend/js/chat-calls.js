"use strict";
/* ============================================================================
   chat-calls.js — voice and video calls inside the chat (WebRTC).
   The sound and picture travel straight between the two devices; the server only passes the set-up
   messages (POST /api/chat/conversations/<id>/call) and the other side picks them up through the chat sync.
   Call servers come from /api/chat/config (a TURN server is needed for calls to work on every network).
   ============================================================================ */
(function () {
  const $ = (id) => document.getElementById(id);
  const C = { state: "idle", id: null, convId: null, kind: "voice", name: "", pc: null, local: null, remote: null, queued: [], remoteSet: false, started: 0, timer: null, ring: null, muted: false, cameraOff: false, sent: new Set() };
  const send = (action, extra = {}) => apiRequest(`/api/chat/conversations/${C.convId}/call`, { method: "POST", body: JSON.stringify({ action, call_id: C.id, kind: C.kind, ...extra }) });

  function overlay() {
    let el = $("call-overlay");
    if (!el) { el = document.createElement("div"); el.id = "call-overlay"; el.className = "call-overlay"; el.setAttribute("role", "dialog"); el.setAttribute("aria-modal", "true"); el.setAttribute("aria-label", "Call"); document.body.appendChild(el); }
    return el;
  }
  function render() {
    const el = overlay(); if (C.state === "idle") { el.hidden = true; el.innerHTML = ""; return; }
    el.hidden = false;
    const label = { calling: "Calling…", ringing: C.kind === "video" ? "Incoming video call" : "Incoming voice call", connecting: "Connecting…", connected: "" }[C.state];
    el.innerHTML = `
      <video id="call-remote" class="call-remote" autoplay playsinline ${C.kind === "video" ? "" : "hidden"}></video>
      <video id="call-local" class="call-local" autoplay playsinline muted ${C.kind === "video" ? "" : "hidden"}></video>
      <audio id="call-audio" autoplay></audio>
      <div class="call-info"><div class="call-avatar" aria-hidden="true">${escapeHTML((C.name || "?").slice(0, 1).toUpperCase())}</div><h2>${escapeHTML(C.name)}</h2><p id="call-status">${C.state === "connected" ? '<span id="call-time">0:00</span>' : escapeHTML(label)}</p></div>
      <div class="call-actions">
        ${C.state === "ringing" ? '<button type="button" class="call-btn call-accept" data-call-action="accept" aria-label="Accept">📞<span>Accept</span></button><button type="button" class="call-btn call-end" data-call-action="decline" aria-label="Decline">✕<span>Decline</span></button>'
          : `<button type="button" class="call-btn" data-call-action="mute" aria-pressed="${C.muted}" aria-label="Mute">${C.muted ? "🔇" : "🎤"}<span>${C.muted ? "Unmute" : "Mute"}</span></button>
             ${C.kind === "video" ? `<button type="button" class="call-btn" data-call-action="camera" aria-pressed="${C.cameraOff}" aria-label="Camera">${C.cameraOff ? "🚫" : "📷"}<span>${C.cameraOff ? "Camera on" : "Camera off"}</span></button>` : ""}
             <button type="button" class="call-btn call-end" data-call-action="end" aria-label="${C.state === "calling" ? "Cancel" : "End call"}">✕<span>${C.state === "calling" ? "Cancel" : "End"}</span></button>`}
      </div>`;
    attach();
  }
  function attach() {
    const r = $("call-remote"), l = $("call-local"), a = $("call-audio");
    if (l && C.local) l.srcObject = C.local;
    if (C.remote) { if (r) r.srcObject = C.remote; if (a && C.kind !== "video") a.srcObject = C.remote; }
  }

  async function media(kind) {
    try { return await navigator.mediaDevices.getUserMedia({ audio: true, video: kind === "video" ? { facingMode: "user" } : false }); }
    catch (_) { showToast(kind === "video" ? "Allow the camera and microphone to make a video call." : "Allow the microphone to make a call."); return null; }
  }
  function makePeer() {
    const cfg = (window.ChatState.config && window.ChatState.config.ice_servers) || [];
    const pc = new RTCPeerConnection({ iceServers: cfg });
    C.remote = new MediaStream();
    pc.ontrack = (e) => { e.streams[0].getTracks().forEach((t) => C.remote.addTrack(t)); attach(); };
    pc.onicecandidate = (e) => { if (e.candidate) send("signal", { data: { type: "candidate", candidate: e.candidate.candidate, sdpMid: e.candidate.sdpMid, sdpMLineIndex: e.candidate.sdpMLineIndex } }).catch(() => {}); };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "connected" && C.state !== "connected") { C.state = "connected"; C.started = Date.now(); render(); tick(); }
      if (pc.connectionState === "failed") { showToast("The call could not connect. Try again, or use messages."); finish(true); }
    };
    C.local.getTracks().forEach((t) => pc.addTrack(t, C.local));
    C.pc = pc; return pc;
  }
  const tick = () => { clearInterval(C.timer); C.timer = setInterval(() => { const s = Math.floor((Date.now() - C.started) / 1000), t = $("call-time"); if (t) t.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }, 500); };

  function reset() {
    clearInterval(C.timer); clearTimeout(C.ring);
    if (C.pc) { try { C.pc.close(); } catch (_) { /* ignore */ } }
    if (C.local) C.local.getTracks().forEach((t) => t.stop());
    Object.assign(C, { state: "idle", id: null, pc: null, local: null, remote: null, queued: [], remoteSet: false, muted: false, cameraOff: false });
    render();
  }
  // `notify`: tell the other side (we ended it). If they ended it, they already told the server.
  async function finish(notify, action = "end") {
    if (C.state === "idle") return;
    const duration = C.started ? Math.round((Date.now() - C.started) / 1000) : 0, convId = C.convId, id = C.id, wasConnected = C.state === "connected", wasCalling = C.state === "calling";
    if (notify && id) { try { await send(wasConnected ? "end" : wasCalling ? "cancel" : action, { duration }); } catch (_) { /* ignore */ } }
    reset();
  }

  async function start(kind) {
    const S = window.ChatState;
    if (C.state !== "idle") { showToast("You are already on a call."); return; }
    if (!S.activeId || !S.active || S.active.kind !== "direct") return;
    if (!window.RTCPeerConnection || !navigator.mediaDevices) { showToast("Calls are not supported on this browser."); return; }
    const stream = await media(kind); if (!stream) return;
    try {
      Object.assign(C, { convId: S.activeId, kind, name: S.active.other.name, local: stream, state: "calling" });
      const { call_id } = await apiRequest(`/api/chat/conversations/${C.convId}/call`, { method: "POST", body: JSON.stringify({ action: "invite", kind }) });
      C.id = call_id; render();
      C.ring = setTimeout(() => { if (C.state === "calling") { showToast("No answer."); finish(true); } }, 45000);
    } catch (error) { stream.getTracks().forEach((t) => t.stop()); C.state = "idle"; render(); showToast(error.message); }
  }

  async function accept() {
    const stream = await media(C.kind); if (!stream) { await finish(true, "decline"); return; }
    C.local = stream; C.state = "connecting"; clearTimeout(C.ring); render();
    try { await send("accept"); } catch (error) { showToast(error.message); reset(); }
  }

  async function onSignal(data) {
    if (!C.pc && C.state === "idle") return;
    if (data.type === "offer") {
      if (!C.pc) makePeer();
      await C.pc.setRemoteDescription({ type: "offer", sdp: data.sdp }); C.remoteSet = true;
      for (const c of C.queued.splice(0)) await C.pc.addIceCandidate(c).catch(() => {});
      const answer = await C.pc.createAnswer(); await C.pc.setLocalDescription(answer);
      await send("signal", { data: { type: "answer", sdp: answer.sdp } });
    } else if (data.type === "answer" && C.pc) {
      await C.pc.setRemoteDescription({ type: "answer", sdp: data.sdp }); C.remoteSet = true;
      for (const c of C.queued.splice(0)) await C.pc.addIceCandidate(c).catch(() => {});
    } else if (data.type === "candidate") {
      const cand = { candidate: data.candidate, sdpMid: data.sdpMid, sdpMLineIndex: data.sdpMLineIndex };
      if (C.pc && C.remoteSet) await C.pc.addIceCandidate(cand).catch(() => {}); else C.queued.push(cand);
    }
  }

  async function handle(event) {
    const p = event.payload;
    if (p.action === "invite") {
      if (C.state !== "idle") { return apiRequest(`/api/chat/conversations/${event.conversation_id}/call`, { method: "POST", body: JSON.stringify({ action: "busy", call_id: p.call_id, kind: p.kind }) }).catch(() => {}); }
      const conv = (window.ChatState.conversations || []).find((c) => c.id === event.conversation_id);
      Object.assign(C, { state: "ringing", id: p.call_id, convId: event.conversation_id, kind: p.kind, name: conv ? conv.other.name : "Someone" });
      render(); C.ring = setTimeout(() => { if (C.state === "ringing") reset(); }, 45000);
      return;
    }
    if (p.call_id !== C.id) return;
    if (p.action === "accept" && C.state === "calling") { C.state = "connecting"; clearTimeout(C.ring); render(); const pc = makePeer(); const offer = await pc.createOffer(); await pc.setLocalDescription(offer); await send("signal", { data: { type: "offer", sdp: offer.sdp } }); }
    else if (p.action === "signal" && p.data) await onSignal(p.data);
    else if (["decline", "busy", "cancel", "end"].includes(p.action)) { showToast({ decline: "Call declined.", busy: "They are on another call.", cancel: "Call cancelled.", end: "Call ended." }[p.action]); reset(); }
  }

  document.addEventListener("click", (event) => {
    const b = event.target.closest && event.target.closest("[data-call-action]"); if (!b) return;
    const a = b.dataset.callAction;
    if (a === "accept") accept(); else if (a === "decline") finish(true, "decline"); else if (a === "end") finish(true);
    else if (a === "mute" && C.local) { C.muted = !C.muted; C.local.getAudioTracks().forEach((t) => { t.enabled = !C.muted; }); render(); }
    else if (a === "camera" && C.local) { C.cameraOff = !C.cameraOff; C.local.getVideoTracks().forEach((t) => { t.enabled = !C.cameraOff; }); render(); }
  });
  window.addEventListener("beforeunload", () => { if (C.state !== "idle" && C.id) navigator.sendBeacon && 0; });
  window.ChatCalls = { handle, start, busy: () => C.state !== "idle", state: () => C.state };
})();
