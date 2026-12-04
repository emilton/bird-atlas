"use strict";
(() => {
  const runtime = window.birdAtlasMode, settings = window.birdAtlasSettings;
  if (!runtime || !settings) return;
  const $ = id => document.getElementById(id);
  const checkbox = $("embedded-mode"), microphone = $("embedded-microphone"), playback = $("settings-playback");
  const message = $("mode-status"), controls = $("mode-controls");
  let savedPlayback, playbackDraft, shown, saving = false, loaded = false;
  try { savedPlayback = localStorage.getItem("bird-atlas-playback") === "original" ? "original" : "enhanced"; }
  catch { savedPlayback = "enhanced"; }
  playbackDraft = savedPlayback;
  const draft = () => ({embedded:checkbox.checked, microphone:microphone.value || "primary"});
  const dirty = () => loaded && JSON.stringify(draft()) !== shown;
  window.birdAtlasModeDraft = draft;
  function render() {
    playback.querySelector('option[value="enhanced"]').disabled = checkbox.checked;
    playback.value = checkbox.checked ? "original" : playbackDraft;
    playback.disabled = checkbox.checked || !loaded;
    $("embedded-microphone-row").hidden = !runtime.hub || !checkbox.checked;
    $("mode-help").textContent = checkbox.checked ?
      "Uses one microphone and disables enhanced playback and spectrogram processing." :
      "Allows multiple microphones, enhanced playback and spectrograms.";
  }
  function changed() {
    render(); message.textContent = "Unsaved changes.";
    window.dispatchEvent(new Event("bird-atlas-mode-draft"));
  }
  checkbox.onchange = changed;
  microphone.onchange = changed;
  playback.onchange = () => { playbackDraft = playback.value; };
  settings.register("Station mode", {
    changed: dirty,
    validate() {
      if (!loaded || !runtime.known()) throw Error("Reload station mode before saving.");
      if (shown !== JSON.stringify(runtime.read())) throw Error("Station mode changed in another window. Reload before saving.");
    },
    async save() {
      saving = true;
      try {
        const value = await runtime.save(draft());
        shown = JSON.stringify(value); checkbox.checked = value.embedded; microphone.value = value.microphone;
        message.textContent = ""; render();
      } finally { saving = false; }
    }
  });
  settings.register("Audio playback", {
    changed: () => loaded && playbackDraft !== savedPlayback,
    async save() {
      try { localStorage.setItem("bird-atlas-playback", playbackDraft); }
      catch { throw Error("Allow website storage to save audio playback on this device."); }
      savedPlayback = playbackDraft;
      window.dispatchEvent(new Event("bird-atlas-playback-changed"));
    }
  });
  async function load() {
    await runtime.ready;
    if (!runtime.known()) throw Error("Could not load station mode. Reload to retry.");
    const value = runtime.read(); shown = JSON.stringify(value);
    if (runtime.hub) {
      let inputs;
      if (window.birdAtlasMicSettings) inputs = await window.birdAtlasMicSettings.ready;
      else {
        const response = await fetch("/api/microphones/settings", {cache:"no-store"});
        if (!response.ok) throw Error("Could not read station microphones.");
        inputs = await response.json();
      }
      microphone.replaceChildren(...inputs.filter(input => input.saved).map(input => new Option(input.name, input.id)));
    }
    microphone.value = value.microphone; checkbox.checked = value.embedded;
    loaded = true; controls.disabled = false; render();
    window.dispatchEvent(new Event("bird-atlas-mode-draft"));
  }
  window.addEventListener("bird-atlas-mode", event => {
    if (saving || !loaded || !runtime.known()) return;
    if (dirty()) { message.textContent = "Station mode changed in another window. Reload before saving."; return; }
    shown = JSON.stringify(event.detail); checkbox.checked = event.detail.embedded; microphone.value = event.detail.microphone;
    render(); window.dispatchEvent(new Event("bird-atlas-mode-draft"));
  });
  load().catch(error => { message.textContent = error.message; playback.disabled = true; });
})();
