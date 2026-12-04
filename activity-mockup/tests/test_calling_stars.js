const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {test} = require("node:test");
const vm = require("node:vm");
const {JSDOM} = require("jsdom");
const source = path.join(__dirname, "..");
const portraitScript = require("./portrait-script.cjs")("portrait_script");

function openPage(station = false, saved = null, hash = "", rarity = null, mode = null, microphones = null) {
  let html = fs.readFileSync(path.join(source, "index.html"), "utf8");
  if (station) html = html.replace("<body>", '<body data-source="station">');
  const dom = new JSDOM(html, {url: "http://bird-atlas/birds/" + hash, runScripts: "outside-only", pretendToBeVisual: true});
  const win = dom.window;
  win.evaluateForTest = script => vm.runInContext(script, dom.getInternalVMContext());
  win.evaluateForTest(portraitScript);
  win.matchMedia = () => ({matches: true});
  win.HTMLElement.prototype.scrollIntoView = function () {};
  win.HTMLMediaElement.prototype.play = function () { this.playedForTest = true; return Promise.resolve(); };
  win.HTMLMediaElement.prototype.pause = function () { this.playedForTest = false; };
  win.HTMLMediaElement.prototype.load = function () {};
  if (saved) win.localStorage.setItem("bird-atlas-starred", saved);
  win.evaluateForTest(fs.readFileSync(path.join(source, "sample.js"), "utf8"));
  if (rarity) win.evaluateForTest('const birdAtlasRarity = ' + JSON.stringify(rarity));
  if (mode) win.birdAtlasMode = {read: () => mode, ready: new Promise(() => {})};
  win.evaluateForTest(fs.readFileSync(path.join(source, "booper.js"), "utf8"));
  if (station) {
    if (microphones) win.birdAtlasMicrophones = microphones;
    let feed = fs.readFileSync(path.join(source, "../station-lab/pi-kit/atlas-site/station-feed.js"), "utf8");
    win.evaluateForTest(feed);
    win.startStationFeedForTest = win.startStationFeed;
    win.stationStartsForTest = 0;
    win.startStationFeed = () => { win.stationStartsForTest++; };
  }
  win.evaluateForTest(fs.readFileSync(path.join(source, "activity.js"), "utf8"));
  return {win, doc: win.document, close: () => win.close()};
}

test("four unique answers, replay, wrong answer retry, correct answer, next round and exit", async () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    win.location.hash = "#booper";
    win.readView();
    assert.equal(doc.title, "Who’s Calling? · Bird Atlas");
    let choices = [...doc.querySelectorAll(".booper-bird")];
    assert.equal(choices.length, 4);
    assert.equal(new Set(choices.map(b => b.dataset.code)).size, 4);
    doc.getElementById("calling-listen").click();
    await Promise.resolve();
    const audio = doc.getElementById("booper-call");
    const answer = /\/([^/]+)\.mp3$/.exec(audio.src)[1];
    const wrong = choices.find(b => b.dataset.code !== answer);
    wrong.focus();
    wrong.click();
    assert.match(doc.querySelector(".booper-message").textContent, /Try another/);
    assert(wrong.classList.contains("calling-tried"));
    assert.equal(wrong.tabIndex, -1);
    assert(choices.filter(b => b !== wrong).includes(doc.activeElement));
    assert.equal(doc.getElementById("calling-next").hidden, false);
    choices.find(b => b.dataset.code === answer).click();
    assert.match(doc.querySelector(".booper-message").textContent, /That’s right/);
    assert.equal(doc.getElementById("calling-next").hidden, false);
    assert.equal(doc.querySelectorAll(".calling-correct").length, 1);
    doc.getElementById("calling-next").click();
    assert.equal(doc.querySelectorAll(".booper-bird").length, 4);
    assert.equal(doc.querySelectorAll(".calling-correct").length, 0);
    assert.equal(doc.getElementById("calling-next").hidden, false);
    doc.getElementById("calling-exit").click();
    win.readView();
    assert.equal(doc.documentElement.classList.contains("booper-open"), false);
    assert.equal(audio.hasAttribute("src"), false);
    assert.equal(audio.playedForTest, false);
  } finally { page.close(); }
});

function fakeClock(win) {
  let now = 0, sequence = 0;
  win.Date.now = () => now;
  const pending = new Map();
  win.setTimeout = (callback, delay = 0) => {
    const id = ++sequence;
    pending.set(id, {callback, due: now + delay});
    return id;
  };
  win.clearTimeout = id => pending.delete(id);
  return {
    tick(ms) {
      now += ms;
      while (true) {
        const ready = [...pending].sort((a,b) => a[1].due - b[1].due).find(([, timer]) => timer.due <= now);
        if (!ready) break;
        pending.delete(ready[0]);
        ready[1].callback();
      }
    }
  };
}

function guessCorrect(doc) {
  const answer = /\/([^/]+)\.mp3$/.exec(doc.getElementById("booper-call").src)[1];
  doc.querySelector('.booper-bird[data-code="' + answer + '"]').click();
}

test("idle warmup prepares just four portraits, reuses them on entry, and respects Data Saver", () => {
  for (const saveData of [false, true]) {
    const page = openPage();
    const {win, doc} = page;
    try {
      const images = [], NativeImage = win.Image;
      win.Image = function (...args) { const image = new NativeImage(...args); images.push(image); return image; };
      Object.defineProperty(win.navigator, "connection", {value:{saveData}, configurable:true});
      const clock = fakeClock(win);
      win.evaluateForTest(doc.querySelector('script[data-calling-warmup]').textContent);
      win.dispatchEvent(new win.Event('load'));
      clock.tick(1499);
      assert.equal(images.length, 0);
      clock.tick(1);
      assert.equal(images.length, saveData ? 0 : 4);
      assert.equal(doc.querySelectorAll('.booper-bird').length, 0);
      assert.equal(doc.getElementById('booper-call').hasAttribute('src'), false);
      if (!saveData) assert(images.every(image => image.fetchPriority === 'low'));
      doc.getElementById('booper-nav').click();
      assert.equal(images.length, 4, 'opening reuses the warm portraits');
      assert(images.every(image => image.fetchPriority === 'auto'));
      assert.deepEqual([...doc.querySelectorAll('.booper-bird img')], images);
    } finally { page.close(); }
  }
});

