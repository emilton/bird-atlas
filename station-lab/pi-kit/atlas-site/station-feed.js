"use strict";

const micDashboard = document.body.hasAttribute("data-embedded") ? null : window.birdAtlasMicrophones;
let microphoneReady = !micDashboard;
const stationAudio = id => micDashboard ? micDashboard.stationAudio(id) : "/api/activity/recordings/" + id;
let previousDay = null;
let dayState = "Connecting to station";
let previousRegister = null;
let registerRequest = 0;
let fetchingDay = false;
let stationGeneration = 0;
let refreshAfterCurrent = false;
let requestedDay = null;
let stationToday = null;
let archivedDay = false;
let alertFirsts = null;
let alertSnapshot = null;
let recordingLinkHandled = false;
const stationResponses = new Map();
const stationResponseLimit = 12;
const stationResponseBytes = 2 * 1024 * 1024;
let stationResponseSize = 0;
let stationResponseGeneration = 0;

function forgetStationResponses() {
  stationResponseGeneration++;
  stationResponses.clear();
  stationResponseSize = 0;
}

function openLinkedRecording(result) {
  if (recordingLinkHandled) return;
  const clip = new URL(location.href).searchParams.get("clip");
  if (!clip || !/^\d{1,18}$/.test(clip)) return;
  const row = result.rows.find(row => String(row[3]).split("/").pop() === clip);
  recordingLinkHandled = true;
  if (!row || !row[4]) {
    $("star-status") && ($("star-status").textContent = "This recording is no longer available. Other saved calls are shown below.");
    return;
  }
  setView("station", null);
  filterLog(row[1]);
  limit = Math.max(limit, logRows().indexOf(row) + 1);
  drawLog();
  selectRecording(row);
}

function renderStationAlert() {
  const button = $("latest-alert");
  const current = alertSnapshot && alertSnapshot.date === alertSnapshot.today &&
    observations.date === alertSnapshot.date && !registerOpen;
  const alert = current ? latestBirdAlert(alertSnapshot.rows, alertFirsts) : null;
  button.hidden = !alert;
  if (!alert) return;
  const bird = observations.species[alert.row[1]];
  const label = (alert.first ? "First detection: " : "★ ") + bird.name + " · " + timestamp(alert.row[0]);
  if (button.textContent !== label) button.textContent = label;
  button.title = (alert.first ? "First-ever detection in this station’s history. " : "Starred bird detected. ") + "Select to show this bird.";
  button.onclick = () => { setView("station", null); filterLog(alert.row[1]); };
}
async function updateStationAlert(result) {
  const generation = stationGeneration;
  alertSnapshot = result;
  if (result.date !== result.today) { renderStationAlert(); return; }
  if (!alertFirsts || result.rows.some(row => !alertFirsts.has(row[1]))) {
    try {
      const history = await stationQuery("register");
      if (generation !== stationGeneration) return;
      alertFirsts = new Map(history.entries.map(([code, entry]) => [code, entry.first]));
    } catch { /* Starred alerts still work; retry lifetime history on the next poll. */ }
  }
  if (generation === stationGeneration) renderStationAlert();
}

async function stationQuery(view, params = {}) {
  const generation = stationResponseGeneration;
  const base = micDashboard?.basePath(params.date) || "/api/activity/";
  const url = new URL(base + view, location.origin);
  if (params.date) url.searchParams.set("date", params.date);
  if (params.from) url.searchParams.set("from", params.from);
  if (params.to) url.searchParams.set("to", params.to);
  if (params.species) url.searchParams.set("species", params.species);
  const key = url.href, cached = stationResponses.get(key);
  const headers = cached ? {"If-None-Match": cached.tag} : {};
  // Keep decoded responses bounded. Explicit revalidation avoids repeatedly
  // downloading and parsing an unchanged day on the Pi's small web server.
  const response = await fetch(url, {cache: cached ? "no-store" : "no-cache", headers, signal: AbortSignal.timeout(9000)});
  if (response.status === 304 && cached) {
    if (stationResponses.get(key) === cached) {
      stationResponses.delete(key);
      stationResponses.set(key, cached);
    }
    return cached.value;
  }
  if (!response.ok) throw new Error("Station request failed");
  const value = await response.json();
  if (generation !== stationResponseGeneration) return value;
  const tag = response.headers?.get("ETag");
  const size = Math.max(0, Number(response.headers?.get("Content-Length"))) || JSON.stringify(value).length;
  const previous = stationResponses.get(key);
  if (previous) { stationResponses.delete(key); stationResponseSize -= previous.size; }
  if (tag && size <= stationResponseBytes) {
    stationResponses.set(key, {tag, size, value});
    stationResponseSize += size;
    while (stationResponses.size > stationResponseLimit || stationResponseSize > stationResponseBytes) {
      const oldest = stationResponses.keys().next().value;
      stationResponseSize -= stationResponses.get(oldest).size;
      stationResponses.delete(oldest);
    }
  }
  return value;
}

