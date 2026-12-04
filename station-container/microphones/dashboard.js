"use strict";
(() => {
  let microphoneId = "primary", signature = "", pending = null;
  const microphoneNames = new Map();
  const changeKey = "bird-atlas-microphones-changed";
  function stationAudio(id) {
    const [source, clip] = String(id).split("/");
    return "/api/microphones/" + (clip ? source : "primary") + "/recordings/" + (clip || id);
  }
  function recordingSource(id) {
    if (microphoneId !== "all") return "";
    return microphoneNames.get(typeof id === "string" ? id.split("/")[0] : "primary");
  }
  async function refreshMicrophones() {
    if (pending) return pending;
    pending = (async () => {
      const response = await fetch("/api/microphones/stations", {cache: "no-store"});
      if (!response.ok) throw Error("Cannot read microphones");
      const inputs = await response.json();
      if (!inputs.length) throw Error("No microphones configured");
      const next = JSON.stringify(inputs);
      if (next === signature) return false;
      const changed = !!signature;
      signature = next;
      microphoneNames.clear();
      for (const input of inputs) microphoneNames.set(input.id, input.name);
      const menu = $("station"), url = new URL(location.href);
      const requested = url.searchParams.get("mic");
      const running = inputs.filter(input => input.running);
      const fallback = running.length > 1 ? "all" :
        (running[0] || inputs.find(input => input.enabled) || inputs[0]).id;
      microphoneId = microphoneNames.has(requested) || (requested === "all" && inputs.length > 1) ? requested : fallback;
      menu.replaceChildren(...inputs.map(item => new Option(item.name, item.id)));
      if (inputs.length > 1) menu.add(new Option("All", "all"));
      menu.value = microphoneId;
      menu.disabled = inputs.length === 1;
      menu.nextElementSibling.hidden = menu.disabled;
      menu.setAttribute("aria-label", "Microphone statistics");
      menu.onchange = () => {
        url.href = location.href;
        url.searchParams.set("mic", menu.value);
        location.assign(url);
      };
      return changed;
    })();
    try { return await pending; }
    finally { pending = null; }
  }
  async function chooseMicrophone() { await refreshMicrophones(); }
  function onSettingsChanged(callback) {
    window.addEventListener("storage", event => { if (event.key === changeKey) callback(); });
    window.addEventListener(changeKey, callback);
  }
  function basePath(datedDay) {
    return "/api/microphones/" + microphoneId + "/";
  }
  window.birdAtlasMicrophones = {chooseMicrophone, refreshMicrophones, onSettingsChanged,
                                basePath, stationAudio, recordingSource};
})();