function mockFeedbackAudio(win) {
  const records = {contexts:[], tones:[], puffs:[], filters:[]};
  const parameter = () => ({value:0, events:[],
    setValueAtTime(value, time) { this.events.push(['set', value, time]); },
    linearRampToValueAtTime(value, time) { this.events.push(['linear', value, time]); },
    exponentialRampToValueAtTime(value, time) { this.events.push(['exponential', value, time]); }
  });
  const node = () => ({disconnected:false, connect() {}, disconnect() { this.disconnected = true; }});
  const source = () => ({...node(), frequency:parameter(), stops:[],
    start(time) { this.startTime = time; }, stop(time) { this.stops.push(time); }
  });
  win.AudioContext = class {
    constructor() { this.state = 'suspended'; this.currentTime = 1; this.sampleRate = 22050;
      this.destination = {}; this.resumes = 0; records.contexts.push(this); }
    resume() { this.resumes++; this.state = 'running'; return Promise.resolve(); }
    suspend() { this.state = 'suspended'; return Promise.resolve(); }
    createGain() { return {...node(), gain:parameter()}; }
    createOscillator() { const tone = source(); records.tones.push(tone); return tone; }
    createBuffer(channels, length) { return {getChannelData:() => new Float32Array(length)}; }
    createBufferSource() { const air = source(); records.puffs.push(air); return air; }
    createBiquadFilter() { const filter = {...node(), Q:parameter(), frequency:parameter()}; records.filters.push(filter); return filter; }
  };
  return records;
}

test("answer feedback makes a soft poof or short chime without restarting the bird call", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    const sounds = mockFeedbackAudio(win);
    doc.getElementById('booper-nav').click();
    assert.equal(sounds.contexts.length, 0, 'the audio context stays lazy until an answer click');
    const audio = doc.getElementById('booper-call');
    Object.defineProperty(audio, 'paused', {configurable:true, get:() => !audio.playedForTest});
    audio.currentTime = 4.25;
    const answer = /\/([^/]+)\.mp3$/.exec(audio.src)[1];
    const wrong = doc.querySelector('.booper-bird:not([data-code="' + answer + '"])');
    wrong.click();
    assert.equal(sounds.puffs.length, 1);
    assert.equal(sounds.tones.length, 0);
    assert.equal(sounds.filters[0].type, 'lowpass');
    assert(sounds.puffs[0].stops[0] - sounds.puffs[0].startTime < .2);
    assert.equal(audio.currentTime, 4.25);
    wrong.click();
    assert.equal(sounds.puffs.length, 1, 'a dismissed bird cannot play feedback twice');
    guessCorrect(doc);
    assert.equal(sounds.tones.length, 12);
    assert(sounds.tones.every(tone => tone.type === 'sine' && tone.stops[0] - tone.startTime < .6));
    assert.equal(audio.currentTime, 4.25, 'the chime layers over the current bird call');
    guessCorrect(doc);
    assert.equal(sounds.tones.length, 12, 'a solved round cannot replay its chime');
    Object.defineProperty(doc, 'hidden', {value:true, configurable:true});
    doc.dispatchEvent(new win.Event('visibilitychange'));
    assert(sounds.tones.every(tone => tone.disconnected));
    assert.equal(sounds.contexts[0].state, 'suspended');
  } finally { page.close(); }
});

test("feedback stops on exit", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    const sounds = mockFeedbackAudio(win);
    doc.getElementById('booper-nav').click();
    guessCorrect(doc);
    doc.getElementById('calling-exit').click();
    win.readView();
    assert(sounds.tones.every(tone => tone.disconnected));
    assert.equal(sounds.contexts[0].state, 'suspended');
  } finally { page.close(); }
});

test("unavailable audio hardware does not prevent answering", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    win.AudioContext = class { constructor() { throw Error('audio hardware unavailable'); } };
    doc.getElementById('booper-nav').click();
    guessCorrect(doc);
    assert.match(doc.querySelector('.booper-message').textContent, /That’s right/);
  } finally { page.close(); }
});

test("opening fetches only this round's portraits and warms the next after an answer", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    const images = [], NativeImage = win.Image;
    win.Image = function (...args) { const image = new NativeImage(...args); images.push(image); return image; };
    doc.getElementById("booper-nav").click();
    assert.equal(images.length, 4, "the background and first call do not compete with next-round portraits");
    const audio = doc.getElementById("booper-call");
    const answer = /\/([^/]+)\.mp3$/.exec(audio.src)[1];
    doc.querySelector('.booper-bird:not([data-code="' + answer + '"])').click();
    assert.equal(images.length, 4);
    guessCorrect(doc);
    assert.equal(images.length, 8);
    assert(images.slice(4).every(image => image.fetchPriority === "low"));
    const prepared = images.slice(4);
    doc.getElementById("calling-next").click();
    assert.equal(images.length, 8, "the next round reuses the prepared images");
    assert.deepEqual([...doc.querySelectorAll(".booper-bird img")], prepared);
  } finally { page.close(); }
});

test("Next bird skips an unanswered round and correct guesses advance after two seconds", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    win.location.hash = "#booper";
    win.readView();
    const clock = fakeClock(win);
    const next = doc.getElementById("calling-next");
    const audio = doc.getElementById("booper-call");
    const first = audio.src;
    assert.equal(next.hidden, false);
    next.click();
    assert.notEqual(audio.src, first);
    assert.equal(doc.querySelector(".calling-correct"), null);
    guessCorrect(doc);
    const solved = doc.querySelector(".booper-bird");
    assert.equal(next.textContent, "Next bird (2)");
    clock.tick(999);
    assert.equal(next.textContent, "Next bird (2)");
    clock.tick(1);
    assert.equal(next.textContent, "Next bird (1)");
    clock.tick(999);
    assert.equal(doc.querySelector(".booper-bird"), solved);
    clock.tick(1);
    assert.notEqual(doc.querySelector(".booper-bird"), solved);
    assert.equal(doc.querySelector(".calling-correct"), null);
    assert.equal(next.hidden, false);
    assert.equal(next.textContent, "Next bird");
  } finally { page.close(); }
});

test("the full call continues until the next round, including the answer reveal", async () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    win.location.hash = "#booper";
    win.readView();
    await Promise.resolve();
    const clock = fakeClock(win), audio = doc.getElementById("booper-call");
    Object.defineProperty(audio, "paused", {configurable:true, get:() => !audio.playedForTest});
    clock.tick(10000);
    assert.equal(audio.playedForTest, true, "long calls are not cut off at ten seconds");
    audio.currentTime = 12;
    const current = audio.src;
    guessCorrect(doc);
    assert.equal(audio.currentTime, 12, "answering does not restart or stop the current call");
    assert.equal(audio.playedForTest, true);
    clock.tick(1999);
    assert.equal(audio.src, current);
    assert.equal(audio.playedForTest, true);
    audio.dispatchEvent(new win.Event("ended"));
    assert.equal(audio.playedForTest, true, "a short call replays through the remaining reveal");
    assert.equal(audio.currentTime, 0);
    clock.tick(1);
    assert.notEqual(audio.src, current);
    doc.getElementById("calling-exit").click();
    win.readView();
    assert.equal(audio.playedForTest, false);
  } finally { page.close(); }
});

