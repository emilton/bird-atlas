const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const {JSDOM} = require("jsdom");
const source = path.join(__dirname, "..");
const clipScript = require("./portrait-script.cjs")("clip_script");
const photos = JSON.parse(fs.readFileSync(path.join(source, "../field-guide/data/article-photos.json")));
const flush = async () => { for (let i = 0; i < 3; i++) await new Promise(setImmediate); };
const metadata = {
  id:"42", source:"station", common_name:"Northern Cardinal", scientific_name:"Cardinalis cardinalis", guide_code:"norcar",
  date:"2026-12-03", time:"14:37:00", zone:"CST", detected_at:"2026-12-03T14:37:00-06:00", confidence:.98,
  station_name:"Bird Atlas", microphone_name:"Garden", available:true,
  audio_url:"/api/activity/recordings/42", download_url:"/api/activity/recordings/42?download=1"
};

async function page({query="?clip=42", home=false, origin="", clip=metadata, status=200, fail=false} = {}) {
  const dom = new JSDOM(fs.readFileSync(path.join(source, "clip.html"), "utf8"), {
    url:"http://bird-atlas/birds/clip.html" + query, runScripts:"outside-only", pretendToBeVisual:true
  });
  const win = dom.window, doc = win.document, calls = [];
  const frames = new Map();
  let nextFrame = 0;
  win.requestAnimationFrame = callback => { const id = ++nextFrame; frames.set(id, callback); return id; };
  win.cancelAnimationFrame = id => frames.delete(id);
  if (home) doc.body.setAttribute("data-microphones", "");
  if (origin) doc.body.dataset.publicOrigin = origin;
  doc.body.dataset.atlas = "atlas/";
  win.fetch = async (url, options) => {
    calls.push({url, options});
    if (fail) throw Error("offline");
    return {ok:status === 200, status, json:async() => clip};
  };
  let plays = 0;
  win.HTMLMediaElement.prototype.play = () => { plays++; return Promise.resolve(); };
  vm.runInContext(clipScript, dom.getInternalVMContext());
  await flush();
  return {win, doc, calls, frames, plays:() => plays,
    advanceFrame:() => { const pending = [...frames.values()]; frames.clear(); for (const callback of pending) callback(); },
    close:() => win.close()};
}

test("standalone Pi clip loads one exact detection and original audio without autoplay or Activity", async () => {
  const p = await page();
  try {
    const {doc, calls} = p;
    assert.deepEqual(calls.map(call => call.url), ["/api/activity/clips/42"]);
    assert.equal(doc.getElementById("clip-bird").textContent, "Northern Cardinal");
    assert.equal(doc.getElementById("clip-bird").getAttribute("href"), "atlas/species/norcar.html");
    assert.equal(doc.getElementById("clip-photo").getAttribute("src"), "atlas/species/images/norcar-" + photos.norcar.sha256.slice(0,16) + ".jpg");
    assert.match(doc.getElementById("clip-when").textContent, /December 3, 2026 · 2:37 PM CST/);
    assert.equal(doc.getElementById("clip-audio").getAttribute("src"), "http://bird-atlas/api/activity/recordings/42");
    assert.equal(doc.getElementById("clip-audio").preload, "none");
    assert.equal(doc.getElementById("clip-audio").controls, true);
    assert.equal(doc.getElementById("clip-audio").autoplay, false);
    assert.equal(p.plays(), 0);
    assert(!doc.querySelector('script[src*="activity.js"], script[src*="station-feed"], script[src*="station-mode"]'));
    assert.equal(doc.querySelectorAll('nav[aria-label="Main navigation"] a').length, 6);
    assert.equal(doc.getElementById("clip-save").getAttribute("href"), "http://bird-atlas/api/activity/recordings/42?download=1");
  } finally { p.close(); }
});

test("home clips retain exact microphone identity and Copy link uses configured public origin", async () => {
  for (const key of ["primary/42", "0123456789abcdef/42", "42"]) {
    const p = await page({query:"?clip=" + encodeURIComponent(key), home:true, origin:"https://station.example"});
    try {
      const name = key.includes("/") ? key.split("/")[0] : "primary";
      assert.equal(p.calls[0].url, "/api/microphones/" + name + "/clips/42");
      let copied;
      Object.defineProperty(p.win.navigator, "clipboard", {value:{writeText:async value => { copied = value; }}});
      p.doc.getElementById("clip-copy").click();
      await flush();
      assert.equal(copied, "https://station.example/clip.html?clip=" + encodeURIComponent(name + "/42"));
      assert.equal(p.doc.getElementById("copy-status").textContent, "Link copied.");
    } finally { p.close(); }
  }
});

