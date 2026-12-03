"use strict";

const homeMicrophones = document.body.hasAttribute("data-microphones");
let microphoneId = "primary";
const microphoneNames = new Map();
function stationAudio(id) {
  const [source, clip] = String(id).split("/");
  return clip ? "/api/microphones/" + source + "/recordings/" + clip : "/api/activity/recordings/" + id;
}
function recordingSource(id) {
  const source = String(id).includes("/") ? String(id).split("/")[0] : "primary";
  return microphoneId === "all" ? microphoneNames.get(source) : "";
}
async function chooseMicrophone() {
  const response = await fetch("/api/microphones/stations", {cache: "no-store"});
  if (!response.ok) throw Error("Cannot read microphones");
  const inputs = await response.json();
  for (const input of inputs) microphoneNames.set(input.id, input.name);
  const menu = $("station");
  const url = new URL(location.href);
  const requested = url.searchParams.get("mic");
  microphoneId = microphoneNames.has(requested) || requested === "all" ? requested :
    (inputs.find(item => item.enabled) || inputs[0]).id;
  menu.replaceChildren(...inputs.map(item => new Option(item.name, item.id)), new Option("All", "all"));
  menu.value = microphoneId;
  menu.disabled = false;
  menu.nextElementSibling.hidden = false;
  menu.setAttribute("aria-label", "Microphone statistics");
  menu.onchange = () => {
    url.href = location.href;
    url.searchParams.set("mic", menu.value);
    location.assign(url);
  };
}
let previousDay = null;
let dayState = "Connecting to station";
let previousRegister = null;
let registerRequest = 0;
let fetchingDay = false;

async function stationQuery(view, params = {}) {
  const base = microphoneId === "primary" ? "/api/activity/" : "/api/microphones/" + microphoneId + "/";
  const url = new URL(base + view, location.origin);
  if (params.from) url.searchParams.set("from", params.from);
  if (params.to) url.searchParams.set("to", params.to);
  if (params.species) url.searchParams.set("species", params.species);
  const response = await fetch(url, {cache: "no-cache", signal: AbortSignal.timeout(9000)});
  if (!response.ok) throw new Error("Station request failed");
  return response.json();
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
  $("feature-label").textContent = featured ? "Latest detection" : "Selected";
  if (selected && previous && row[3] === previous[3] && row[4] === previous[4] && row[5] === previous[5]) return;
  signature++;
  audio.pause();
  audio.removeAttribute("src");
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
  $("record-rarity").textContent = [confidenceLabel(score), recordingSource(id)].filter(Boolean).join(" · ");
  $("photo").hidden = !bird.guide;
  if (bird.guide) {
    $("photo").src = atlas + "species/images/" + encodeURIComponent(bird.guide) + ".jpg";
    $("photo").alt = bird.name;
  } else $("photo").removeAttribute("src");
  document.querySelector(".sound-head h3").textContent = recorded ? "Station recording" : "No saved clip";
  document.querySelector(".player").hidden = !recorded;
  const credit = document.querySelector(".sound-body details");
  credit.hidden = !article;
  if (article) $("credits").replaceChildren(link("Photo and credits in the species guide", article));
  if (recorded) audio.src = stationAudio(id);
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
  const request = ++registerRequest;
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
    if (!registerOpen || request !== registerRequest || currentViewHash() !== key) return;
    const signature = JSON.stringify(result);
    if (!force && previousRegister?.key === key && previousRegister.signature === signature) return;

    previousRegister = {key, signature};
    rememberSpecies(result);
    drawRegister(result, !force);
    $("sample-label").textContent = result.state === "waiting" ? "Waiting for recorder" : "Station history";
  } catch {
    if (!registerOpen || request !== registerRequest || currentViewHash() !== key) return;
    $("sample-label").textContent = "Station unavailable · retrying";
    if (!$("species-register").children.length) {
      $("empty-register").textContent = "The station could not load the sightings register.";
      $("empty-register").hidden = false;
    }
    previousRegister = null;
  }
}

async function refreshStation() {
  if (fetchingDay || document.hidden || location.hash === "#booper") return;
  fetchingDay = true;
  try {
    const result = await stationQuery("day");
    if (location.hash === "#booper") return;
    const encoded = JSON.stringify(result);
    if (previousDay !== encoded) {
      previousDay = encoded;
      rememberSpecies(result);
      observations.date = result.date;
      observations.stations.station = result.rows;
      stations.station = {short: result.zone, zone: result.zone + " · station time"};
      render("station", hour, registerOpen, null, true);
    }
    dayState = result.state === "waiting" ? "Waiting for recorder" : "Live station";
    if (!registerOpen) $("sample-label").textContent = dayState;
  } catch {
    dayState = previousDay ? "Last known activity · retrying" : "Station unavailable · retrying";
    $("sample-label").textContent = dayState;
    if (!previousDay && !registerOpen) $("page-title").textContent = "Daily detections";
  } finally {
    fetchingDay = false;
  }
  if (registerOpen) await refreshRegister();
}

async function startStationFeed() {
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
  if (homeMicrophones) {
    try { await chooseMicrophone(); }
    catch {
      $("sample-label").textContent = "Microphone list unavailable";
      return;
    }
  }
  readView();
  refreshStation();
  window.setInterval(refreshStation, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshStation(); });
}
