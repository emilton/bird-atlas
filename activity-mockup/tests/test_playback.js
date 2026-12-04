const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {test} = require("node:test");

const script = fs.readFileSync(__dirname + "/../activity.js", "utf8").split("\nfunction node(")[0];

class Player extends EventTarget {
  constructor() {
    super();
    this.dataset = {};
    this.currentTime = 0;
    this.duration = 15;
    this.paused = true;
  }
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
  load() { this.currentTime = 0; }
}

function page(saved, enabled = true) {
  const controls = Object.fromEntries(["audio", "playback-mode", "playback-choice", "playback-note", "audio-error", "spectrum", "spectrum-img"]
    .map(id => [id, id === "audio" ? new Player() : new EventTarget()]));
  const players = [controls.audio, new Player()];
  const store = new Map(saved ? [["bird-atlas-playback", saved]] : []);
  const images = [];
  class Image {
    constructor() { images.push(this); }
    removeAttribute(name) { delete this[name]; }
    replaceWith(image) { controls["spectrum-img"] = image; }
  }
  controls["spectrum-img"].removeAttribute = () => {};
  controls["spectrum-img"].replaceWith = image => { controls["spectrum-img"] = image; };
  controls["playback-choice"].querySelector = () => (controls.enhancedOption ||= {});
  const context = vm.createContext({
    window: new EventTarget(), location: {hash:"#station/day"}, Image,
    document: {body: {dataset: {source: "station"}, hasAttribute: () => enabled},
      getElementById: id => controls[id], querySelectorAll: () => players.filter(p => p.dataset.recordingId)},
    localStorage: {getItem: key => store.get(key), setItem: (key, value) => store.set(key, value)},
    stationAudio: id => "/api/activity/recordings/" + id
  });
  vm.runInContext(script, context);
  return {context, controls, players, store, images};
}

test("Enhanced is the initial preference, Original is remembered, and unsupported editions stay original", () => {
  for (const [saved, enabled, expected] of [[null, true, "enhanced"], ["original", true, "original"],
    ["enhanced", false, "original"]]) {
    const {context, controls} = page(saved, enabled);
    context.setRecordingAudio(controls.audio, 42);
    assert.equal(controls.audio.src.endsWith("?playback=enhanced"), expected === "enhanced");
    assert.equal(context.preferredPlaybackMode(), expected);
  }
});

test("switching updates Activity and Register, preserves position, and resumes only active audio", () => {
  const {context, controls, players, store} = page();
  for (const [index, player] of players.entries()) {
    context.setRecordingAudio(player, index + 1);
    player.currentTime = 4 + index;
  }
  players[0].play();
  store.set("bird-atlas-playback", "original");
  context.refreshPlaybackPreference();
  assert.equal(store.get("bird-atlas-playback"), "original");
  for (const [index, player] of players.entries()) {
    player.dispatchEvent(new Event("loadedmetadata"));
    assert.equal(player.src, "/api/activity/recordings/" + (index + 1));
    assert.equal(player.currentTime, 4 + index);
    assert.equal(player.paused, index !== 0);
  }
});

test("rapid mode changes and selecting another recording cannot restore a stale seek position", () => {
  const {context, controls, players, store} = page();
  const player = players[0];
  context.setRecordingAudio(player, 1);
  player.currentTime = 6;
  for (const mode of ["original", "enhanced", "original"]) {
    store.set("bird-atlas-playback", mode);
    context.refreshPlaybackPreference();
  }
  player.dispatchEvent(new Event("loadedmetadata"));
  assert.equal(player.currentTime, 6);
  store.set("bird-atlas-playback", "enhanced");
  context.refreshPlaybackPreference();
  context.setRecordingAudio(player, 2);
  player.dispatchEvent(new Event("loadedmetadata"));
  assert.equal(player.currentTime, 0);
  assert.equal(player.src, "/api/activity/recordings/2?playback=enhanced");
});

test("embedded mode forces Original without erasing the browser's Enhanced preference", () => {
  const {context, controls, store} = page();
  context.setRecordingAudio(controls.audio, 42);
  context.applyStationMode({embedded:true, microphone:"primary"});
  assert.equal(context.preferredPlaybackMode(), "original");
  assert.equal(controls.audio.src, "/api/activity/recordings/42");
  assert.notEqual(store.get("bird-atlas-playback"), "original");
  context.applyStationMode({embedded:false, microphone:"primary"});
  assert.equal(context.preferredPlaybackMode(), "enhanced");
  assert.equal(controls.audio.src, "/api/activity/recordings/42?playback=enhanced");
});

test("station mode changes leave the browser game alone and do not initialize its media", () => {
  const {context} = page();
  let created = 0, closed = 0;
  context.createBooper = () => { created++; return {close:() => closed++}; };
  context.applyStationMode({embedded:true});
  assert.equal(created, 0);
  context.applyStationMode({embedded:false});
  assert.equal(created, 0);
  context.applyStationMode({embedded:true});
  assert.equal(closed, 0);
});

test("spectrograms follow the exact clip and playback mode, ignore stale loads, and stop in embedded mode", () => {
  const {context, controls, players, images} = page();
  context.setRecordingAudio(controls.audio, 42);
  assert.equal(images.at(-1).src, "/api/activity/recordings/42?spectrogram=1&playback=enhanced");
  const stale = images.at(-1).onload;
  context.setRecordingAudio(controls.audio, 43);
  stale();
  assert.equal(controls.spectrum.hidden, true);
  images.at(-1).onload();
  assert.equal(controls.spectrum.hidden, false);
  assert.equal(controls["spectrum-img"], images.at(-1));
  context.changePlaybackMode("original");
  assert.equal(controls.spectrum.hidden, true);
  assert.equal(images.at(-1).src, "/api/activity/recordings/43?spectrogram=1&playback=original");
  const pending = images.at(-1).onload;
  context.applyStationMode({embedded:true});
  const count = images.length;
  pending();
  context.setRecordingAudio(controls.audio, 44);
  assert.equal(controls.spectrum.hidden, true);
  assert.equal(images.length, count);
  context.setRecordingAudio(players[1], 45);
  assert.equal(images.length, count);
  context.applyStationMode({embedded:false});
  assert.equal(images.at(-1).src, "/api/activity/recordings/44?spectrogram=1&playback=enhanced");
});

test("playback selection exists only in Settings", () => {
  const dashboard = fs.readFileSync(__dirname + "/../index.html", "utf8");
  const settings = fs.readFileSync(__dirname + "/../settings.html", "utf8");
  assert(!dashboard.includes('id="playback-choice"'));
  assert(settings.includes('id="settings-playback"'));
});