test("clipboard fallback exposes selectable station-local link without losing the recording", async () => {
  const p = await page();
  try {
    p.doc.getElementById("clip-copy").click();
    await flush();
    assert.equal(p.doc.getElementById("clip-link-label").hidden, false);
    assert.equal(p.doc.getElementById("clip-link").value, "http://bird-atlas/birds/clip.html?clip=42");
    assert.equal(p.doc.activeElement.id, "clip-link");
    assert.equal(p.doc.getElementById("shared-recording").hidden, false);
  } finally { p.close(); }
});

test("missing, invalid, unknown, unavailable and disconnected clips have explicit states", async () => {
  for (const query of ["", "?clip=all%2F42", "?clip=primary%2F..%2F42", "?clip=0", "?clip=1234567890123456789"]) {
    const p = await page({query});
    try {
      assert.equal(p.calls.length, 0);
      assert.equal(p.doc.getElementById("shared-recording").hidden, true);
      assert.match(p.doc.getElementById("clip-state").textContent, /Choose Share clip|link is invalid/);
    } finally { p.close(); }
  }
  for (const setup of [{status:404}, {status:503}, {fail:true}]) {
    const p = await page(setup);
    try {
      assert.equal(p.doc.getElementById("shared-recording").hidden, true);
      assert.match(p.doc.getElementById("clip-state").textContent, /not found|could not load/);
    } finally { p.close(); }
  }
  const p = await page({clip:{...metadata, available:false, audio_url:null, download_url:null}});
  try {
    assert.equal(p.doc.getElementById("shared-recording").hidden, false);
    assert.equal(p.doc.getElementById("clip-audio").hidden, true);
    assert.equal(p.doc.getElementById("clip-save").hidden, true);
    assert.match(p.doc.getElementById("clip-unavailable").textContent, /no longer available/);
    assert.equal(p.doc.getElementById("clip-bird").textContent, metadata.common_name);
  } finally { p.close(); }
});

test("metadata text is escaped and external audio is never loaded", async () => {
  const p = await page({clip:{...metadata, common_name:'<img src=x onerror="alert(1)">', guide_code:"../bad", audio_url:"https://other.example/recording", download_url:"javascript:alert(1)"}});
  try {
    assert.equal(p.doc.getElementById("clip-bird").textContent, '<img src=x onerror="alert(1)">');
    assert.equal(p.doc.getElementById("clip-bird").children.length, 0);
    assert.equal(p.doc.getElementById("clip-bird").hasAttribute("href"), false);
    assert.equal(p.doc.getElementById("clip-audio").hasAttribute("src"), false);
    assert.equal(p.doc.getElementById("clip-save").hasAttribute("href"), false);
  } finally { p.close(); }
});

test("an available full-mode clip displays its same-origin original spectrogram lazily", async () => {
  const url = "/api/activity/recordings/42?spectrogram=1&playback=original";
  const p = await page({clip:{...metadata, spectrogram_url:url}});
  try {
    const spectrum = p.doc.getElementById("clip-spectrogram");
    assert.equal(spectrum.getAttribute("src"), "http://bird-atlas" + url);
    assert.equal(spectrum.hidden, false);
    assert.equal(spectrum.width, 320);
    assert.equal(spectrum.height, 112);
    assert.equal(spectrum.getAttribute("loading"), "lazy");
    assert.equal(spectrum.getAttribute("decoding"), "async");
    assert.match(spectrum.alt, /Northern Cardinal station recording/);
    assert.equal(p.calls.length, 1);
    spectrum.dispatchEvent(new p.win.Event("error"));
    assert.equal(spectrum.hidden, true);
    assert.equal(p.doc.getElementById("clip-spectrum").hidden, true);
    assert.equal(spectrum.hasAttribute("src"), false);
    assert.equal(p.doc.getElementById("clip-audio").hidden, false);
    assert.equal(p.doc.getElementById("clip-save").hidden, false);
  } finally { p.close(); }
});

test("embedded/pruned clips and external spectrogram URLs do not request a plot", async () => {
  for (const change of [{spectrogram_url:null}, {spectrogram_url:"https://other.example/plot.png"},
      {available:false, spectrogram_url:"/api/activity/recordings/42?spectrogram=1"}]) {
    const p = await page({clip:{...metadata, ...change}});
    try {
      const spectrum = p.doc.getElementById("clip-spectrogram");
      assert.equal(spectrum.hidden, true);
      assert.equal(spectrum.hasAttribute("src"), false);
      assert.equal(p.doc.getElementById("clip-spectrum").hidden, true);
      assert.equal(p.frames.size, 0);
      assert.equal(p.calls.length, 1);
    } finally { p.close(); }
  }
});

