"use strict";
(() => {
  const support = document.querySelector("script[data-portal-presence]");
  if (!support || window.birdAtlasPortalPresence) return;
  window.birdAtlasPortalPresence = true;
  const endpoint = support.dataset.endpoint || "/api/portal/presence", throttle = 5000;
  const events = ["pointerdown", "pointermove", "keydown", "touchstart", "scroll", "click"];
  const bytes = new Uint8Array(16);
  if (window.crypto?.getRandomValues) window.crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  const session = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
  let enabled = false, leased = false, lastSent = -Infinity, pending, note, noteTimer;

  function configured() {
    const mode = window.birdAtlasMode;
    return mode && (!mode.known || mode.known()) ? mode.read().embedded : support.dataset.embedded === "true";
  }
  function hideNote() {
    clearTimeout(noteTimer);
    if (note) note.hidden = true;
  }
  function showNote(remaining) {
    const main = document.querySelector("main");
    if (!main) return;
    if (!note) {
      note = document.createElement("p");
      note.dataset.portalPresenceStatus = "";
      note.setAttribute("role", "status");
      note.style.cssText = "margin:0 0 1rem;color:#58685f;font-size:.85rem;line-height:1.4";
      main.prepend(note);
    }
    note.textContent = "Browsing priority · Recording resumes after one minute without interaction.";
    note.hidden = false;
    clearTimeout(noteTimer);
    // This only clears an old status label; it never renews a server lease.
    noteTimer = setTimeout(hideNote, Math.min(60, Math.max(0, remaining)) * 1000);
  }
  function release() {
    hideNote();
    if (pending) { pending.abort(); pending = null; }
    if (!leased) return;
    leased = false;
    const body = JSON.stringify({session, active:false});
    try {
      if (navigator.sendBeacon?.(endpoint, new Blob([body], {type:"application/json"}))) return;
    } catch {}
    try {
      fetch(endpoint, {method:"POST", headers:{"Content-Type":"application/json"}, body, keepalive:true}).catch(() => {});
    } catch {}
  }
  function configure(value) {
    const next = value === true;
    if (enabled === next) return;
    enabled = next;
    for (const event of events) window[next ? "addEventListener" : "removeEventListener"](event, interaction, {capture:true, passive:true});
    if (enabled) active(true);
    else release();
  }
  async function active(force = false) {
    if (!enabled || document.hidden || pending || (force && leased) || (!force && Date.now() - lastSent < throttle)) return;
    lastSent = Date.now();
    leased = true;
    const request = pending = new AbortController();
    const timeout = setTimeout(() => request.abort(), 4500);
    try {
      const response = await fetch(endpoint, {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({session, active:true}), signal:request.signal});
      if (!response.ok) return;
      const status = await response.json();
      if (pending !== request || document.hidden || !enabled) return;
      if (status.embedded === false) configure(false);
      else if (status.paused && Number.isFinite(status.remaining_s)) showNote(status.remaining_s);
    } catch {} finally {
      clearTimeout(timeout);
      if (pending === request) pending = null;
    }
  }
  function interaction(event) {
    if (event.isTrusted) active();
  }
  window.addEventListener("bird-atlas-mode", event => {
    // The mode loader first announces a conservative placeholder before its API read.
    if (window.birdAtlasMode?.known?.() === false) return;
    configure(event.detail?.embedded);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) release();
    else { configure(configured()); active(true); }
  });
  window.addEventListener("pagehide", release);
  window.addEventListener("pageshow", () => { if (!document.hidden) { configure(configured()); active(true); } });
  configure(configured());
})();
