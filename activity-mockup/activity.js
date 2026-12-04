"use strict";

const $ = id => document.getElementById(id);
const atlas = document.body.dataset.atlas || "../field-guide/dist/";
const audio = $("audio");
const onPi = document.body.dataset.source === "station";
const observations = onPi ? {
  date: new Date().toISOString().slice(0, 10), species: Object.create(null), stations: {station: []}, register: {station: {}}
} : sample;
const stations = {
  station: {zone: "Station local time", short: ""},
  chicago: {zone: "Chicago local time", short: "CDT"},
  boston: {zone: "Boston local time", short: "EDT"}
};
const pageSize = 25;
const callDirectory = document.body.dataset.calls || "calls/";
let station;
let hour = null;
let logSpecies = null;
let registerOpen = false;
let registerPlayer = null;
let limit = pageSize;
let selected = null;
let day = [];
let buckets = [];
let signature = 0;
const playbackEnabled = onPi && document.body.hasAttribute("data-enhanced-playback");
const playbackKey = "bird-atlas-playback";
const playbackLoads = new WeakMap();
let stationEmbedded = window.birdAtlasMode?.read().embedded || false;
let booper = null;
let playbackMode = "original";
function preferredPlaybackMode() {
  if (!playbackEnabled || stationEmbedded) return "original";
  try { return localStorage.getItem(playbackKey) === "original" ? "original" : "enhanced"; }
  catch { return "enhanced"; }
}
playbackMode = preferredPlaybackMode();
function refreshPlaybackPreference() {
  const preferred = preferredPlaybackMode();
  if (preferred !== playbackMode) changePlaybackMode(preferred);
}
window.addEventListener("storage", event => {
  if (event.key === playbackKey || event.key === null) refreshPlaybackPreference();
});
window.addEventListener("focus", refreshPlaybackPreference);
document.addEventListener?.("visibilitychange", () => { if (!document.hidden) refreshPlaybackPreference(); });
function playbackNote(error = false) { if (error) showAudioError(); }

let spectrumImage = null;
let spectrumRequest = 0;
function clearStationSpectrum() {
  spectrumRequest++;
  if (spectrumImage) { spectrumImage.onload = spectrumImage.onerror = null; spectrumImage.src = ""; }
  spectrumImage = null;
  if ($("spectrum")) $("spectrum").hidden = true;
  $("spectrum-img")?.removeAttribute("src");
}
function updateStationSpectrum() {
  if (!onPi || !$("spectrum")) return;
  clearStationSpectrum();
  const id = audio.dataset.recordingId;
  if (stationEmbedded || !id) return;
  const request = spectrumRequest;
  const url = stationAudio(id) + "?spectrogram=1&playback=" + playbackMode;
  const image = spectrumImage = new Image();
  image.id = "spectrum-img";
  image.width = 320;
  image.height = 112;
  image.alt = "Recording spectrogram, time left to right and frequency from 0 to 8 kHz bottom to top";
  image.onload = () => {
    if (request !== spectrumRequest || stationEmbedded) return;
    $("spectrum-img").replaceWith(image);
    $("spectrum").hidden = false;
    $("spectrum").title = (playbackMode === "enhanced" ? "Enhanced" : "Original") + " recording · 0–8 kHz · full clip";
  };
  image.onerror = () => { if (request === spectrumRequest) $("spectrum").hidden = true; };
  image.src = url;
}

function setRecordingAudio(player, id) {
  playbackLoads.set(player, {});
  player.dataset.recordingId = String(id);
  const original = stationAudio(id);
  player.src = original + (playbackMode === "enhanced" ? "?playback=enhanced" : "");
  if (player === audio) updateStationSpectrum();
}
function changePlaybackMode(mode = preferredPlaybackMode()) {
  playbackMode = stationEmbedded || mode === "original" ? "original" : "enhanced";
  playbackNote();
  $("audio-error").hidden = true;
  for (const player of document.querySelectorAll("audio[data-recording-id]")) {
    const position = playbackLoads.get(player)?.position ?? player.currentTime;
    const playing = !player.paused && !player.ended;
    const id = player.dataset.recordingId;
    player.pause();
    setRecordingAudio(player, id);
    const request = playbackLoads.get(player);
    request.position = position;
    player.addEventListener("loadedmetadata", () => {
      if (playbackLoads.get(player) !== request) return;
      player.currentTime = Math.min(position, player.duration || position);
      delete request.position;
    }, {once: true});
    player.load();
    if (playing) player.play().catch(error => {
      if (playbackLoads.get(player) === request && error.name !== "AbortError") playbackNote(true);
    });
  }
}