test("shared spectrogram cursor follows native audio seeks and safely handles metadata limits", async () => {
  const p = await page({clip:{...metadata, spectrogram_url:"/api/activity/recordings/42?spectrogram=1&playback=original"}});
  try {
    const audio = p.doc.getElementById("clip-audio"), cursor = p.doc.getElementById("clip-playhead");
    Object.defineProperty(audio, "duration", {value:NaN, writable:true});
    Object.defineProperty(audio, "currentTime", {value:0, writable:true});
    assert.equal(cursor.hidden, true);
    assert.equal(cursor.style.left, "0%");
    for (const [event, duration, current, expected] of [["loadedmetadata", 10, 2.5, "25%"],
        ["seeking", 10, 8, "80%"], ["seeked", 10, 20, "100%"], ["timeupdate", 10, -2, "0%"],
        ["durationchange", Infinity, 2, "0%"], ["durationchange", 0, 2, "0%"],
        ["timeupdate", 10, NaN, "0%"], ["ended", 10, 10, "100%"]]) {
      audio.duration = duration; audio.currentTime = current;
      audio.dispatchEvent(new p.win.Event(event));
      assert.equal(cursor.style.left, expected);
      assert.equal(cursor.hidden, !Number.isFinite(duration) || duration <= 0 || !Number.isFinite(current));
    }
    audio.dispatchEvent(new p.win.Event("emptied"));
    assert.equal(cursor.style.left, "0%");
    assert.equal(cursor.hidden, true);
    assert.equal(p.frames.size, 0);
    assert.equal(p.calls.length, 1);
  } finally { p.close(); }
});

test("shared spectrogram animates only during visible playback and stops on pause, end, page exit or plot error", async () => {
  const p = await page({clip:{...metadata, spectrogram_url:"/api/activity/recordings/42?spectrogram=1&playback=original"}});
  try {
    const audio = p.doc.getElementById("clip-audio"), cursor = p.doc.getElementById("clip-playhead");
    Object.defineProperty(audio, "duration", {value:20, writable:true});
    Object.defineProperty(audio, "currentTime", {value:5, writable:true});
    Object.defineProperty(audio, "paused", {value:false, writable:true});
    Object.defineProperty(audio, "ended", {value:false, writable:true});
    let hidden = false;
    Object.defineProperty(p.doc, "hidden", {get:() => hidden});
    audio.dispatchEvent(new p.win.Event("play"));
    assert.equal(cursor.style.left, "25%");
    assert.equal(p.frames.size, 1);
    audio.currentTime = 10; p.advanceFrame();
    assert.equal(cursor.style.left, "50%");
    assert.equal(p.frames.size, 1);
    audio.dispatchEvent(new p.win.Event("timeupdate"));
    assert.equal(p.frames.size, 1);
    audio.paused = true; audio.dispatchEvent(new p.win.Event("pause"));
    assert.equal(p.frames.size, 0);
    audio.paused = false; audio.dispatchEvent(new p.win.Event("playing"));
    assert.equal(p.frames.size, 1);
    hidden = true; p.doc.dispatchEvent(new p.win.Event("visibilitychange"));
    assert.equal(p.frames.size, 0);
    hidden = false; p.doc.dispatchEvent(new p.win.Event("visibilitychange"));
    assert.equal(p.frames.size, 1);
    p.win.dispatchEvent(new p.win.Event("pagehide"));
    audio.dispatchEvent(new p.win.Event("timeupdate"));
    assert.equal(p.frames.size, 0);
    p.win.dispatchEvent(new p.win.Event("pageshow"));
    assert.equal(p.frames.size, 1);
    audio.ended = true; audio.currentTime = 20; audio.dispatchEvent(new p.win.Event("ended"));
    assert.equal(cursor.style.left, "100%");
    assert.equal(p.frames.size, 0);
    audio.ended = false; audio.dispatchEvent(new p.win.Event("play"));
    assert.equal(p.frames.size, 1);
    p.doc.getElementById("clip-spectrogram").dispatchEvent(new p.win.Event("error"));
    assert.equal(p.frames.size, 0);
    assert.equal(cursor.hidden, true);
    assert.equal(audio.hidden, false);
    assert.equal(p.doc.getElementById("clip-save").hidden, false);
    assert.equal(p.calls.length, 1);
  } finally { p.close(); }
});
