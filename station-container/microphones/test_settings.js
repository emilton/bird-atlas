const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const {JSDOM} = require("jsdom");
const activity = path.join(__dirname, "../../activity-mockup");
const read = name => fs.readFileSync(name, "utf8");
const flush = async () => { for (let i = 0; i < 3; i++) await new Promise(setImmediate); };

async function settings({persistMic = true, failDetector = false, monitorDelay = false, hash = ""} = {}) {
  const html = read(activity + "/settings.html").replace('data-device="preview"', 'data-device="connected"')
    .replace('<!--microphone-settings-->', read(__dirname + "/settings.html"))
    .replace('<!--phone-alert-settings-->', read(__dirname + "/push-settings.html").replaceAll("__PUBLIC_ORIGIN__", "https://station.example"));
  const dom = new JSDOM(html, {url:"https://station.example/atlas/settings.html" + hash, runScripts:"outside-only", pretendToBeVisual:true});
  const win = dom.window, doc = win.document, calls = [];
  const state = {mode:{embedded:false, microphone:"primary"}, mic:{name:"Garden", enabled:true},
    profile:{window_s:3, overlap_s:.75, threshold:.6, species_thresholds:{}}, failDetector, checks:0};
  win.setInterval = () => 0;
  win.AbortSignal = AbortSignal;
  win.matchMedia = () => ({matches:true});
  Object.defineProperty(win, "isSecureContext", {value:true});
  win.PushManager = function() {};
  win.Notification = {permission:"default"};
  const subscription = {toJSON:() => ({endpoint:"https://web.push.apple.com/test"}), unsubscribe:async()=>{ calls.push(["cancel subscription"]); }};
  const registration = {pushManager:{getSubscription:async()=>null, subscribe:options=>{
    calls.push(["prompt", options.userVisibleOnly]); return Promise.resolve(subscription);
  }}};
  Object.defineProperty(win.navigator, "serviceWorker", {value:{register:async()=>{}, ready:Promise.resolve(registration)}});
  const response = (value, ok = true, status = 200, etag = "saved-a") => ({ok, status, json:async()=>JSON.parse(JSON.stringify(value)), headers:{get:key=>key==="ETag"?etag:null}});
  win.fetch = async (url, options = {}) => {
    const body = options.body && JSON.parse(options.body);
    calls.push([url, options.method || "GET", body]);
    if (url.endsWith("?station-mode=1")) return response(state.mode);
    if (url === "/api/microphones/settings" && body?.id === "station-mode") { state.mode = body.mode; return response(state.mode); }
    if (url === "/api/microphones/settings" && body) {
      if (persistMic) state.mic = {name:body.name, enabled:body.enabled};
      return response({saved:true});
    }
    if (url === "/api/microphones/settings") return response([{id:"primary", ...state.mic, saved:{...state.mic}, connected:true, detail:"Camera audio", restricted:false}]);
    if (url === "/api/microphones/stations") return response([{id:"primary", ...state.mic, running:monitorDelay && state.checks++ === 0 ? !state.mic.enabled : state.mic.enabled}]);
    if (url === "/api/detector/history") return response([]);
    if (url === "/api/detector" && body) {
      if (state.failDetector) return response({error:"Could not save bird detection settings."}, false, 503);
      state.profile = body; return response(state.profile, true, 200, "saved-b");
    }
    if (url === "/api/detector") return response(state.profile);
    if (url === "/api/push/config") return response({stars:[], publicKey:Buffer.alloc(65).toString("base64url")});
    if (url === "/api/push/subscribe") return response({token:"t".repeat(43), subscribed:true});
    if (url === "/api/push/status") return response({subscribed:false});
    throw Error("Unexpected request " + url);
  };
  doc.getElementById("catalog").textContent = '[["Cardinalis cardinalis","Northern Cardinal"]]';
  const evaluate = text => vm.runInContext(text, dom.getInternalVMContext());
  evaluate(read(activity + "/station-mode.js").replace("/*STATION_MODE_OPTIONS*/", '{"hub":true}'));
  evaluate([...doc.scripts].find(script => !script.type).textContent);
  evaluate(read(__dirname + "/settings.js"));
  evaluate(read(activity + "/station-mode-settings.js"));
  evaluate(read(__dirname + "/push.js").replaceAll("__PUBLIC_ORIGIN__", "https://station.example"));
  await flush();
  const set = (id, value) => { const el = doc.getElementById(id); if (el.type === "checkbox") el.checked = value; else el.value = value; el.dispatchEvent(new win.Event("change")); };
  const save = () => doc.getElementById("profile").onsubmit({preventDefault(){}});
  return {win, doc, state, calls, set, save, close:()=>win.close()};
}