test("manual next prevents a second advance, hidden games pause, and exit cancels advancing", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    win.location.hash = "#booper";
    win.readView();
    const clock = fakeClock(win);
    guessCorrect(doc);
    clock.tick(1000);
    doc.getElementById("calling-next").click();
    assert.equal(doc.getElementById("calling-next").textContent, "Next bird");
    const skipped = doc.querySelector(".booper-bird");
    clock.tick(3000);
    assert.equal(doc.querySelector(".booper-bird"), skipped);
    guessCorrect(doc);
    Object.defineProperty(doc, "hidden", {configurable: true, value: true});
    doc.dispatchEvent(new win.Event("visibilitychange"));
    clock.tick(3000);
    assert.equal(doc.querySelector(".booper-bird"), skipped);
    Object.defineProperty(doc, "hidden", {configurable: true, value: false});
    doc.dispatchEvent(new win.Event("visibilitychange"));
    clock.tick(3000);
    assert.notEqual(doc.querySelector(".booper-bird"), skipped);
    guessCorrect(doc);
    doc.getElementById("calling-exit").click();
    win.readView();
    const exited = doc.querySelector(".booper-bird");
    clock.tick(3000);
    assert.equal(doc.querySelector(".booper-bird"), exited);
    assert.equal(doc.getElementById("booper-call").hasAttribute("src"), false);
    assert.equal(doc.documentElement.classList.contains("booper-open"), false);
  } finally { page.close(); }
});

test("Activity puts starred birds first without hiding other birds", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    assert.equal(doc.getElementById("chart-sort").value, "rarity");
    const star = [...doc.querySelectorAll("#plots .bird-star")].at(-1);
    const code = star.dataset.star;
    const before = doc.getElementById("record-name").textContent;
    star.click();
    assert.equal(doc.getElementById("record-name").textContent, before);
    assert.equal(doc.querySelector('#plots .bird-star[data-star="' + code + '"]').getAttribute("aria-pressed"), "true");
    const saved = win.localStorage.getItem("bird-atlas-starred");
    assert.equal(JSON.parse(saved).length, 1);
    doc.getElementById("chart-sort").value = "starred";
    doc.getElementById("chart-sort").dispatchEvent(new win.Event("change"));
    assert.equal(doc.querySelectorAll("#plots .bar").length, 10);
    assert.equal(doc.querySelector("#plots .bar").dataset.species, code);
    assert(doc.querySelector("#plots .bird-star svg use"));
    assert.equal(doc.querySelector("#plots .bird-star use").getAttribute("href"), "#i-star");
    assert.equal(doc.querySelector("#plots .bar-row").firstElementChild.className, "bird-star");
    const restored = openPage(false, saved);
    assert.equal(restored.doc.querySelector('#plots .bird-star[data-star="' + code + '"]').getAttribute("aria-pressed"), "true");
    restored.close();
    win.setView("chicago", null, true);
    const registerStar = doc.querySelector('#species-register .bird-star[data-star="' + code + '"]');
    assert.equal(registerStar.getAttribute("aria-pressed"), "true");
    doc.getElementById("register-sort").value = "starred";
    doc.getElementById("register-sort").dispatchEvent(new win.Event("change"));
    assert.equal(doc.querySelectorAll(".species-entry").length, 1);
    assert.equal(doc.querySelector(".species-entry").dataset.species, code);
    assert.equal(doc.querySelector(".bird-identity").firstElementChild.className, "bird-star");
    doc.querySelector('#species-register .bird-star[data-star="' + code + '"]').click();
    assert.equal(JSON.parse(win.localStorage.getItem("bird-atlas-starred")).length, 0);
    assert.equal(doc.querySelectorAll(".species-entry").length, 0);
    assert.match(doc.getElementById("empty-register").textContent, /No starred birds yet/);
    doc.getElementById("register-sort").value = "name";
    doc.getElementById("register-sort").dispatchEvent(new win.Event("change"));
    assert.equal(doc.querySelectorAll(".species-entry").length, 10);
    doc.getElementById("register-sort").value = "starred";
    doc.getElementById("register-sort").dispatchEvent(new win.Event("change"));
    assert.match(win.location.hash, /sort=starred/);
  } finally { page.close(); }
});

test("Activity groups stars alphabetically before counts while Register filters stars", () => {
  const page = openPage(false, '["Cyanocitta cristata","Cardinalis cardinalis","Turdus migratorius"]');
  const {win, doc} = page;
  try {
    doc.getElementById("chart-sort").value = "starred";
    doc.getElementById("chart-sort").dispatchEvent(new win.Event("change"));
    const codes = selector => Array.from(doc.querySelectorAll(selector), el => el.dataset.species);
    assert.deepEqual(codes("#plots .bar").slice(0, 3), ["amerob", "blujay", "norcar"]);
    assert.equal(codes("#plots .bar").length, 10);
    const otherCounts = Array.from(doc.querySelectorAll("#plots .bar .count")).slice(3).map(el => Number(el.textContent));
    assert.deepEqual(otherCounts, [...otherCounts].sort((a,b) => b-a));
    win.setView("chicago", null, true);
    doc.getElementById("register-sort").value = "starred";
    doc.getElementById("register-sort").dispatchEvent(new win.Event("change"));
    assert.deepEqual(codes(".species-entry"), ["amerob", "blujay", "norcar"]);
    const result = win.evaluateForTest('({entries: Object.entries(observations.register.chicago), total: 959})');
    const originalOrder = result.entries.map(([code]) => code);
    win.drawRegister(result, true);
    assert.deepEqual(result.entries.map(([code]) => code), originalOrder);
    doc.querySelector('.species-entry[data-species="blujay"] .bird-star').click();
    assert.deepEqual(codes(".species-entry"), ["amerob", "norcar"]);
    doc.getElementById("register-sort").value = "most";
    doc.getElementById("register-sort").dispatchEvent(new win.Event("change"));
    assert.equal(codes(".species-entry").length, 10);
    win.setView("chicago", null);
    doc.getElementById("chart-sort").value = "most";
    doc.getElementById("chart-sort").dispatchEvent(new win.Event("change"));
    assert.equal(codes("#plots .bar").length, 10);
    assert.equal(doc.querySelectorAll('#day-previous span').length, 1);
    assert.equal(doc.querySelector('#day-previous span').textContent, "Yesterday");
    assert.equal(doc.querySelector('#day-next span').textContent, "Tomorrow");
  } finally { page.close(); }
});

