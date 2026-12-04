"use strict";
(() => {
  const options = /*STATION_MODE_OPTIONS*/;
  const key = "bird-atlas-station-mode";
  const api = options.hub ? "/api/microphones/settings" : "/api/detector";
  let mode = {embedded: true, microphone: "primary"}, etag, pending, known = false;
  const revisionTag = value => /^W\/"[a-f0-9]{64}"$/.test(value || "") ? value.slice(2) : value;
  function valid(value) {
    return value && typeof value.embedded === "boolean" && typeof value.microphone === "string"
      && /^(primary|[a-f0-9]{16})$/.test(value.microphone);
  }
  function apply(value) {
    mode = value;
    document.documentElement.toggleAttribute("data-station-embedded", mode.embedded);
    const render = () => {
      window.dispatchEvent(new CustomEvent("bird-atlas-mode", {detail: mode}));
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", render, {once:true});
    else render();
  }
  async function refresh() {
    if (pending) return pending;
    pending = (async () => {
      const response = await fetch(api + "?station-mode=1", {cache:"no-store", signal:AbortSignal.timeout(8000)});
      if (!response.ok) throw Error("Could not read station mode.");
      const value = await response.json();
      if (!valid(value)) throw Error("The station returned an invalid mode.");
      etag = revisionTag(response.headers.get("ETag"));
      const changed = !known || JSON.stringify(value) !== JSON.stringify(mode);
      known = true;
      if (changed) apply(value);
      return mode;
    })();
    try { return await pending; } finally { pending = null; }
  }
  async function save(value) {
    if (!known || !valid(value)) throw Error("Reload station mode before saving.");
    const response = await window.birdAtlasSettingsRequest(api, {method:"POST", cache:"no-store",
      headers:{"Content-Type":"application/json", ...(etag ? {"If-Match":etag} : {})},
      body:JSON.stringify(options.hub ? {id:"station-mode", mode:value} : {station_mode:value})});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || "Could not save station mode.");
    if (!valid(result)) throw Error("The station did not confirm the saved mode.");
    etag = revisionTag(response.headers.get("ETag")); known = true; apply(result);
    try { localStorage.setItem(key, String(Date.now())); } catch {}
    window.dispatchEvent(new Event("bird-atlas-microphones-changed"));
    return result;
  }
  apply({embedded:true, microphone:"primary"});
  const ready = refresh().catch(() => mode);
  window.birdAtlasMode = {ready, refresh, save, read:() => mode, known:() => known, hub:options.hub};
  window.addEventListener("storage", event => {
    if (event.key === key) refresh().catch(() => {});
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh().catch(() => {});
  });
  if (options.watch !== false) setInterval(() => { if (!document.hidden) refresh().catch(() => {}); }, 15000);
})();