function rememberSpecies(result) {
  for (const [latin, [name, guide]] of Object.entries(result.species)) {
    observations.species[latin] = {name, latin, guide, color: "#42816a"};
  }
}

function setStationRecording(row, featured) {
  const previous = selected;
  selected = row || null;
  $("detail").hidden = !selected;
  $("no-recording").hidden = !!selected;
  const saveClip = $("save-clip");
  if (saveClip) {
    saveClip.hidden = !selected?.[4];
    if (selected?.[4]) {
      saveClip.href = stationAudio(selected[3]) + "?download=1";
      saveClip.setAttribute("aria-label", "Save " + observations.species[selected[1]].name + " audio clip");
    } else saveClip.removeAttribute("href");
  }
  $("feature-label").textContent = featured ? "Latest detection" : "Selected";
  if (selected) $("record-rarity").textContent = [confidenceLabel(selected[5]), micDashboard?.recordingSource(selected[3])].filter(Boolean).join(" · ");
  if (selected && previous && row[3] === previous[3] && row[4] === previous[4] && row[5] === previous[5]) return;
  signature++;
  audio.pause();
  audio.removeAttribute("src");
  playbackLoads.delete(audio);
  delete audio.dataset.recordingId;
  clearStationSpectrum();
  $("audio-error").hidden = true;
  if (!selected) { audio.load(); return; }
  const [second, species, , id, recorded, score] = row;
  const bird = observations.species[species];
  const article = articlePath(species);
  $("record-name").textContent = bird.name;
  if (article) $("record-name").href = article;
  else $("record-name").removeAttribute("href");
  $("latin").textContent = species;
  $("record-time").textContent = "Detected " + timestamp(second) + " " + stations.station.short;
  $("photo").hidden = !bird.guide;
  if (bird.guide) {
    setBirdPortrait($("photo"), bird.guide, atlas);
    $("photo").alt = bird.name;
  } else $("photo").removeAttribute("src");
  document.querySelector(".sound-head h3").textContent = recorded ? "Station recording" : "No saved clip";
  document.querySelector(".player").hidden = !recorded;
  const credit = document.querySelector(".sound-body details");
  credit.hidden = !article;
  if (article) $("credits").replaceChildren(link("Photo and credits in the species guide", article));
  if (recorded) setRecordingAudio(audio, id);
  audio.load();
  syncPlayer();
}

async function loadStationCalls(code, panel) {
  panel.textContent = "Loading recordings…";
  try {
    const result = await stationQuery("calls", {...registerPeriod(), species: code});
    if (panel.hidden || !panel.isConnected) return;
    if (result.calls.length) callPanel(code, result.calls, panel);
    else panel.textContent = "No saved recordings for these sightings.";
  } catch {
    panel.textContent = "The station could not load these recordings.";
  }
}

async function refreshRegister(force = false) {
  if (!microphoneReady) {
    $("empty-register").textContent = "Loading microphone settings…";
    $("empty-register").hidden = false;
    return;
  }
  const request = ++registerRequest;
  const generation = stationGeneration;
  const period = registerPeriod();
  if (period.error || !registerOpen) return;
  const key = currentViewHash();
  if (force && previousRegister?.key !== key) {
    $("species-register").replaceChildren();
    $("register-count").textContent = "";
    $("page-title").textContent = "Sightings";
    $("date-label").textContent = period.label;
    $("empty-register").textContent = "Loading sightings…";
    $("empty-register").hidden = false;
  }
  try {
    const result = await stationQuery("register", period);
    if (generation !== stationGeneration || !registerOpen || request !== registerRequest || currentViewHash() !== key) return;
    const signature = JSON.stringify(result);
    if (!force && previousRegister?.key === key && previousRegister.signature === signature) return;

    previousRegister = {key, signature};
    rememberSpecies(result);
    drawRegister(result, !force);
    $("sample-label").textContent = result.state === "waiting" ? "Waiting for recorder" : "History";
  } catch {
    if (generation !== stationGeneration || !registerOpen || request !== registerRequest || currentViewHash() !== key) return;
    $("sample-label").textContent = "Station unavailable · retrying";
    if (!$("species-register").children.length) {
      $("empty-register").textContent = "The station could not load the sightings register.";
      $("empty-register").hidden = false;
    }
    previousRegister = null;
  }
}

function stepDay(offset) {
  const day = new Date(observations.date + "T12:00:00Z");
  day.setUTCDate(day.getUTCDate() + offset);
  const next = day.toISOString().slice(0, 10);
  const url = new URL(location.href);
  if (next >= stationToday) url.searchParams.delete("date");
  else url.searchParams.set("date", next);
  url.hash = "station/day";
  location.assign(url);
}