test("all bird sort menus share one catalog while keeping view and period defaults", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    const expected = [["rarity","Rarity"],["most","Most spotted"],["least","Least spotted"],["starred","Starred"],
      ["name","Name (A–Z)"],["first","First spotted"],["last","Last spotted"],["confidence","Confidence"]];
    for (const id of ["chart-sort", "log-sort", "register-sort"])
      assert.deepEqual(Array.from(doc.getElementById(id).options, option => [option.value, option.textContent]), expected);
    assert.equal(doc.getElementById("chart-sort").value, "rarity");
    assert.equal(doc.getElementById("log-sort").value, "rarity");
    win.setView("chicago", null, true);
    assert.equal(doc.getElementById("register-sort").value, "last");
    for (const period of ["day", "week", "month", "year", "custom", "all"]) {
      doc.getElementById("register-period").value = period;
      doc.getElementById("register-period").dispatchEvent(new win.Event("change"));
      assert.equal(doc.getElementById("register-sort").value, period === "all" ? "last" : "most");
    }
  } finally { page.close(); }
});

function controlledSorts(win) {
  win.evaluateForTest(`observations.rarity.chicago.ratings = {
    amerob:{rank:0,label:"Abundant"}, blujay:{rank:4,label:"Rare"}, norcar:{rank:4,label:"Rare"}
  };
  observations.stations.chicago = [[300,"blujay",.75],[250,"norcar",.7],[250,"bkcchi",null],
    [200,"amerob",.8],[90,"amerob",.9],[80,"amerob",.7],[50,"blujay",.95],[40,"norcar",.6]];
  observations.register.chicago = {
    amerob:{count:3,first:[observations.date,80],last:[observations.date,200],maxConfidence:.9,calls:[]},
    blujay:{count:2,first:[observations.date,50],last:[observations.date,300],maxConfidence:.95,calls:[]},
    norcar:{count:2,first:[observations.date,40],last:[observations.date,250],maxConfidence:.7,calls:[]},
    bkcchi:{count:1,first:[observations.date,250],last:[observations.date,250],maxConfidence:null,calls:[]}
  }; render("chicago",null,false,null,true);`);
}

test("every detected-bird sort orders its own count, time, confidence, rarity or star metric", () => {
  const page = openPage(false, '["Cyanocitta cristata","Cardinalis cardinalis"]');
  const {win, doc} = page;
  try {
    controlledSorts(win);
    const expected = {rarity:["blujay","norcar","amerob","bkcchi"], most:["amerob","blujay","norcar","bkcchi"],
      least:["bkcchi","blujay","norcar","amerob"], starred:["blujay","norcar","amerob","bkcchi"],
      name:["amerob","bkcchi","blujay","norcar"], first:["norcar","blujay","amerob","bkcchi"],
      last:["blujay","bkcchi","norcar","amerob"], confidence:["blujay","amerob","norcar","bkcchi"]};
    for (const [sort, codes] of Object.entries(expected)) {
      doc.getElementById("chart-sort").value = sort;
      doc.getElementById("chart-sort").dispatchEvent(new win.Event("change"));
      assert.deepEqual(Array.from(doc.querySelectorAll("#plots .bar"), bar => bar.dataset.species), codes, sort);
    }
    doc.getElementById("log-sort").value = "starred";
    doc.getElementById("log-sort").dispatchEvent(new win.Event("change"));
    assert.deepEqual(Array.from(win.logRows(), row => row[1]),
      ["blujay","blujay","norcar","norcar","amerob","amerob","amerob","bkcchi"]);
    assert.equal(win.logRows().length, 8);
    win.setView("chicago", null, true);
    for (const [sort, codes] of Object.entries(expected)) {
      doc.getElementById("register-sort").value = sort;
      doc.getElementById("register-sort").dispatchEvent(new win.Event("change"));
      assert.deepEqual(Array.from(doc.querySelectorAll(".species-entry"), item => item.dataset.species),
        sort === "starred" ? ["blujay","norcar"] : codes, "Register " + sort);
    }
  } finally { page.close(); }
});

test("detected-bird first/last sorts respect feed chronology through a repeated daylight-saving hour", async () => {
  const page = openPage(true);
  const {win, doc} = page;
  try {
    await Promise.resolve();
    win.rememberSpecies({species:{"Turdus migratorius":["American Robin","amerob"],"Cardinalis cardinalis":["Northern Cardinal","norcar"]}});
    const rows = [[4000,"Turdus migratorius","2026-11-01",2,true,.9], [7190,"Cardinalis cardinalis","2026-11-01",1,true,.9]];
    doc.getElementById("chart-sort").value = "last";
    assert.deepEqual(Array.from(win.rank(rows), ([code]) => code), ["Turdus migratorius","Cardinalis cardinalis"]);
    doc.getElementById("chart-sort").value = "first";
    assert.deepEqual(Array.from(win.rank(rows), ([code]) => code), ["Cardinalis cardinalis","Turdus migratorius"]);
  } finally { page.close(); }
});

test("Register rarity uses the selected range end or latest sighting date and preserves rarity bookmarks", () => {
  const catalog = {regions:{chicago:{label:"Greater Chicago",seasons:[{start:"01-01",label:"Winter"},{start:"06-01",label:"Summer"}],
    levels:{A:{rank:0,label:"Abundant"},R:{rank:4,label:"Rare"}}}},species:{amerob:{chicago:["R","A"]},norcar:{chicago:["A","R"]}}};
  const page = openPage(false, null, "", catalog);
  const {win, doc} = page;
  try {
    win.evaluateForTest(`observations.register.chicago = Object.fromEntries(["amerob","norcar"].map(code => [code,{
      count:2,first:["2026-01-15",40],last:["2026-06-15",80],maxConfidence:.9,calls:[],
      days:{"2026-01-15":{count:1,first:40,last:40,maxConfidence:.9},"2026-06-15":{count:1,first:80,last:80,maxConfidence:.9}}
    }]));`);
    win.setView("chicago", null, true);
    const sort = doc.getElementById("register-sort");
    sort.value = "rarity"; sort.dispatchEvent(new win.Event("change"));
    assert.equal(doc.querySelector(".species-entry").dataset.species, "norcar");
    doc.getElementById("register-from").value = "2026-01-01";
    doc.getElementById("register-to").value = "2026-01-31";
    doc.getElementById("register-period").value = "custom";
    doc.getElementById("register-period").dispatchEvent(new win.Event("change"));
    sort.value = "rarity"; sort.dispatchEvent(new win.Event("change"));
    assert.equal(doc.querySelector(".species-entry").dataset.species, "amerob");
    assert.match(win.location.hash, /sort=rarity/);
  } finally { page.close(); }
});

