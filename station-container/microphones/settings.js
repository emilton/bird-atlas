"use strict";
(() => {
  const list = document.getElementById("mic-list");
  const status = document.getElementById("mic-status");
  const refresh = document.getElementById("scan-mics");
  let live = null;
  const models = new Map();
  let scanPending = Promise.resolve();
  const settings = window.birdAtlasSettings;
  if (!list || !settings) return;
  function notifyDashboards() {
    const key = "bird-atlas-microphones-changed";
    try { localStorage.setItem(key, String(Date.now()) + ":" + Math.random()); } catch {}
    window.dispatchEvent(new Event(key));
  }
  function element(tag, text) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    return el;
  }
  async function jsonResponse(response) {
    const maximum = 65536;
    let result;
    try {
      if (Number(response.headers.get("Content-Length")) > maximum) throw Error("Response too large");
      let text;
      if (response.body?.getReader) {
        const reader = response.body.getReader(), chunks = [];
        let size = 0;
        try {
          while (true) {
            const {value, done} = await reader.read();
            if (done) break;
            size += value.byteLength;
            if (size > maximum) { await reader.cancel(); throw Error("Response too large"); }
            chunks.push(value);
          }
        } finally { reader.releaseLock(); }
        const bytes = new Uint8Array(size);
        let offset = 0;
        for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
        text = new TextDecoder().decode(bytes);
      } else text = await response.text();
      if (text.length > maximum) throw Error("Response too large");
      result = JSON.parse(text);
    } catch {}
    if (!response.ok || !result || typeof result !== "object") {
      let message = "The station returned an unexpected response. Refresh Settings and try again.";
      if (!response.ok) message = typeof result?.error === "string" && result.error.length <= 300 ? result.error :
        "The microphone controls are temporarily unavailable. Try again in a moment.";
      if (response.status === 403) message = "This address is not authorized to change station settings.";
      if (response.status === 429) message = "Too many station requests. Wait a few seconds, then try again.";
      const error = Error(message); error.status = response.status; throw error;
    }
    return result;
  }
  async function request(path, body) {
    const options = body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {};
    const send = body && window.birdAtlasSettingsRequest ? window.birdAtlasSettingsRequest : fetch;
    const response = await send("/api/microphones/" + path, {...options, cache: "no-store"});
    return jsonResponse(response);
  }
  function release(session) {
    if (session.token) {
      fetch("/api/microphones/stop", {method: "POST", keepalive: true, headers: {"Content-Type": "application/json"},
        body: JSON.stringify({id: session.mic.id, token: session.token})}).catch(() => {});
    }
  }
  function stop() {
    if (!live) return;
    const session = live;
    live = null;
    clearTimeout(session.timeout);
    session.controller.abort();
    session.context.close().catch(() => {});
    session.panel.remove();
    session.button.textContent = "Live feed";
    session.button.setAttribute("aria-label", "Live feed for " + session.mic.name);
    session.button.setAttribute("aria-pressed", "false");
    session.state.textContent = "";
    release(session);
  }
  window.addEventListener("pagehide", stop);

  function playbackTimeout(session, ms) {
    clearTimeout(session.timeout);
    session.timeout = setTimeout(() => {
      if (live !== session) return;
      stop();
      status.textContent = "Live audio stopped responding. Press Live feed to reconnect.";
    }, ms);
  }

  async function playLive(session, replace) {
    const {context, gain, mic, clock} = session;
    // Resume inside the click gesture, before requesting microphone access from the station.
    await context.resume();
    if (live !== session) return;
    const grant = await request("listen", {id: mic.id, replace});
    session.token = grant.url.split("/").pop();
    if (live !== session) { release(session); return; }

    // Fetch once: media-element range probes and retries would consume the single-use ticket.
    const response = await fetch(grant.url, {headers: {Accept: "audio/L16"}, cache: "no-store",
      signal: session.controller.signal});
    if (!response.ok) await jsonResponse(response);
    if (!response.headers.get("Content-Type")?.toLowerCase().startsWith("audio/l16;")) {
      throw Error("The station sent an unexpected audio format. Refresh Settings and try again.");
    }
    const reader = response.body.getReader();
    const rate = 24000, frames = 2400;
    const packet = new Uint8Array(frames * 2), samples = new DataView(packet.buffer);
    let used = 0, next = 0, played = 0;
    try {
      while (live === session) {
        const {value, done} = await reader.read();
        if (done) throw Error("Live feed ended. Press Live feed to reconnect.");
        for (let offset = 0; offset < value.length;) {
          const size = Math.min(packet.length - used, value.length - offset);
          packet.set(value.subarray(offset, offset + size), used);
          offset += size; used += size;
          if (used < packet.length) continue;
          used = 0;
          // Avoid accumulating delayed audio when the browser delivers a burst of bytes.
          if (next - context.currentTime > 0.8) continue;
          const buffer = context.createBuffer(1, frames, rate), channel = buffer.getChannelData(0);
          for (let i = 0; i < frames; i++) channel[i] = samples.getInt16(i * 2, false) / 32768;
          const source = context.createBufferSource();
          source.buffer = buffer;
          source.connect(gain);
          source.onended = () => {
            source.disconnect();
            if (live !== session) return;
            if (played === 0) {
              status.textContent = "Listening to " + mic.name + ".";
              session.state.textContent = "Live feed";
            }
            played += frames;
            if (played === frames || played % rate === 0) {
              const seconds = Math.floor(played / rate);
              clock.textContent = "Live · " + Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
              playbackTimeout(session, 12000);
            }
          };
          if (next < context.currentTime + 0.01) next = context.currentTime + 0.15;
          source.start(next);
          next += buffer.duration;
        }
      }
    } finally {
      reader.releaseLock();
    }
  }
  function row(mic) {
    const form = element("div");
    form.className = "mic-row";
    form.dataset.microphone = mic.id;
    const info = element("div"), nameLabel = element("label", "Display name"), name = element("input");
    name.type = "text"; name.value = mic.name; name.required = true; name.maxLength = 64;
    nameLabel.append(name);
    const state = element("small");
    state.id = "microphone-state-" + mic.id;
    info.append(nameLabel, element("small", mic.detail), state);
    const actions = element("div"); actions.className = "actions";
    const enableLabel = element("label"), enabled = element("input");
    enabled.type = "checkbox"; enabled.checked = mic.enabled;
    enabled.disabled = !!mic.restricted;
    enableLabel.append(enabled, " Monitor");
    const listen = element("button", "Live feed");
    listen.type = "button"; listen.className = "secondary"; listen.disabled = !mic.connected || !!mic.restricted;
    listen.setAttribute("aria-pressed", "false");
    listen.setAttribute("aria-describedby", state.id);
    let replace = mic.state === "Live feed";
    function labelButton() {
      listen.textContent = replace ? "Restart live feed" : "Live feed";
      listen.setAttribute("aria-label", listen.textContent + " for " + mic.name);
    }
    labelButton();
    listen.onclick = async () => {
      const wasListening = live?.button === listen;
      stop();
      if (wasListening) { status.textContent = "Live feed stopped."; return; }
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (!Audio) { status.textContent = "This browser does not support live audio playback."; return; }
      let session;
      try {
        const context = new Audio(), gain = context.createGain();
        const panel = element("div"), clock = element("span", "Connecting…"), volumeLabel = element("label", "Volume ");
        panel.className = "mic-player";
        const volume = element("input");
        volume.type = "range"; volume.min = "0"; volume.max = "100"; volume.value = "100";
        volume.oninput = () => gain.gain.setTargetAtTime(Number(volume.value) / 100, context.currentTime, 0.02);
        volumeLabel.append(volume); panel.append(clock, volumeLabel); info.append(panel);
        gain.connect(context.destination);
        session = {context, gain, mic, clock, panel, state, button: listen, controller: new AbortController()};
        live = session;
        listen.textContent = "Stop feed"; listen.setAttribute("aria-pressed", "true");
        listen.setAttribute("aria-label", "Stop live feed for " + mic.name);
        status.textContent = "Opening " + mic.name + "…";
        playbackTimeout(session, 45000);
        const takingOver = replace;
        replace = false;
        await playLive(session, takingOver);
      } catch (e) {
        if (session && live !== session) return;
        stop();
        replace = e.status === 409;
        labelButton();
        if (replace) state.textContent = "Live feed in another tab";
        status.textContent = e.message;
      }
    };
    const model = {mic, name, enabled, listen, state, baseline:{name:mic.name, enabled:mic.enabled}};
    models.set(mic.id, model);
    actions.append(enableLabel, listen); form.append(info, actions); return form;
  }
  function value(model) { return {name:model.name.value.trim(), enabled:model.enabled.checked}; }
  function changed(model) { return JSON.stringify(value(model)) !== JSON.stringify(model.baseline); }
  function syncRestrictions() {
    const mode = window.birdAtlasModeDraft?.() || window.birdAtlasMode?.read();
    for (const [id, model] of models) {
      const restricted = mode ? mode.embedded && id !== mode.microphone : !!model.mic.restricted;
      const browsing = !restricted && (mode ? mode.embedded : model.mic.browsing_paused === true);
      model.name.disabled = model.enabled.disabled = restricted;
      model.listen.disabled = !model.mic.connected || restricted || browsing;
      model.listen.title = browsing ? "Live feed is unavailable while browsing in Embedded mode." : "";
      if (restricted) model.state.textContent = "Unavailable in Embedded mode.";
      else if (browsing) model.state.textContent = model.listen.title;
      else if (live?.button !== model.listen) model.state.textContent = "";
    }
  }
  settings.register("Microphones", {
    changed: () => Array.from(models.values()).some(changed),
    validate() {
      const names = new Set();
      const mode = window.birdAtlasModeDraft?.() || window.birdAtlasMode?.read();
      for (const [id, model] of models) {
        if (!model.mic.saved && !changed(model)) continue;
        const desired = value(model), name = desired.name.toLocaleLowerCase();
        if (!desired.name || desired.name.length > 64 || /[\x00-\x1f\x7f]/.test(desired.name)) throw Error("Enter a microphone name of 1–64 characters.");
        if (name === "all" || (names.has(name) && (changed(model) || model.mic.saved))) throw Error("Choose a distinct name for each microphone.");
        names.add(name);
        if (changed(model) && mode?.embedded && id !== mode.microphone)
          throw Error("Switch off Embedded mode before changing " + model.mic.name + ".");
      }
    },
    async save() {
      await scanPending;
      stop(); let wrote = false, uncertain = false, waiting = false;
      try {
        for (const model of models.values()) {
          if (!changed(model)) continue;
          const desired = value(model);
          await request("settings", {id:model.mic.id, ...desired, before:model.mic.saved});
          uncertain = true;
          const actual = (await request("settings")).find(input => input.id === model.mic.id);
          if (!actual || actual.saved?.name !== desired.name || actual.saved?.enabled !== desired.enabled)
            throw Error("The station did not confirm the microphone settings. Refresh inputs and try again.");
          wrote = true; uncertain = false;
          model.mic = actual; model.baseline = {...desired};
          notifyDashboards();
          if (actual.connected) {
            let confirmed = false;
            for (let attempt = 0; attempt < 12; attempt++) {
              const current = (await request("stations")).find(input => input.id === model.mic.id);
              if (current && current.enabled === desired.enabled &&
                  (current.running === desired.enabled || (desired.enabled && current.browsing_paused === true))) {
                confirmed = true; break;
              }
              status.textContent = "Settings saved. Monitoring is " + (desired.enabled ? "starting…" : "stopping…");
              await new Promise(resolve => setTimeout(resolve, 1500));
            }
            waiting ||= !confirmed;
          }
        }
        notifyDashboards();
        status.textContent = waiting ? "Settings saved. Monitoring is still updating." : "";
        return waiting ? "Monitoring is still updating; refresh inputs to check its status." : null;
      } catch (error) { if (wrote) error.saved = true; else if (uncertain) error.uncertain = true; status.textContent = error.message; throw error; }
    }
  });
  async function scan() {
    refresh.disabled = true;
    stop();
    try {
      const mics = await request("settings");
      const drafts = new Map(Array.from(models, ([id, model]) => [id, changed(model) ? {value:value(model), before:model.mic.saved, baseline:model.baseline} : null]));
      models.clear();
      const normal = mics.filter(mic => !mic.alternative || mic.saved);
      const alternatives = mics.filter(mic => mic.alternative && !mic.saved);
      list.replaceChildren(...normal.map(row));
      if (alternatives.length) {
        const details = element("details");
        details.className = "mic-alternatives";
        details.append(element("summary", "Other Mac audio inputs"),
          element("p", "Alternate capture routes from the same audio hardware. Use the built-in microphone unless you need a different input."),
          ...alternatives.map(row));
        list.append(details);
      }
      for (const [id, draft] of drafts) if (draft && models.has(id)) {
        const model = models.get(id); model.name.value = draft.value.name; model.enabled.checked = draft.value.enabled;
        model.mic.saved = draft.before; model.baseline = draft.baseline;
      }
      syncRestrictions(); status.textContent = "";
      return mics;
    }
    finally { refresh.disabled = false; }
  }
  function refreshInputs() { scanPending = scan(); return scanPending; }
  refresh.onclick = () => { refreshInputs().catch(error => { status.textContent = error.message; }); };
  window.addEventListener("bird-atlas-mode", syncRestrictions);
  window.addEventListener("bird-atlas-mode-draft", syncRestrictions);
  window.addEventListener("bird-atlas-settings-saved", () => { refreshInputs().catch(error => { status.textContent = error.message; }); });
  const ready = refreshInputs();
  window.birdAtlasMicSettings = {ready};
  ready.catch(error => { status.textContent = error.message; });
})();