function applyStationMode(mode) {
  stationEmbedded = mode.embedded;
  const previousPlayback = playbackMode;
  if (playbackEnabled) refreshPlaybackPreference();
  if (previousPlayback === playbackMode) updateStationSpectrum();
}
window.addEventListener("bird-atlas-mode", event => applyStationMode(event.detail));

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}
for (const id of ["chart-sort", "log-sort", "register-sort"]) {
  const menu = $(id), selected = menu.value;
  menu.replaceChildren($("bird-sort-options").content.cloneNode(true));
  menu.value = selected;
}
const starsKey = "bird-atlas-starred";
function readStars() {
  try {
    const saved = JSON.parse(localStorage.getItem(starsKey) || "[]");
    return new Set(Array.isArray(saved) ? saved.filter(value => typeof value === "string") : []);
  } catch { return new Set(); }
}
let starredBirds = readStars();
let lastRegisterResult;
function starIdentity(code) { return observations.species[code]?.latin || code; }
function isStarred(code) { return starredBirds.has(starIdentity(code)); }
function updateStarButton(button, code) {
  const starred = isStarred(code);
  const name = observations.species[code].name;
  if (!button.firstElementChild) button.replaceChildren(icon("star"));
  button.setAttribute("aria-pressed", String(starred));
  button.setAttribute("aria-label", (starred ? "Unstar " : "Star ") + name);
  button.title = (starred ? "Unstar " : "Star ") + name;
}
function starButton(code) {
  const button = node("button", undefined, "bird-star");
  button.type = "button";
  button.dataset.star = code;
  updateStarButton(button, code);
  button.onclick = async () => {
    const identity = starIdentity(code);
    const next = new Set(starredBirds);
    if (next.has(identity)) next.delete(identity);
    else next.add(identity);
    button.disabled = true;
    try {
      if (onPi && window.birdAtlasPush) await window.birdAtlasPush.saveStars([...next], {species:identity, starred:next.has(identity)});
      starredBirds = onPi && window.birdAtlasPush ? readStars() : next;
      try { localStorage.setItem(starsKey, JSON.stringify([...starredBirds])); } catch {}
      refreshStars();
    } catch (error) { window.birdAtlasPush?.showError(error); }
    finally { button.disabled = false; }
  };
  return button;
}
function refreshStars() {
  const focused = document.activeElement?.dataset.star;
  for (const button of document.querySelectorAll(".bird-star")) updateStarButton(button, button.dataset.star);
  if (station) {
    if (registerOpen) drawRegister(lastRegisterResult, true);
    else {
      const rows = hour === null ? day : buckets[hour];
      drawChart(rows, rank(rows));
      for (const bar of $("plots").querySelectorAll(".bar"))
        bar.setAttribute("aria-pressed", String(bar.dataset.species === logSpecies));
    }
  }
  if (onPi && typeof renderStationAlert === "function") renderStationAlert();
  if (focused) Array.from(document.querySelectorAll(".bird-star")).find(button => button.dataset.star === focused)?.focus({preventScroll:true});
}
window.addEventListener("storage", event => {
  if (event.key === starsKey || event.key === null) { starredBirds = readStars(); refreshStars(); }
});
window.addEventListener("bird-atlas-stars-changed", () => { starredBirds = readStars(); refreshStars(); });
function latestBirdAlert(rows, firsts) {
  let latest = null;
  const earliest = new Map();
  for (const row of rows) {
    const previous = earliest.get(row[1]);
    if (!previous || row[0] < previous[0]) earliest.set(row[1], row);
  }
  for (const row of rows) {
    const first = firsts?.get(row[1]);
    const firstDetection = first?.[0] === row[2] && earliest.get(row[1]) === row;
    if (!isStarred(row[1]) && !firstDetection) continue;
    if (!latest || row[0] > latest.row[0] || (row[0] === latest.row[0] && firstDetection && !latest.first))
      latest = {row, first: firstDetection};
  }
  return latest;
}
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class","icon");
  svg.setAttribute("aria-hidden","true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
function link(text, href, label) {
  const a = node(href ? "a" : "span", text);
  if (href) a.href = href;
  if (label) a.setAttribute("aria-label", label);
  return a;
}
function portrait(code) {
  if (onPi) code = observations.species[code].guide;
  if (!code) return icon("sound");
  const img = node("img");
  const base = atlas + "species/emoji/" + encodeURIComponent(code);
  img.src = base + "-32.png";
  img.srcset = base + "-32.png 32w, " + base + ".png 256w";
  img.sizes = "32px";
  img.width = img.height = 32;
  img.alt = "";
  return img;
}
function hourText(h) {
  return (h % 12 || 12) + (h % 24 < 12 ? " AM" : " PM");
}
function hourRange(h) {
  const next = (h + 1) % 24;
  const start = h % 12 === 11 ? hourText(h) : (h % 12 || 12);
  return start + "–" + hourText(next);
}
function timestamp(seconds) {
  const hh = Math.floor(seconds / 3600);
  const mm = Math.floor(seconds / 60) % 60;
  return (hh % 12 || 12) + ":" + String(mm).padStart(2, "0") + (hh < 12 ? " AM" : " PM");
}
function dateLabel(date, style = "long") {
  return new Intl.DateTimeFormat("en-US", {dateStyle: style, timeZone: "UTC"}).format(new Date(date + "T12:00:00Z"));
}
function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}
function media(code) {
  return atlas + "species/audio/" + code + ".mp3";
}
const periodFields = {all: [], day: ["day"], week: ["day"], month: ["month","year"],
                      year: ["year"], custom: ["from","to"]};
const registerDefaultSort = period => period === "all" ? "last" : "most";
function currentViewHash() {
  let view = viewHash(station, hour, registerOpen);
  if (registerOpen) {
    const params = new URLSearchParams();
    const period = $("register-period").value, order = $("register-sort").value;
    params.set("period", period);
    if (order !== registerDefaultSort(period)) params.set("sort", order);
    for (const field of periodFields[period]) params.set(field, $("register-" + field).value);
    if (params.toString()) view += "?" + params.toString();
  }
  return view;
}
function guidePath(path) {
  return atlas + path + (document.body.dataset.atlas ? "?activity=" + encodeURIComponent(currentViewHash().slice(1)) : "");
}
function guideIndex() {
  return guidePath(onPi ? "index.html" : "index-" + station + ".html");
}
function articlePath(code) {
  if (onPi) code = observations.species[code].guide;
  if (!code) return null;
  return guidePath("species/" + code + ".html");
}
function detections(count) {
  return count + (count === 1 ? " detection" : " detections");
}
function confidenceLabel(score) {
  return Number.isFinite(score) ? (100 * score).toFixed(1) + "% confidence" : "Confidence unavailable";
}
function speciesCounts(rows) {
  const counts = new Map();
  for (const [, code] of rows) counts.set(code, (counts.get(code) || 0) + 1);
  return counts;
}
function raritySeason(date = observations.date) {
  if (typeof birdAtlasRarity === "undefined") return null;
  // The home station uses the Chicago checklist; the standalone sample has two regions.
  const key = onPi ? (document.body.dataset.rarityRegion || "chicago") : station;
  const region = birdAtlasRarity.regions[key];
  if (!region) return null;
  const monthDay = date.slice(5);
  const starts = region.seasons.map((season, index) => ({...season, index})).sort((a, b) => a.start.localeCompare(b.start));
  const season = starts.filter(item => item.start <= monthDay).at(-1) || starts.at(-1);
  return {key, region, season};
}
function birdRarity(code, context = raritySeason()) {
  if (!context) return observations.rarity?.[station]?.ratings?.[code] || null;
  const guide = onPi ? observations.species[code]?.guide : code;
  const symbol = birdAtlasRarity.species[guide]?.[context.key]?.[context.season.index];
  const rating = context.region.levels[symbol];
  return rating && Number.isFinite(rating.rank) ? {...rating, season: context.season.label} : null;
}
function rarityDifference(a, b, context) {
  return (birdRarity(b, context)?.rank ?? -1) - (birdRarity(a, context)?.rank ?? -1);
}
function birdNameDifference(a, b) {
  return observations.species[a].name.localeCompare(observations.species[b].name, "en") || a.localeCompare(b, "en");
}
function starredDifference(a, b) {
  return Number(isStarred(b)) - Number(isStarred(a)) || (isStarred(a) ? birdNameDifference(a, b) : 0);
}
function rank(rows) {
  const order = $("chart-sort").value;
  const context = raritySeason();
  const summary = new Map();
  let position = 0, previous;
  for (const row of rows) {
    // Feed order also distinguishes the repeated hour when daylight saving ends.
    // Adjacent detections at the same time share a position so names break ties.
    if (previous && (row[0] !== previous[0] || row[2] !== previous[2])) position++;
    const code = row[1], bird = summary.get(code) || {count:0, first:position, last:position, confidence:-1};
    bird.count++;
    bird.first = position;
    if (Number.isFinite(row[5])) bird.confidence = Math.max(bird.confidence, row[5]);
    summary.set(code, bird);
    previous = row;
  }
  return [...summary].sort(([a, x], [b, y]) => {
    if (order === "rarity") {
      const rarity = rarityDifference(a, b, context);
      if (rarity) return rarity;
    }
    if (order === "starred") {
      const first = starredDifference(a, b);
      if (first) return first;
    }
    let diff = 0;
    if (order === "most" || order === "rarity" || order === "starred") diff = y.count - x.count;
    if (order === "least") diff = x.count - y.count;
    if (order === "first") diff = y.first - x.first;
    if (order === "last") diff = x.last - y.last;
    if (order === "confidence") diff = y.confidence - x.confidence;
    return diff || birdNameDifference(a, b);
  }).map(([code, bird]) => [code, bird.count]);
}