test("Rarity defaults to scarcer birds, then detections, with unrated birds last", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    win.evaluateForTest(`observations.rarity.chicago.ratings = {
      amerob: {rank: 0, label: "Abundant"}, blujay: {rank: 4, label: "Rare"},
      norcar: {rank: 4, label: "Rare"}, houfin: {rank: 6, label: "Accidental"}
    };
    observations.stations.chicago = [
      [40000,"amerob",.9],[39900,"amerob",.9],[39800,"amerob",.9],
      [39700,"blujay",.9],[39600,"norcar",.9],[39500,"norcar",.9],
      [39400,"houfin",.9],[39300,"bkcchi",.9],[39200,"bkcchi",.9]
    ]; render("chicago", null, false, null, true);`);
    assert.equal(doc.getElementById("chart-sort").value, "rarity");
    assert.equal(doc.getElementById("log-sort").value, "rarity");
    assert.deepEqual(Array.from(doc.querySelectorAll("#plots .bar"), el => el.dataset.species),
      ["houfin", "norcar", "blujay", "amerob", "bkcchi"]);
    assert.deepEqual(Array.from(win.logRows(), row => row[1]),
      ["houfin", "norcar", "norcar", "blujay", "amerob", "amerob", "amerob", "bkcchi", "bkcchi"]);
  } finally { page.close(); }
});

test("live rarity resolves guide codes and the observation date across New Year", async () => {
  const catalog = {regions: {chicago: {
    label: "Greater Chicago", seasons: [{start:"12-01",label:"Winter"},{start:"06-01",label:"Summer"}],
    levels: {A:{rank:0,label:"Abundant"}, R:{rank:4,label:"Rare"}}
  }}, species: {amerob:{chicago:["R","A"]}, norcar:{chicago:["A","R"]}}};
  const page = openPage(true, null, "", catalog);
  const {win} = page;
  try {
    await Promise.resolve();
    win.rememberSpecies({species: {"Turdus migratorius":["American Robin","amerob"], "Cardinalis cardinalis":["Northern Cardinal","norcar"]}});
    for (const [date, expected] of [["2026-11-30",0],["2026-12-01",4],["2027-01-01",4],["2027-06-01",0]]) {
      win.evaluateForTest('observations.date = ' + JSON.stringify(date));
      assert.equal(win.birdRarity("Turdus migratorius").rank, expected, date);
    }
    assert.equal(win.birdRarity("Unmapped species"), null);
  } finally { page.close(); }
});

test("changing either Activity sort clears the bird filter while keeping the hour and focus", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    const second = win.evaluateForTest('day[0][0]');
    const hour = Math.floor(second / 3600);
    win.setView("chicago", hour);
    const total = win.logRows().length;
    const choices = ["chart-sort", "log-sort"].flatMap(id => Array.from(doc.getElementById(id).options, option => [id, option.value]));
    for (const [id, order] of choices) {
      doc.querySelector("#plots .bar").click();
      assert.equal(doc.getElementById("log-clear").hidden, false);
      const select = doc.getElementById(id);
      select.focus();
      select.value = order;
      select.dispatchEvent(new win.Event("change"));
      assert.equal(select.value, order);
      assert.equal(doc.activeElement, select);
      assert.equal(doc.getElementById("log-clear").hidden, true);
      assert.equal(doc.querySelector('#plots .bar[aria-pressed="true"]'), null);
      assert.equal(win.logRows().length, total);
      assert.equal(win.evaluateForTest("hour"), hour);
      assert.match(doc.getElementById("log-status").textContent, /^All birds · /);
    }
  } finally { page.close(); }
});

test("selecting a bird defaults its log to highest confidence without changing the chart order", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    const code = doc.querySelector("#plots .bar").dataset.species;
    doc.querySelector("#plots .bar").click();
    assert.equal(doc.getElementById("log-sort").value, "confidence");
    assert.equal(doc.getElementById("chart-sort").value, "rarity");
    const rows = win.logRows();
    assert(rows.every(row => row[1] === code));
    const confidence = Array.from(rows, row => row[5]);
    assert.deepEqual(confidence, [...confidence].sort((a,b) => b-a));
    doc.getElementById("log-sort").value = "last";
    doc.getElementById("log-sort").dispatchEvent(new win.Event("change"));
    assert.equal(doc.getElementById("log-clear").hidden, true);
    assert.equal(doc.getElementById("log-sort").value, "last");
  } finally { page.close(); }
});

test("the detection log expands by 25 and resets pagination after sorting", () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    assert(win.logRows().length > 50);
    assert.equal(doc.querySelectorAll("#log-body tr").length, 25);
    doc.getElementById("more").click();
    assert.equal(doc.querySelectorAll("#log-body tr").length, 50);
    doc.getElementById("log-sort").value = "last";
    doc.getElementById("log-sort").dispatchEvent(new win.Event("change"));
    assert.equal(doc.querySelectorAll("#log-body tr").length, 25);
  } finally { page.close(); }
});

test("Save clip and Share clip keep the exact selected station recording and hide when absent", async () => {
  const page = openPage(true);
  const {win, doc} = page;
  try {
    await Promise.resolve();
    win.rememberSpecies({species: {"Turdus migratorius": ["American Robin", "amerob"]}});
    const row = [36000, "Turdus migratorius", "2026-12-03", 42, true, .91];
    win.setRecording(row);
    const save = doc.getElementById("save-clip"), share = doc.getElementById("share-clip");
    assert.equal(save.hidden, false);
    assert.equal(save.getAttribute("href"), "/api/activity/recordings/42?download=1");
    assert.match(save.getAttribute("aria-label"), /American Robin/);
    assert.equal(share.hidden, false);
    assert.equal(share.href, "http://bird-atlas/birds/clip.html?clip=42");
    win.setRecording([...row.slice(0, 4), false, .91]);
    assert.equal(save.hidden, true);
    assert.equal(save.hasAttribute("href"), false);
    assert.equal(share.hidden, true);
    assert.equal(share.hasAttribute("href"), false);
    win.setRecording(null);
    assert.equal(save.hidden, true);
  } finally { page.close(); }
});