test("Settings has one final Save changes action and stages mode, playback, microphone and alerts", async () => {
  const page = await settings();
  const {win, doc, state, calls, set} = page;
  try {
    assert.equal(doc.title, "Settings · Bird Atlas");
    assert.equal(doc.querySelectorAll("form").length, 2, "profile and password dialog must not contain nested forms");
    assert.deepEqual(Array.from(doc.querySelectorAll("#profile button[type=submit]"), el=>el.textContent), ["Save changes"]);
    const sections = Array.from(doc.querySelectorAll("#profile .card"), el=>el.id || el.getAttribute("aria-labelledby"));
    assert.deepEqual(sections.slice(0,4), ["station-mode-settings","audio-settings","microphone-settings","push-settings"]);
    for (const phrase of ["Each monitored input", "Alerts open the saved recording", "Confidence and overlap apply", "Used when the next", "next monitoring session"])
      assert.equal(doc.documentElement.textContent.includes(phrase), false, phrase);
    set("settings-playback", "original");
    set("embedded-mode", true);
    const mic = doc.querySelector(".mic-row input[type=text]"); mic.value = "Renamed garden";
    doc.querySelector(".mic-row input[type=checkbox]").checked = false;
    set("global", ".8"); set("push-enabled", true);
    assert.equal(calls.some(([,method])=>method==="POST"), false);
    assert.equal(win.localStorage.getItem("bird-atlas-playback"), null);
    const pending = page.save();
    assert.equal(calls.at(-1)[0], "prompt", "notification permission starts synchronously in the Save changes gesture");
    await pending; await flush();
    assert.equal(state.mode.embedded, true);
    assert.deepEqual(state.mic, {name:"Renamed garden",enabled:false});
    assert.equal(state.profile.threshold, .8);
    assert.equal(win.localStorage.getItem("bird-atlas-playback"), "original");
    assert.equal(win.localStorage.getItem("bird-atlas-push-token"), "t".repeat(43));
    assert.equal(doc.getElementById("status").textContent, "Changes saved.");
    assert.equal(doc.getElementById("push-enable").hidden, true);
    assert.equal(doc.getElementById("push-disable").hidden, true);
    assert.ok(calls.filter(([,method])=>method==="POST").some(([url])=>url==="/api/push/subscribe"));
  } finally { page.close(); }
});

test("a partial save is explicit and retry saves only the sections still changed", async () => {
  const page = await settings({failDetector:true});
  const {doc, calls, state} = page;
  try {
    doc.querySelector(".mic-row input[type=text]").value = "Renamed garden";
    page.set("global", ".8");
    await page.save(); await flush();
    assert.match(doc.getElementById("status").textContent, /Some changes were saved/);
    assert.equal(state.mic.name, "Renamed garden"); assert.equal(state.profile.threshold, .6);
    assert.equal(calls.filter(([url,method])=>url==="/api/microphones/settings" && method==="POST").length, 1);
    state.failDetector = false;
    await page.save(); await flush();
    assert.equal(state.profile.threshold, .8);
    assert.equal(calls.filter(([url,method])=>url==="/api/microphones/settings" && method==="POST").length, 1);
    assert.equal(doc.getElementById("status").textContent, "Changes saved.");
  } finally { page.close(); }
});

test("a successful microphone POST with stale read-back is not reported as saved", async () => {
  const page = await settings({persistMic:false});
  try {
    page.doc.querySelector(".mic-row input[type=text]").value = "Renamed garden";
    await page.save();
    assert.match(page.doc.getElementById("status").textContent, /did not confirm the microphone settings/);
    assert.doesNotMatch(page.doc.getElementById("status").textContent, /^Changes saved/);
  } finally { page.close(); }
});


test("Save changes includes a valid pending bird without a second save", async () => {
  const page = await settings();
  try {
    page.doc.getElementById("search").value = "Northern Cardinal";
    await page.save();
    assert.equal(page.state.profile.species_thresholds["Cardinalis cardinalis"], .6);
    assert.equal(page.doc.getElementById("status").textContent, "Changes saved.");
    assert.equal(page.calls.filter(([url,method])=>url==="/api/detector" && method==="POST").length, 1);
  } finally { page.close(); }
});

test("imported profiles and legacy overlap links compare against the saved server profile", async () => {
  const imported = {window_s:3, overlap_s:1.5, threshold:.8, species_thresholds:{"Cardinalis cardinalis":.4}};
  for (const hash of ["#profile=" + encodeURIComponent(JSON.stringify(imported)), "?overlap=1.5"]) {
    const page = await settings({hash});
    try {
      assert.equal(page.doc.getElementById("overlap").valueAsNumber, 1.5);
      assert.equal(page.state.profile.overlap_s, .75);
      await page.save();
      assert.equal(page.state.profile.overlap_s, 1.5);
      assert.equal(page.calls.filter(([url,method])=>url==="/api/detector" && method==="POST").length, 1);
      assert.equal(page.doc.getElementById("status").textContent, "Changes saved.");
    } finally { page.close(); }
  }
});