function buildTimeline() {
  const maximum = Math.max(1, ...buckets.map(rows => rows.length));
  const wholeDay = node("button");
  wholeDay.append(icon("bars"));
  wholeDay.title = "Full day";
  wholeDay.setAttribute("aria-label", "Show full day");
  wholeDay.onclick = () => setTime(null);
  const buttons = buckets.map((rows, h) => {
    const button = node("button");
    const label = hourRange(h) + ", " + detections(rows.length);
    button.title = label;
    button.setAttribute("aria-label", label);
    button.style.setProperty("--height", 100 * rows.length / maximum + "%");
    button.append(node("span"));
    button.onclick = () => setTime(h);
    return button;
  });
  $("day-bars").replaceChildren(wholeDay, ...buttons);
}
function updateTimeline(count) {
  const value = hour ?? -1;
  const label = (hour === null ? "Full day" : hourRange(hour)) + " · " + detections(count);
  $("time-slider").value = value;
  $("time-slider").setAttribute("aria-valuetext", label);
  $("time-readout").value = label;
  Array.from($("day-bars").children).forEach((button, index) => {
    button.setAttribute("aria-pressed", String(index === value + 1));
  });
}
function speciesPlot(entries, step, ticks) {
  const plot = node("div", undefined, "plot");
  plot.classList.add("species-list");
  const grid = node("div", undefined, "grid");
  grid.setAttribute("aria-hidden", "true");
  for (let i = 0; i <= ticks; i++) {
    const line = node("div");
    line.style.bottom = 100 * i / ticks + "%";
    line.append(node("span", i * step));
    grid.append(line);
  }
  const bars = node("div", undefined, "bars");
  plot.style.setProperty("--columns", entries.length);
  for (const [code, count] of entries) {
    const bird = observations.species[code];
    const button = node("button", undefined, "bar");
    button.type = "button";
    button.dataset.species = code;
    button.setAttribute("aria-label", "Show " + detections(count) + " of " + bird.name);
    button.setAttribute("aria-controls", "recording log");
    button.onclick = () => filterLog(code);
    const pillar = node("span", undefined, "pillar");
    button.style.setProperty("--height", (100 * count / (ticks * step)) + "%");
    pillar.style.setProperty("--bird", bird.color);
    const label = node("span", undefined, "bar-name");
    label.append(portrait(code), node("span", bird.name));
    if ($("chart-sort").value === "rarity") {
      const rating = birdRarity(code);
      button.title = bird.name + " · " + (rating?.label || "Rarity unavailable");
    }
    button.append(pillar, label, node("span", count, "count"));
    const row = node("div", undefined, "bar-row");
    row.append(starButton(code), button);
    bars.append(row);
  }
  plot.append(grid, bars);
  return plot;
}
function drawChart(rows, ranked) {
  const daily = hour === null;
  $("chart-title").textContent = daily ? "Detected birds" : hourRange(hour) + " detections";
  const context = raritySeason();
  const rarityNote = $("chart-sort").value === "rarity" && context ? context.season.label + " rarity · " + context.region.label + ". " : "";
  $("chart-note").textContent = ranked.length ? rarityNote + "Select a bird to hear its call and filter the log." : "";
  const plots = $("plots");
  plots.replaceChildren();
  if (ranked.length) {
    const maximum = Math.max(...ranked.map(([, count]) => count));
    const target = maximum / 4;
    const unit = 10 ** Math.floor(Math.log10(target));
    const interval = [1, 2, 2.5, 4, 5, 10].find(n => n * unit >= target);
    const step = Math.max(1, Math.ceil(interval * unit));
    const ticks = Math.ceil(maximum / step);
    plots.append(speciesPlot(ranked, step, ticks));
  } else {
    const message = onPi && !stationToday ? "Loading detections…" : "No birds detected " + (daily ? "on this day." : "this hour.");
    plots.append(node("p", message, "quiet"));
  }
}
function syncPlayer() {
  const playing = selected && !audio.paused && !audio.ended;
  $("play-icon").setAttribute("href", playing ? "#i-pause" : "#i-play");
  $("play").setAttribute("aria-label", (playing ? "Pause " : "Play ") + (onPi ? "station recording" : "reference recording"));
  if (selected) {
    const total = Number.isFinite(audio.duration) && audio.duration > 0 ?
      audio.duration : (observations.species[selected[1]].audio?.durationSeconds || 0);
    const t = audio.currentTime || 0;
    $("seek").max = total;
    $("seek").value = t;
    $("seek").setAttribute("aria-valuetext", clock(t) + " of " + clock(total));
    $("playhead").style.left = Math.min(99.7, 100 * t / (total || 1)) + "%";
    $("duration").textContent = clock(t) + " / " + clock(total);
  }
  const active = selected && $("log-body").querySelector('[data-record="' + recordKey(selected) + '"] .listen');
  if (active) updateListenButton(active, selected, playing);
}
function updateListenButton(button, row, playing) {
  button.querySelector("use").setAttribute("href", playing ? "#i-pause" : "#i-play");
  button.setAttribute("aria-label", (playing ? "Pause " : "Play ") + observations.species[row[1]].name + " at " + timestamp(row[0]));
}
async function togglePlayback() {
  if (!selected) return;
  if (!audio.paused && !audio.ended) {
    audio.pause();
    return;
  }
  const request = signature;
  try {
    if (audio.ended) audio.currentTime = 0;
    await audio.play();
  } catch (err) {
    if (request === signature && err.name !== "AbortError") showAudioError();
  }
}
function showAudioError() {
  const notice = $("audio-error");
  notice.textContent = playbackMode === "enhanced" ? "Enhanced playback is unavailable. Choose Original in Settings and try again." :
    onPi ? "This station recording is unavailable." : "Playback unavailable. Open the MP3 beside the sighting.";
  notice.hidden = false;
}
function rarestDetection(rows, ratings) {
  let best = null, bestRank = -1;
  for (const row of rows) {
    const rank = ratings[row[1]]?.rank ?? -1;
    if (!best || rank > bestRank || (rank === bestRank && (row[0] > best[0] ||
        (row[0] === best[0] && row[1] < best[1])))) {
      best = row;
      bestRank = rank;
    }
  }
  return best;
}
function featuredRecording(rows) {
  return onPi ? rows[0] : rarestDetection(rows, observations.rarity[station].ratings);
}
function setRecording(row, featured = false) {
  if (onPi) {
    const share = $("share-clip");
    if (share) {
      share.hidden = !row?.[4];
      if (row?.[4]) {
        let url = new URL("clip.html", location.href);
        try {
          const origin = new URL(document.body.dataset.publicOrigin);
          if (origin.protocol === "https:" && !origin.username && !origin.password &&
              origin.pathname === "/" && !origin.search && !origin.hash && origin.hostname !== "example.invalid")
            url = new URL("/clip.html", origin);
        } catch {}
        const key = String(row[3]);
        url.searchParams.set("clip", window.birdAtlasMicrophones && !key.includes("/") ? "primary/" + key : key);
        share.href = url;
        share.setAttribute("aria-label", "Share " + observations.species[row[1]].name + " audio clip");
      } else share.removeAttribute("href");
    }
    return setStationRecording(row, featured);
  }
  const previous = selected;
  selected = row || null;
  if (selected) {
    $("record-name").href = articlePath(selected[1]);
    $("record-time").textContent = "Detected " + timestamp(selected[0]) + " " + stations[station].short;
    $("feature-label").textContent = featured ? "Spotted!" : "Selected";
    const {region, ratings} = observations.rarity[station];
    const rating = ratings[selected[1]];
    const label = rating ? rating.label + " · " + region +
      (rating.basis === "seasonal" ? " · " + rating.season : "") : "Rarity unrated · " + region;
    $("record-rarity").replaceChildren(link(label, articlePath(selected[1]) + "#local-rarity"));
  }
  if (selected === previous && selected) return;
  signature++;
  audio.pause();
  audio.removeAttribute("src");
  $("detail").hidden = !selected;
  $("no-recording").hidden = !!selected;
  $("audio-error").hidden = true;
  if (!selected) { audio.load(); return; }
  const code = selected[1], bird = observations.species[code];
  const {audio: credit} = bird;
  $("record-name").textContent = bird.name;
  $("latin").textContent = bird.latin;
  setBirdPortrait($("photo"), code, atlas);
  $("photo").alt = bird.name;
  $("spectrum-img").src = "assets/" + code + "-sound.png";
  $("spectrum-img").alt = "Spectrogram of this " + bird.name + " recording. Time increases to the right and frequency increases upwards.";
  const audioCredit = node("p"), photoCredit = node("p");
  audioCredit.append("Audio · ", link(credit.recorder, credit.sourceURL), " · ", link(credit.license, credit.licenseURL), ". Spectrogram derived from this recording.");
  photoCredit.append(link("Photo and credits in the species guide", articlePath(code)));
  $("credits").replaceChildren(audioCredit, photoCredit);
  audio.preload = "none";
  audio.src = media(code);
  audio.load();
  syncPlayer();
}
function selectRecording(row, play = false) {
  const previous = $("log-body").querySelector("tr.selected");
  if (previous && selected !== row) {
    previous.classList.remove("selected");
    const listen = previous.querySelector(".listen");
    if (listen && selected) updateListenButton(listen, selected, false);
  }
  setRecording(row);
  $("log-body").querySelector('[data-record="' + recordKey(row) + '"]')?.classList.add("selected");
  if (play) togglePlayback();
  revealRecording();
}
function revealRecording() {
  const recording = $("recording");
  recording.scrollIntoView({block: "start", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
  recording.focus({preventScroll: true});
}
function recordKey(row) {
  return onPi ? String(row[3]) : row[2] + "-" + row[0];
}
function detectionRow(row) {
  const [second, code, date] = row, bird = observations.species[code];
  const tr = node("tr");
  tr.dataset.record = recordKey(row);
  if (row === selected) tr.className = "selected";

  const timeCell = node("td", undefined, "time");
  const button = node("button", timestamp(second), "time-link");
  button.setAttribute("aria-label", "Inspect " + bird.name + " detection at " + timestamp(second));
  button.onclick = () => selectRecording(row);
  timeCell.append(button);

  const speciesCell = node("td");
  const article = node("button", undefined, "bird-cell bird-selection");
  article.type = "button";
  article.setAttribute("aria-label", "Show " + bird.name + " photo and recording");
  article.onclick = () => selectRecording(row);
  article.append(portrait(code), node("strong", bird.name));
  speciesCell.append(article);
  const sourceName = onPi && micDashboard?.recordingSource(row[3]);
  if (sourceName) speciesCell.append(node("small", sourceName));

  const recordingCell = node("td"), group = node("div", undefined, "row-audio");
  const listen = node("button", undefined, "listen");
  listen.setAttribute("aria-label", "Play " + bird.name + " at " + timestamp(second));
  listen.append(icon("play"));
  listen.onclick = () => selectRecording(row, true);
  if (onPi) {
    if (row[4]) {
      const clip = link("Clip", stationAudio(row[3]), "Play " + bird.name + " recording in place");
      clip.onclick = event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        selectRecording(row, true);
      };
      group.append(listen, clip);
    }
    else group.textContent = "No saved clip";
    recordingCell.append(group);
    tr.append(timeCell, speciesCell, recordingCell, node("td", confidenceLabel(row[5]), "spectrum-column"));
    return tr;
  }
  group.append(listen, link("MP3", media(code), "Open " + bird.name + " reference MP3"));
  recordingCell.append(group);

  const spectrumCell = node("td", undefined, "spectrum-column");
  const thumb = node("img", undefined, "mini-spectrum");
  thumb.width = 120;
  thumb.height = 30;
  thumb.loading = "lazy";
  thumb.src = "assets/" + code + "-sound-small.png";
  thumb.alt = "Spectrogram of the " + bird.name + " reference recording";
  spectrumCell.append(thumb, node("div", confidenceLabel(row[5]) + " (sample)"));
  tr.append(timeCell, speciesCell, recordingCell, spectrumCell);
  return tr;
}

function logRows() {
  const period = hour === null ? day : buckets[hour];
  // The feed supplies newest first, including the repeated hour when daylight saving ends.
  const rows = logSpecies === null ? period.slice() : period.filter(row => row[1] === logSpecies);
  const order = $("log-sort").value;
  if (order === "last") return rows;
  if (order === "first") return rows.reverse();
  if (order === "confidence") return rows.sort((a, b) =>
    (Number.isFinite(b[5]) ? b[5] : -1) - (Number.isFinite(a[5]) ? a[5] : -1));
  const counts = speciesCounts(rows);
  const context = raritySeason();
  return rows.sort(([, a], [, b]) => {
    if (order === "rarity") {
      const rarity = rarityDifference(a, b, context);
      if (rarity) return rarity;
    }
    if (order === "starred") {
      const first = starredDifference(a, b);
      if (first) return first;
    }
    const diff = counts.get(b) - counts.get(a);
    if ((order === "most" || order === "rarity" || order === "starred") && diff) return diff;
    if (order === "least" && diff) return -diff;
    return birdNameDifference(a, b);
  });
}
function filterLog(code, focus = true) {
  logSpecies = code;
  if (code !== null) $("log-sort").value = "confidence";
  const rows = logRows();
  const period = hour === null ? day : buckets[hour];
  setRecording(code === null ? featuredRecording(period) : rows[0], code === null);
  limit = pageSize;
  drawLog(rows);
  if (focus) {
    if (code === null) $("log-title").focus({preventScroll:true});
    else if (selected) revealRecording();
  }
}
function drawLog(rows = logRows()) {
  const daily = hour === null;
  const loading = onPi && !stationToday;
  const visible = rows.slice(0, limit);
  for (const bar of $("plots").querySelectorAll(".bar")) {
    bar.setAttribute("aria-pressed", String(bar.dataset.species === logSpecies));
  }
  $("log-clear").hidden = logSpecies === null;
  $("log-back").hidden = daily;
  $("log-count").textContent = loading ? "" : rows.length;
  const species = logSpecies === null ? "All birds" : observations.species[logSpecies].name;
  $("log-status").textContent = loading ? "Loading detections…" : species + " · " + (daily ? "All day" : hourRange(hour));
  $("log-count").setAttribute("aria-label", detections(rows.length));
  $("log-body").replaceChildren(...visible.map(detectionRow));
  $("empty-log").hidden = !!rows.length;
  if (onPi) $("empty-log").textContent = loading ? "Loading detections…" : "No sightings in this period.";
  $("more").hidden = rows.length <= limit;
  $("range").textContent = loading ? "" : rows.length ? "Showing " + visible.length + " of " + rows.length : "0 detections";
  syncPlayer();
}
function stopRegisterAudio() {
  if (registerPlayer) registerPlayer.pause();
  registerPlayer = null;
}
function compareTime([dateA, timeA], [dateB, timeB]) {
  return dateA.localeCompare(dateB) || timeA - timeB;
}
function spottedTime(label, [date, second]) {
  const field = node("div", undefined, "spotted-time");
  field.append(node("small", label), node("span", dateLabel(date, "medium")), node("span", timestamp(second)));
  return field;
}
function callPanel(code, calls, panel) {
  const note = node("p", "Highest-confidence saved calls in this date range (up to five).");
  if (!onPi) {
    const credit = observations.species[code].audio;
    note.replaceChildren("Sample confidence scores. Audio excerpts by ", link(credit.recorder, credit.sourceURL), " · ", link(credit.license, credit.licenseURL));
  }
  const list = node("ol", undefined, "saved-calls");
  for (const call of calls) {
    const item = node("li"), player = node("audio");
    const [date, second] = call.at;
    const when = dateLabel(date, "medium") + " · " + timestamp(second);
    player.controls = true;
    player.preload = "none";
    if (onPi) {
      setRecordingAudio(player, call.id);
      player.addEventListener("error", () => {
        const error = node("p", playbackMode === "enhanced" ?
          "Enhanced playback is unavailable. Choose Original in Settings and try again." : "This recording is unavailable.");
        error.setAttribute("role", "status");
        item.append(error);
      }, {once:true});
    } else player.src = callDirectory + call.clip;
    player.setAttribute("aria-label", observations.species[code].name + " call, " + when);
    player.onplay = () => {
      if (registerPlayer !== player) stopRegisterAudio();
      registerPlayer = player;
    };
    const info = node("div");
    const sourceName = onPi && micDashboard?.recordingSource(call.id);
    info.append(node("strong", (100 * call.confidence).toFixed(2) + "% confidence"), node("span", sourceName ? when + " · " + sourceName : when));
    item.append(info, player);
    list.append(item);
  }
  panel.replaceChildren(list, note);
}
function registerEntry([code, bird]) {
  const entry = node("li", undefined, "species-entry");
  entry.dataset.species = code;
  const art = link("", articlePath(code));
  art.className = "bird-cell";
  art.append(portrait(code), node("strong", observations.species[code].name));
  const identity = node("div", undefined, "bird-identity");
  identity.append(starButton(code), art);
  const count = node("div", undefined, "sighting-count");
  count.append(node("small", "Sightings"), node("strong", bird.count.toLocaleString("en-US")),
               node("small", peakConfidenceLabel(bird), "peak-confidence"));
  const panel = node("div", undefined, "call-panel");
  panel.id = "calls-" + encodeURIComponent(code);
  panel.hidden = true;
  const toggle = node("button", onPi ? "Saved calls" : bird.calls.length + (bird.calls.length === 1 ? " saved call" : " saved calls"), "calls-toggle");
  toggle.append(icon("down"));
  toggle.disabled = !(onPi ? bird.recorded : bird.calls.length);
  toggle.setAttribute("aria-controls", panel.id);
  toggle.setAttribute("aria-expanded", "false");
  toggle.onclick = () => {
    const opening = panel.hidden;
    if (opening && onPi) loadStationCalls(code, panel);
    else if (opening) callPanel(code, bird.calls, panel);
    else {
      if (registerPlayer && panel.contains(registerPlayer)) stopRegisterAudio();
      panel.replaceChildren();
    }
    panel.hidden = !opening;
    toggle.setAttribute("aria-expanded", String(opening));
  };
  entry.append(identity, count, spottedTime("First spotted", bird.first), spottedTime("Last spotted", bird.last), toggle, panel);
  return entry;
}
function updateDateControls() {
  const period = $("register-period").value;
  $("register-dates").hidden = period === "all";
  $("register-day").parentElement.hidden = period !== "day" && period !== "week";
  $("register-day-label").textContent = period === "week" ? "Week containing" : "Date";
  $("register-month").parentElement.hidden = period !== "month";
  $("register-year").parentElement.hidden = period !== "month" && period !== "year";
  $("register-from").parentElement.hidden = period !== "custom";
  $("register-to").parentElement.hidden = period !== "custom";
}

function registerPeriod() {
  const period = $("register-period").value;
  if (period === "all") return {label: "All dates"};
  if (period === "month" || period === "year") {
    const year = $("register-year").value;
    if (!/^\d{4}$/.test(year) || !$("register-year").validity.valid)
      return {error: "Enter a four-digit year."};
    const prefix = period === "year" ? year : year + "-" + $("register-month").value;
    const label = period === "year" ? year : $("register-month").selectedOptions[0].text + " " + year;
    const from = period === "year" ? year + "-01-01" : prefix + "-01";
    const last = new Date(from + "T12:00:00Z");
    last.setUTCMonth(last.getUTCMonth() + (period === "year" ? 12 : 1), 0);
    return {label, from, to: last.toISOString().slice(0, 10), includes: date => date.startsWith(prefix)};
  }
  let first = $("register-from").value, last = $("register-to").value;
  if (period === "day" || period === "week") {
    first = last = $("register-day").value;
    if (!first) return {error: "Choose a date."};
    if (period === "week") {
      const monday = new Date(first + "T12:00:00Z");
      monday.setUTCDate(monday.getUTCDate() - (monday.getUTCDay() + 6) % 7);
      first = monday.toISOString().slice(0, 10);
      const sunday = new Date(monday);
      sunday.setUTCDate(sunday.getUTCDate() + 6);
      last = sunday.toISOString().slice(0, 10);
    }
  }
  if (!first || !last) return {error: "Choose a start date and an end date."};
  if (first > last) return {error: "Choose an end date on or after the start date."};
  const label = first === last ? dateLabel(first, "medium") : dateLabel(first, "medium") + " – " + dateLabel(last, "medium");
  return {label, from: first, to: last, includes: date => date >= first && date <= last};
}

function filteredRegister(birds, includes) {
  const entries = [];
  for (const [code, bird] of birds) {
    const days = Object.keys(bird.days).filter(includes).sort();
    if (!days.length) continue;
    const first = days[0], last = days[days.length - 1];
    entries.push([code, {
      count: days.reduce((sum, date) => sum + bird.days[date].count, 0),
      maxConfidence: Math.max(...days.map(date => bird.days[date].maxConfidence)),
      first: [first, bird.days[first].first], last: [last, bird.days[last].last],
      calls: bird.calls.filter(call => includes(call.at[0]))
    }]);
  }
  return entries;
}

function peakConfidenceLabel(bird) {
  return Number.isFinite(bird.maxConfidence) ? "Best " + confidenceLabel(bird.maxConfidence) : "Confidence unavailable";
}

function applyRegisterSearch() {
  const list = $("species-register"), empty = $("empty-register");
  if (!list.children.length && !$("register-count").textContent) return;
  const normalize = value => value.toLowerCase().normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "").replace(/[’']/g, "").replace(/[-–]/g, " ").trim();
  const query = $("register-search").value.trim();
  const terms = normalize(query).split(/\s+/).filter(Boolean);
  let visible = 0;
  for (const item of list.children) {
    const bird = observations.species[item.dataset.species];
    const name = normalize(bird.name + " " + (bird.latin || item.dataset.species));
    item.hidden = !terms.every(term => name.includes(term));
    if (!item.hidden) visible++;
    else if (registerPlayer && item.contains(registerPlayer)) stopRegisterAudio();
  }
  $("register-count").textContent = visible + " species";
  if (list.children.length) {
    empty.hidden = visible > 0;
    if (!visible) empty.textContent = "No " + ($("register-sort").value === "starred" ? "starred" : "recorded") +
      " birds match “" + query + "” in this date range.";
  }
}

function drawRegister(result, preservePanels = false) {
  if (result) lastRegisterResult = result;
  if (!preservePanels) stopRegisterAudio();
  $("atlas-nav").href = guideIndex();
  const allBirds = Object.entries(observations.register[station]);
  const period = registerPeriod();
  const empty = $("empty-register");
  if (period.error) {
    $("page-title").textContent = "Sightings";
    $("date-label").textContent = "Date range incomplete";
    $("register-count").textContent = "";
    $("species-register").replaceChildren();
    empty.textContent = period.error;
    empty.hidden = false;
    return;
  }
  if (onPi && !result) { refreshRegister(true); return; }
  const order = $("register-sort").value;
  const entries = (onPi ? result.entries : (period.includes ? filteredRegister(allBirds, period.includes) : allBirds))
    .filter(([code]) => order !== "starred" || isStarred(code));
  const count = entries.reduce((sum, [, bird]) => sum + bird.count, 0);
  const lifetime = onPi ? result.total : allBirds.reduce((sum, [, bird]) => sum + bird.count, 0);
  const rarityDate = period.to || entries.reduce((latest, [, bird]) => bird.last[0] > latest ? bird.last[0] : latest, "") || observations.date;
  const rarityContext = raritySeason(rarityDate);
  $("page-title").textContent = count.toLocaleString("en-US") + (period.includes ? " " : " total ") + (count === 1 ? "sighting" : "sightings");
  $("date-label").textContent = period.label + (period.includes ? " · " + lifetime.toLocaleString("en-US") + " all-time sightings" : "");
  entries.sort(([a, x], [b, y]) => {
    let diff = 0;
    if (order === "rarity") diff = rarityDifference(a, b, rarityContext) || y.count - x.count;
    if (order === "most") diff = y.count - x.count;
    if (order === "least") diff = x.count - y.count;
    if (order === "first") diff = compareTime(x.first, y.first);
    if (order === "last") diff = compareTime(y.last, x.last);
    if (order === "confidence") diff = (Number.isFinite(y.maxConfidence) ? y.maxConfidence : -1) - (Number.isFinite(x.maxConfidence) ? x.maxConfidence : -1);
    return diff || birdNameDifference(a, b);
  });
  $("register-count").textContent = entries.length + " species";
  empty.textContent = order === "starred" ? (starredBirds.size ? "No starred birds spotted in this date range." :
    "No starred birds yet. Choose another sort option to star a bird.") :
    period.includes ? "No birds spotted in this date range." : "No birds spotted yet.";
  empty.hidden = entries.length > 0;
  const list = $("species-register");
  if (!preservePanels) {
    list.replaceChildren(...entries.map(registerEntry));
    applyRegisterSearch();
    return;
  }
  // Preserve expanded recordings during a poll and update their sighting counts in place.
  const existing = new Map(Array.from(list.children, item => [item.dataset.species, item]));
  for (const [index, [code, bird]] of entries.entries()) {
    const old = existing.get(code);
    let item;
    if (old?.querySelector('[aria-expanded="true"]')) {
      old.querySelector(".sighting-count strong").textContent = bird.count.toLocaleString("en-US");
      old.querySelector(".peak-confidence").textContent = peakConfidenceLabel(bird);
      const times = old.querySelectorAll(".spotted-time");
      times[0].replaceWith(spottedTime("First spotted", bird.first));
      times[1].replaceWith(spottedTime("Last spotted", bird.last));
      item = old;
    } else {
      item = registerEntry([code, bird]);
      if (old) old.replaceWith(item);
    }
    if (list.children[index] !== item) list.insertBefore(item, list.children[index] || null);
    existing.delete(code);
  }
  for (const obsolete of existing.values()) obsolete.remove();
  applyRegisterSearch();
}
function viewHash(region, h, register = false) {
  return "#" + region + "/" + (register ? "register" : h === null ? "day" : "hour-" + String(h).padStart(2, "0"));
}
function render(region, h, register = false, registerParams = null, refresh = false) {
  const stationChanged = region !== station;
  if (stationChanged || refresh) {
    station = region;
    if (!onPi) $("station").value = region;
    day = onPi ? observations.stations.station : observations.stations[region].map(
      ([second, code, score]) => [second, code, observations.date, null, true, score]);
    buckets = Array.from({length: 24}, () => []);
    day.forEach(row => buckets[Math.floor(row[0] / 3600)].push(row));
    $("zone").textContent = stations[region].zone;
    $("tz-short").textContent = stations[region].short;
    for (const id of ["brand", "activity-nav", "log-back"])
      $(id).href = viewHash(region, null);
    buildTimeline();
  }
  const modeChanged = registerOpen !== register;
  if (stationChanged || modeChanged || h !== hour) logSpecies = null;
  registerOpen = register;
  if (register) $("latest-alert").hidden = true;
  hour = h;
  if (!register) $("atlas-nav").href = guideIndex();
  if (!refresh) limit = pageSize;
  if (stationChanged || modeChanged) {
    document.body.classList.toggle("register-view", register);
    $("register-nav").href = viewHash(region, null, true);
    for (const [tab, active] of [[$("activity-nav"), !register], [$("register-nav"), register]]) {
      tab.classList.toggle("current", active);
      if (active) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    }
    document.title = (register ? "Register" : "Activity") + " · Bird Atlas";
    if (!onPi) $("sample-label").textContent = register ? "Sample history" : "Sample day";
    stopRegisterAudio();
    $("register").hidden = !register;
    $("register-search-form").hidden = !register;
    $("log").hidden = register;
    $("register-sort").value = registerDefaultSort("all");
    if (!register) {
      $("page-title").textContent = day.length + " daily detections";
      $("date-label").textContent = dateLabel(observations.date, "full");
    }
  }
  if (onPi && !register) {
    $("sample-label").textContent = dayState;
    $("page-title").textContent = stationToday ? detections(day.length) + (requestedDay && observations.date !== stationToday ? "" : " today") : "Daily detections";
    $("date-label").textContent = stationToday ? dateLabel(observations.date, "full") : "Loading station date…";
  }
  if (registerOpen) {
    if (refresh) return;
    const history = Object.values(observations.register[station]);
    const latest = history.map(bird => bird.last[0]).sort().pop() || observations.date;
    $("register-day").value = $("register-to").value = latest;
    $("register-month").value = latest.slice(5, 7);
    $("register-year").value = latest.slice(0, 4);
    $("register-from").value = history.map(bird => bird.first[0]).sort()[0] || latest;
    const requested = registerParams?.get("period");
    const period = Object.hasOwn(periodFields, requested) ? requested : "all";
    $("register-period").value = period;
    $("register-sort").value = registerParams?.get("sort") || registerDefaultSort(period);
    if (!$("register-sort").value) $("register-sort").value = registerDefaultSort(period);
    for (const field of periodFields[period]) {
      const control = $("register-" + field);
      const value = registerParams?.get(field);
      if (value != null && (!control.options || Array.from(control.options).some(option => option.value === value)))
        control.value = value;
    }
    updateDateControls();
    setRecording(null);
    drawRegister();
    return;
  }
  const rows = h === null ? day : buckets[h];
  const ranked = rank(rows);
  updateTimeline(rows.length);
  const loading = onPi && !stationToday;
  $("time-slider").disabled = loading;
  for (const button of $("day-bars").children) button.disabled = loading;
  if (loading) $("time-readout").value = "Loading detections…";
  drawChart(rows, ranked);
  if (logSpecies !== null && !ranked.some(([code]) => code === logSpecies)) logSpecies = null;
  const pinned = onPi && refresh && selected && (!audio.paused || $("feature-label").textContent === "Selected")
    && rows.find(row => row[3] === selected[3]);
  const chosen = pinned || (logSpecies !== null && logRows()[0]);
  setRecording(chosen || featuredRecording(rows), !chosen);
  drawLog();
  if (onPi && modeChanged && !refresh) requestStationRefresh();
}
function setView(region, h, register = false) {
  region = region || (onPi ? "station" : "chicago");
  const hash = viewHash(region, h, register);
  const changed = location.hash !== hash;
  if (changed) {
    try { history.pushState(null, "", hash); }
    catch { location.hash = hash; }
  }
  // pushState does not fire hashchange, including when the underlying day is unchanged.
  booper?.close();
  if (station !== region || hour !== h || registerOpen !== register || (register && changed))
    render(region, h, register);
}
function setTime(h) { setView(station, h); }
function callingGame() {
  // The game uses bundled media in the browser, including in the light station mode.
  // Build-time stripped editions have neither this factory nor the game scene.
  if (!booper && typeof createBooper === "function" && $("booper")) booper = createBooper(atlas);
  return booper;
}
function readView() {
  const game = location.hash === "#booper" ? callingGame() : null;
  if (game) {
    audio.pause();
    stopRegisterAudio();
    game.open();
    return;
  }
  booper?.close();
  if (location.hash === "#detector-settings") {
    location.replace(document.querySelector(".settings-nav").href);
    return;
  }
  if (location.hash === "#main" && station) return;
  const [route, query] = location.hash.split("?");
  const match = /^#(chicago|boston|station)\/(day|register|hour-([01][0-9]|2[0-3]))$/.exec(route);
  const region = onPi ? "station" : match && match[1] !== "station" ? match[1] : "chicago";
  const h = match && match[3] !== undefined ? Number(match[3]) : null;
  const register = match?.[2] === "register";
  if (station !== region || hour !== h || registerOpen !== register || register)
    render(region, h, register, register && query ? new URLSearchParams(query) : null);
}
$("booper-nav")?.addEventListener("click", event => {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const game = callingGame();
  if (!game) return;
  event.preventDefault();
  if (location.hash !== "#booper") history.pushState(null, "", "#booper");
  // Start audio during this click; waiting for hashchange loses Safari's user activation.
  readView();
  game.fullscreen();
});
$("station").onchange = () => setView($("station").value, null, registerOpen);
function changeRegister() {
  drawRegister();
  const hash = currentViewHash();
  if (location.hash !== hash) {
    try { history.replaceState(null, "", hash); }
    catch { location.replace(hash); }
  }
}
$("register-search").addEventListener("input", applyRegisterSearch);
$("register-search-form").addEventListener("submit", event => { event.preventDefault(); applyRegisterSearch(); });
$("register-sort").onchange = changeRegister;
$("chart-sort").onchange = () => {
  const rows = hour === null ? day : buckets[hour];
  drawChart(rows, rank(rows));
  filterLog(null, false);
};
for (let month = 1; month <= 12; month++) {
  const name = new Intl.DateTimeFormat("en-US", {month:"long", timeZone:"UTC"}).format(Date.UTC(2000, month - 1, 1));
  $("register-month").add(new Option(name, String(month).padStart(2, "0")));
}
$("register-period").onchange = () => {
  $("register-sort").value = registerDefaultSort($("register-period").value);
  updateDateControls();
  changeRegister();
};
$("register-dates").onchange = changeRegister;
function sliderHour() {
  const value = $("time-slider").valueAsNumber;
  return value === -1 ? null : value;
}
$("time-slider").oninput = () => {
  const h = sliderHour();
  if (h !== hour) render(station, h);
};
// Update during a drag, then bookmark its final hour in a single history entry.
$("time-slider").onchange = () => setTime(sliderHour());
for (const id of ["brand", "activity-nav", "register-nav", "log-back"]) {
  $(id).onclick = event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    setView(station, null, id === "register-nav");
    $("page-title").focus();
  };
}
window.addEventListener("hashchange", readView);
$("log-clear").onclick = () => filterLog(null);
$("log-sort").onchange = () => {
  filterLog(null, false);
};
$("more").onclick = () => {
  const firstNew = limit;
  limit += pageSize;
  drawLog();
  $("log-body").children[firstNew]?.querySelector(".listen")?.focus({preventScroll:true});
};
$("play").onclick = togglePlayback;
$("seek").oninput = () => {
  const position = Number($("seek").value), request = signature;
  if (audio.readyState >= 1) audio.currentTime = position;
  else {
    audio.addEventListener("loadedmetadata", () => {
      if (request === signature) audio.currentTime = position;
    }, {once:true});
    audio.preload = "metadata";
    audio.load();
  }
};
for (const event of ["timeupdate", "durationchange", "loadedmetadata", "play", "pause", "ended", "seeked"])
  audio.addEventListener(event, syncPlayer);
audio.addEventListener("error", () => { if (selected && audio.getAttribute("src")) showAudioError(); });
if (onPi) {
  // A static game link can open immediately, even while the mode API is connecting.
  if (location.hash === "#booper") readView();
  if (window.birdAtlasMode) applyStationMode(window.birdAtlasMode.read());
  startStationFeed();
}
else readView();