test("Share clip uses the public home origin and preserves primary or combined microphone IDs", async () => {
  const page = openPage(true);
  const {win, doc} = page;
  try {
    await Promise.resolve();
    win.rememberSpecies({species: {"Turdus migratorius": ["American Robin", "amerob"]}});
    win.birdAtlasMicrophones = {};
    doc.body.dataset.publicOrigin = "https://station.example";
    for (const [id, key] of [[42, "primary/42"], ["0123456789abcdef/42", "0123456789abcdef/42"]]) {
      win.setRecording([36000, "Turdus migratorius", "2026-12-03", id, true, .91]);
      assert.equal(doc.getElementById("share-clip").href, "https://station.example/clip.html?clip=" + encodeURIComponent(key));
    }
    doc.body.dataset.publicOrigin = "https://example.invalid";
    win.setRecording([36000, "Turdus migratorius", "2026-12-03", 42, true, .91]);
    assert.equal(doc.getElementById("share-clip").href, "http://bird-atlas/birds/clip.html?clip=primary%2F42");
  } finally { page.close(); }
});

test("a direct station game link opens before the station feed connects", async () => {
  const page = openPage(true, null, "#booper");
  try {
    await Promise.resolve();
    assert.equal(page.doc.title, "Who’s Calling? · Bird Atlas");
    assert.equal(page.doc.querySelectorAll(".booper-bird").length, 4);
    assert.equal(page.doc.documentElement.classList.contains("booper-open"), true);
  } finally { page.close(); }
});

test("leaving a cold station game immediately loads Activity with the station's local date", async () => {
  const page = openPage(true, null, "#booper");
  const {win, doc} = page;
  try {
    await Promise.resolve();
    win.evaluateForTest('observations.date = "2099-01-01"');
    const day = {date:"2026-12-03", today:"2026-12-03", state:"ready", zone:"CST",
      rows:[[36000,"Turdus migratorius","2026-12-03",42,true,.98]],
      species:{"Turdus migratorius":["American Robin","amerob"]}};
    let finishDay, reads = 0;
    const response = value => ({ok:true,status:200,headers:{get:()=>null},json:async()=>value});
    win.fetch = async url => {
      if (url.pathname.endsWith("/day")) {
        reads++;
        if (reads === 1) return new Promise(resolve => {finishDay = () => resolve(response(day));});
        return response(day);
      }
      return response({entries:[["Turdus migratorius",{first:[day.date,36000]}]]});
    };
    await win.startStationFeedForTest();
    assert.equal(reads, 0, "game startup does not fetch hidden Activity");
    doc.getElementById("calling-exit").click();
    win.readView();
    assert.equal(reads, 1, "exit starts a day request immediately, without waiting for the poll");
    assert.equal(doc.getElementById("page-title").textContent, "Daily detections");
    assert.equal(doc.getElementById("date-label").textContent, "Loading station date…");
    assert.equal(doc.getElementById("time-slider").disabled, true);
    assert.match(doc.getElementById("plots").textContent, /Loading detections/);
    finishDay();
    for (let i = 0; i < 4; i++) await new Promise(setImmediate);
    assert.equal(doc.getElementById("page-title").textContent, "1 detection today");
    assert.match(doc.getElementById("date-label").textContent, /December 3, 2026/);
    assert.equal(doc.getElementById("time-slider").disabled, false);
    assert.equal(doc.querySelectorAll("#plots .bar").length, 1);
    doc.getElementById("booper-nav").click();
    doc.getElementById("calling-exit").click();
    win.readView();
    for (let i = 0; i < 4; i++) await new Promise(setImmediate);
    assert.equal(reads, 2, "a warm game exit also revalidates Activity immediately");
    assert.equal(doc.querySelectorAll("#plots .bar").length, 1);
  } finally { page.close(); }
});

test("returning from Register after an in-flight day was discarded reloads immediately", async () => {
  const page = openPage(true), {win, doc} = page;
  try {
    let finishDay, reads = 0;
    const day = {date:"2026-12-04",today:"2026-12-04",state:"ready",zone:"CST",rows:[],species:{}};
    const response = value => ({ok:true,status:200,headers:{get:()=>null},json:async()=>value});
    win.fetch = async url => {
      if (url.pathname.endsWith("/day")) {
        reads++;
        return reads === 1 ? new Promise(resolve => {finishDay = () => resolve(response(day));}) : response(day);
      }
      return response({state:"ready",zone:"CST",species:{},entries:[],total:0,first:null,last:null});
    };
    await win.startStationFeedForTest();
    assert.equal(reads, 1);
    doc.getElementById("register-nav").click();
    finishDay();
    for (let i=0;i<4;i++) await new Promise(setImmediate);
    doc.getElementById("activity-nav").click();
    for (let i=0;i<4;i++) await new Promise(setImmediate);
    assert.equal(reads, 2, "returning starts a new day request without the 15-second poll");
    assert.equal(doc.getElementById("page-title").textContent, "0 detections today");
    assert.equal(doc.getElementById("time-slider").disabled, false);
  } finally { page.close(); }
});

test("rapid Activity/Register switching queues a refresh behind an outstanding request", async () => {
  const page = openPage(true), {win, doc} = page;
  try {
    let finishDay, reads = 0;
    const day = {date:"2026-12-04",today:"2026-12-04",state:"ready",zone:"CST",rows:[],species:{}};
    const response = value => ({ok:true,status:200,headers:{get:()=>null},json:async()=>value});
    win.fetch = async url => {
      if (url.pathname.endsWith("/day")) {
        reads++;
        return reads === 1 ? new Promise(resolve => {finishDay = () => resolve(response(day));}) : response(day);
      }
      return response({state:"ready",zone:"CST",species:{},entries:[],total:0,first:null,last:null});
    };
    await win.startStationFeedForTest();
    for (let i=0;i<5;i++) {
      doc.getElementById("register-nav").click();
      doc.getElementById("activity-nav").click();
    }
    assert.equal(reads, 1, "tab clicks do not launch concurrent day requests");
    finishDay();
    for (let i=0;i<6;i++) await new Promise(setImmediate);
    assert.equal(reads, 2, "one follow-up handles all rapid tab switches");
    assert.equal(doc.getElementById("page-title").textContent, "0 detections today");
    assert.equal(doc.getElementById("register").hidden, true);
  } finally { page.close(); }
});

test("Activity starts discovery while the mode request is still pending", () => {
  const page = openPage(true, null, "", null, {embedded:true,microphone:"primary"});
  try {
    assert.equal(page.win.stationStartsForTest, 1);
  } finally { page.close(); }
});