function requestStationRefresh() {
  if (fetchingDay) refreshAfterCurrent = true;
  else refreshStation();
}

async function refreshStation(refreshInputs = true) {
  if (fetchingDay || document.hidden || location.hash === "#booper") return;
  fetchingDay = true;
  const generation = stationGeneration;
  try {
    if (micDashboard && refreshInputs) {
      try {
        if (await micDashboard.refreshMicrophones()) invalidateMicrophoneView();
        microphoneReady = true;
      } catch {
        // Do not fetch the default microphone before the requested input is known.
        if (!microphoneReady) {
          $("sample-label").textContent = "Microphone list unavailable · retrying";
          return;
        }
        // Keep showing the last known input while retrying on the next poll.
      }
    }
    if (generation !== stationGeneration) return;
    if (registerOpen) { await refreshRegister(); return; }
    if (archivedDay) return;
    const result = await stationQuery("day", {date: requestedDay});
    if (generation !== stationGeneration || location.hash === "#booper" || registerOpen) return;
    stationToday = result.today || result.date;
    // Once the entire day is outside the audio window, its view needs no live polling.
    archivedDay = result.state === "ready" && Date.parse(stationToday) - Date.parse(result.date) > 3 * 86400000;
    $("day-previous").disabled = result.date <= "0001-01-01";
    $("day-next").disabled = result.date >= stationToday;
    dayState = result.state === "waiting" ? "Waiting for recorder" :
      result.date === stationToday ? "Live" : "History";
    const encoded = JSON.stringify(result);
    if (previousDay !== encoded) {
      previousDay = encoded;
      rememberSpecies(result);
      observations.date = result.date;
      observations.stations.station = result.rows;
      stations.station = {short: result.zone, zone: result.zone + " · station time"};
      render("station", hour, registerOpen, null, true);
    }
    $("sample-label").textContent = dayState;
    openLinkedRecording(result);
    await updateStationAlert(result);
  } catch {
    if (generation !== stationGeneration) return;
    dayState = previousDay ? "Last known activity · retrying" : "Station unavailable · retrying";
    $("sample-label").textContent = dayState;
    if (!previousDay && !registerOpen) {
      $("page-title").textContent = "Daily detections";
      if (!stationToday) $("date-label").textContent = "Station date unavailable";
    }
  } finally {
    fetchingDay = false;
    if (refreshAfterCurrent) {
      refreshAfterCurrent = false;
      refreshStation();
    }
  }
}

function invalidateMicrophoneView() {
  stationGeneration++;
  registerRequest++;
  if (fetchingDay) refreshAfterCurrent = true;
  forgetStationResponses();
  previousDay = null;
  previousRegister = null;
  archivedDay = false;
  alertFirsts = null;
  alertSnapshot = null;
  $("latest-alert").hidden = true;
}

async function startStationFeed() {
  window.addEventListener("bird-atlas-mode", () => {
    invalidateMicrophoneView();
    refreshStation();
  });
  requestedDay = new URL(location.href).searchParams.get("date");
  document.querySelector(".day-navigation").hidden = false;
  $("day-previous").onclick = () => stepDay(-1);
  $("day-next").onclick = () => stepDay(1);
  $("station").replaceChildren(new Option("This station", "station"));
  $("station").setAttribute("aria-label", "Recorder");
  $("station").disabled = true;
  $("station").nextElementSibling.hidden = true;
  $("sample-label").textContent = "Connecting to station";
  $("sample-label").setAttribute("role", "status");
  $("recording").setAttribute("aria-label", "Selected station detection");
  $("spectrum").hidden = true;
  document.querySelector(".sound-head span").hidden = true;
  document.querySelector(".sound-body summary").textContent = "Photo credit";
  document.querySelector("th.spectrum-column").textContent = "Confidence";
  $("empty-log").textContent = "No sightings in this period.";
  if (micDashboard) {
    try { await micDashboard.chooseMicrophone(); microphoneReady = true; }
    catch {
      dayState = "Microphone list unavailable · retrying";
      $("sample-label").textContent = dayState;
    }
    micDashboard.onSettingsChanged(async () => {
      try {
        const changed = await micDashboard.refreshMicrophones();
        microphoneReady = true;
        if (changed) invalidateMicrophoneView();
        refreshStation();
      } catch { /* Visibility and periodic refresh retry a temporarily unavailable input list. */ }
    });
  }
  readView();
  window.addEventListener("bird-atlas-game-closed", () => {
    // A cold game launch intentionally skips Activity fetching. Resume now,
    // rather than leaving its empty shell until the next 15-second poll.
    requestStationRefresh();
  });
  if (!registerOpen && microphoneReady) refreshStation(false);
  window.setInterval(refreshStation, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshStation(); });
}