test("a failed initial microphone discovery recovers through one bounded polling loop", async () => {
  let discoveries = 0, settingsWatchers = 0;
  const microphones = {
    chooseMicrophone: async () => { discoveries++; throw Error("temporarily offline"); },
    refreshMicrophones: async () => { if (++discoveries < 3) throw Error("temporarily offline"); return false; },
    onSettingsChanged: () => { settingsWatchers++; },
    basePath: () => "/api/microphones/primary/", stationAudio: id => "/api/microphones/primary/recordings/" + id,
    recordingSource: () => ""
  };
  const page = openPage(true, null, "", null, null, microphones);
  const {win, doc} = page;
  try {
    await Promise.resolve();
    const polls = [];
    win.setInterval = (callback, interval) => { polls.push({callback,interval}); return polls.length; };
    let dayReads = 0;
    const day = {date:"2026-12-03",today:"2026-12-03",state:"ready",zone:"CST",rows:[],species:{}};
    win.fetch = async url => {
      if (url.pathname.endsWith("/day")) dayReads++;
      return {ok:true,status:200,headers:{get:()=>null},json:async()=>url.pathname.endsWith("/day")?day:{entries:[]}};
    };
    await win.startStationFeedForTest();
    assert.equal(polls.length, 1);
    assert.equal(polls[0].interval, 15000);
    assert.equal(settingsWatchers, 1);
    assert.equal(dayReads, 0, "no activity is fetched for an unconfirmed default input");
    await polls[0].callback();
    assert.equal(dayReads, 0);
    assert.match(doc.getElementById("sample-label").textContent, /Microphone list unavailable · retrying/);
    await polls[0].callback();
    assert.equal(dayReads, 1);
    assert.equal(doc.getElementById("sample-label").textContent, "Live");
    assert.match(doc.getElementById("date-label").textContent, /December 3, 2026/);
    assert.equal(polls.length, 1, "recovery does not add polling loops");
  } finally { page.close(); }
});

test("the game nav starts the first call during the click and stays available in embedded mode", async () => {
  const page = openPage(true, null, "", null, {embedded:true,microphone:"primary"});
  const {win, doc} = page;
  try {
    assert.equal(doc.querySelectorAll(".booper-bird").length, 0);
    let insideClick = false, startedDuringClick = false;
    win.HTMLMediaElement.prototype.play = function () {
      if (this.id === "booper-call") startedDuringClick = insideClick;
      this.playedForTest = true;
      return Promise.resolve();
    };
    insideClick = true;
    doc.getElementById("booper-nav").click();
    insideClick = false;
    assert.equal(startedDuringClick, true);
    assert.equal(win.location.hash, "#booper");
    assert.equal(doc.title, "Who’s Calling? · Bird Atlas");
    assert.equal(doc.querySelectorAll(".booper-bird").length, 4);
    win.applyStationMode({embedded:true,microphone:"primary"});
    assert.equal(win.location.hash, "#booper");
    assert.equal(doc.documentElement.classList.contains("booper-open"), true);
    await Promise.resolve();
  } finally { page.close(); }
});

test("direct game links do not wait for the settings API and explain an autoplay block", async () => {
  const page = openPage(true, null, "#booper", null, {embedded:true,microphone:"primary"});
  const {win, doc} = page;
  try {
    assert.equal(doc.querySelectorAll(".booper-bird").length, 4);
    assert.equal(doc.getElementById("booper-call").playedForTest, true);
    win.HTMLMediaElement.prototype.play = () => Promise.reject(Object.assign(new Error("User gesture needed"), {name:"NotAllowedError"}));
    doc.getElementById("calling-listen").click();
    await new Promise(resolve => setImmediate(resolve));
    assert.match(doc.querySelector(".booper-message").textContent, /Select Play call again to start the call/);
    assert.equal(doc.getElementById("calling-listen").textContent, "Play call again");
    assert.equal(doc.querySelectorAll(".booper-bird").length, 4);
  } finally { page.close(); }
});

test("invalid saved preferences are ignored and changes in another tab update both views", () => {
  for (const saved of ["broken", "{}", "null"]) {
    const page = openPage(false, saved);
    assert.equal(page.doc.querySelectorAll('.bird-star[aria-pressed="true"]').length, 0);
    page.close();
  }
  const page = openPage();
  try {
    page.win.localStorage.setItem("bird-atlas-starred", '["Cardinalis cardinalis"]');
    page.win.dispatchEvent(new page.win.StorageEvent("storage", {key: "bird-atlas-starred"}));
    assert.equal(page.doc.querySelector('[data-star="norcar"]').getAttribute("aria-pressed"), "true");
  } finally { page.close(); }
});

test("only first-ever or starred detections alert; latest wins; historical days stay quiet", async () => {
  const page = openPage(true);
  const {win, doc} = page;
  try {
    const today = "2026-12-03";
    const robin = "Turdus migratorius", cardinal = "Cardinalis cardinalis";
    const rows = [[54000, robin, today, 2, true, .9], [36000, robin, today, 1, true, .9], [50000, cardinal, today, 3, true, .9]];
    const data = {date: today, today, rows, species: {[robin]: ["American Robin", "amerob"], [cardinal]: ["Northern Cardinal", "norcar"]}};
    win.rememberSpecies(data);
    win.evaluateForTest('observations.date = "2026-12-03"; observations.stations.station = ' + JSON.stringify(rows));
    win.evaluateForTest('stationToday = "2026-12-03"; dayState = "Live station";');
    win.render("station", null, false, null, true);
    win.stationQuery = async () => ({entries: [[robin, {first: [today, 36000]}], [cardinal, {first: ["2026-11-01", 50000]}]]});
    await win.updateStationAlert(data);
    assert.match(doc.getElementById("latest-alert").textContent, /First detection: American Robin · 10:00 AM/);
    win.evaluateForTest('starredBirds.add("Cardinalis cardinalis")');
    win.renderStationAlert();
    assert.match(doc.getElementById("latest-alert").textContent, /★ Northern Cardinal/);
    win.setView("station", 9);
    doc.getElementById("latest-alert").click();
    assert.equal(win.location.hash, "#station/day");
    assert.equal(doc.getElementById("record-name").textContent, "Northern Cardinal");
    assert.match(doc.getElementById("log-status").textContent, /Northern Cardinal/);
    assert.equal(doc.querySelectorAll('#plots .bar[aria-pressed="true"]').length, 1);
    win.evaluateForTest('starredBirds.clear()');
    win.stationQuery = async () => ({entries: [[robin, {first: ["2026-11-01", 36000]}], [cardinal, {first: ["2026-11-01", 50000]}]]});
    win.invalidateMicrophoneView();
    await win.updateStationAlert(data);
    assert.equal(doc.getElementById("latest-alert").hidden, true);
    await win.updateStationAlert({...data, date: "2026-12-02"});
    assert.equal(doc.getElementById("latest-alert").hidden, true);
  } finally { page.close(); }
});


test("Register search sits above its card and intersects names, date ranges and stars without changing sort", () => {
  const page = openPage(false, '["Cardinalis cardinalis"]');
  const {win, doc} = page;
  try {
    const form = doc.getElementById("register-search-form"), field = doc.getElementById("register-search");
    assert.equal(form.hidden, true);
    assert(doc.getElementById("date-label").compareDocumentPosition(form) & win.Node.DOCUMENT_POSITION_FOLLOWING);
    assert(form.compareDocumentPosition(doc.getElementById("register")) & win.Node.DOCUMENT_POSITION_FOLLOWING);
    win.setView("chicago", null, true);
    assert.equal(form.hidden, false);
    const sort = doc.getElementById("register-sort");
    sort.value = "name"; sort.dispatchEvent(new win.Event("change"));
    const visible = () => Array.from(doc.querySelectorAll(".species-entry:not([hidden])"), item => item.dataset.species);
    const search = query => { field.value = query; field.dispatchEvent(new win.Event("input", {bubbles:true})); };
    const before = {hash:win.location.hash, date:doc.getElementById("date-label").textContent};
    search("  CARDINALIS cardinalis ");
    assert.deepEqual(visible(), ["norcar"]);
    assert.equal(doc.getElementById("register-count").textContent, "1 species");
    assert.equal(win.location.hash, before.hash);
    assert.equal(doc.getElementById("date-label").textContent, before.date);
    assert.equal(sort.value, "name");
    search("American Robin"); assert.deepEqual(visible(), ["amerob"]);
    search("no such bird"); assert.deepEqual(visible(), []);
    assert.match(doc.getElementById("empty-register").textContent, /No recorded birds match/);
    search(""); assert.equal(visible().length, 10);
    search("Robin");
    doc.getElementById("register-from").value = "2026-05-20";
    doc.getElementById("register-to").value = "2026-05-20";
    doc.getElementById("register-period").value = "custom";
    doc.getElementById("register-period").dispatchEvent(new win.Event("change"));
    assert.deepEqual(visible(), ["amerob"]);
    assert.equal(field.value, "Robin");
    assert.equal(sort.value, "most");
    sort.value = "starred"; sort.dispatchEvent(new win.Event("change"));
    assert.deepEqual(visible(), []);
    assert.match(doc.getElementById("empty-register").textContent, /No starred birds match/);
    search("Northern Cardinal"); assert.deepEqual(visible(), ["norcar"]);
    assert.equal(doc.getElementById("register-from").value, "2026-05-20");
    assert.equal(doc.getElementById("register-to").value, "2026-05-20");
    assert.equal(sort.value, "starred");
    const submitted = new win.Event("submit", {bubbles:true, cancelable:true});
    form.dispatchEvent(submitted); assert.equal(submitted.defaultPrevented, true);
    assert.equal(win.location.hash.includes("q="), false);
    win.setView("chicago", null);
    assert.equal(form.hidden, true);
  } finally { page.close(); }
});

test("connected Register search filters only the already loaded rows without an API call", async () => {
  const page = openPage(true);
  const {win, doc} = page;
  try {
    await Promise.resolve();
    win.rememberSpecies({species:{"Turdus migratorius":["American Robin","amerob"],"Cardinalis cardinalis":["Northern Cardinal","norcar"]}});
    win.evaluateForTest('station="station"; registerOpen=true;');
    const bird = {count:2,first:["2026-12-03",100],last:["2026-12-03",200],maxConfidence:.9,recorded:0,calls:[]};
    win.drawRegister({entries:[["Turdus migratorius",bird],["Cardinalis cardinalis",bird]],total:4});
    let calls = 0;
    win.fetch = () => { calls++; throw Error("Unexpected network request"); };
    const field = doc.getElementById("register-search");
    field.value = "Turdus"; field.dispatchEvent(new win.Event("input"));
    assert.equal(calls, 0);
    assert.deepEqual(Array.from(doc.querySelectorAll(".species-entry:not([hidden])"), item => item.dataset.species), ["Turdus migratorius"]);
    assert.equal(doc.getElementById("register-count").textContent, "1 species");
  } finally { page.close(); }
});

test("Activity and Register headers close the game even when the underlying view is unchanged", async () => {
  for (const startRegister of [false, true]) for (const target of ["activity-nav", "register-nav"]) {
    const page = openPage();
    const {win, doc} = page;
    try {
      win.setView("chicago", null, startRegister);
      let closed = 0;
      win.addEventListener("bird-atlas-game-closed", () => closed++);
      doc.getElementById("booper-nav").click();
      await Promise.resolve();
      assert.equal(doc.documentElement.classList.contains("booper-open"), true);
      doc.getElementById(target).click();
      assert.equal(doc.documentElement.classList.contains("booper-open"), false);
      assert.equal(doc.getElementById("booper-call").hasAttribute("src"), false);
      assert.equal(doc.getElementById("booper-call").playedForTest, false);
      assert.equal(closed, 1);
      const register = target === "register-nav";
      assert.equal(win.location.hash, "#chicago/" + (register ? "register" : "day"));
      assert.equal(doc.title, (register ? "Register" : "Activity") + " · Bird Atlas");
      assert.equal(doc.getElementById("register-search-form").hidden, !register);
    } finally { page.close(); }
  }
  const cold = openPage(true, null, "#booper");
  try {
    await Promise.resolve();
    cold.doc.getElementById("activity-nav").click();
    assert.equal(cold.win.location.hash, "#station/day");
    assert.equal(cold.doc.documentElement.classList.contains("booper-open"), false);
  } finally { cold.close(); }
});

test("game controls retain Back, Play call again, Next order and consistent replay/error language", async () => {
  const page = openPage();
  const {win, doc} = page;
  try {
    assert.deepEqual(Array.from(doc.querySelectorAll(".calling-controls button"), button => button.id),
      ["calling-exit", "calling-listen", "calling-next"]);
    doc.getElementById("booper-nav").click(); await Promise.resolve();
    const listen = doc.getElementById("calling-listen");
    assert.equal(listen.textContent, "Play call again");
    win.HTMLMediaElement.prototype.play = () => Promise.reject(Object.assign(new Error("unavailable"), {name:"NotSupportedError"}));
    listen.click(); await new Promise(resolve => setImmediate(resolve));
    assert.equal(listen.textContent, "Play call again");
    assert.match(doc.querySelector(".booper-message").textContent, /Select Play call again to retry/);
    doc.getElementById("booper-call").dispatchEvent(new win.Event("error"));
    assert.equal(listen.textContent, "Play call again");
    assert.match(doc.querySelector(".booper-message").textContent, /Select Play call again to retry/);
  } finally { page.close(); }
});
