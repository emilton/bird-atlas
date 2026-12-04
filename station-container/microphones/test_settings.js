const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const {JSDOM} = require("jsdom");
const activity = path.join(__dirname, "../../activity-mockup");
const read = name => fs.readFileSync(name, "utf8");
const flush = async () => { for (let i = 0; i < 3; i++) await new Promise(setImmediate); };

async function settings({persistMic = true, failDetector = false, monitorDelay = false, hash = "", inputs, intercept, initialProfile, initialMode, catalog} = {}) {
  const html = read(activity + "/settings.html").replace('data-device="preview"', 'data-device="connected"')
    .replace('<!--microphone-settings-->', read(__dirname + "/settings.html"))
    .replace('<!--phone-alert-settings-->', read(__dirname + "/push-settings.html").replaceAll("__PUBLIC_ORIGIN__", "https://station.example"));
  const dom = new JSDOM(html, {url:"https://station.example/atlas/settings.html" + hash, runScripts:"outside-only", pretendToBeVisual:true});
  const win = dom.window, doc = win.document, calls = [];
  const state = {mode:initialMode || {embedded:false, microphone:"primary"}, mic:{name:"Garden", enabled:true},
    profile:initialProfile || {window_s:3, overlap_s:.75, threshold:.6, species_thresholds:{}}, failDetector, checks:0,
    inputs:inputs && JSON.parse(JSON.stringify(inputs))};
  win.setInterval = () => 0;
  win.AbortSignal = AbortSignal;
  win.TextEncoder = TextEncoder;
  win.TextDecoder = TextDecoder;
  win.matchMedia = () => ({matches:true});
  Object.defineProperty(win, "isSecureContext", {value:true});
  win.PushManager = function() {};
  win.Notification = {permission:"default"};
  const subscription = {toJSON:() => ({endpoint:"https://web.push.apple.com/test"}), unsubscribe:async()=>{ calls.push(["cancel subscription"]); }};
  const registration = {pushManager:{getSubscription:async()=>null, subscribe:options=>{
    calls.push(["prompt", options.userVisibleOnly]); return Promise.resolve(subscription);
  }}};
  Object.defineProperty(win.navigator, "serviceWorker", {value:{register:async()=>{}, ready:Promise.resolve(registration)}});
  const response = (value, ok = true, status = 200, etag = "saved-a") => ({ok, status,
    json:async()=>JSON.parse(JSON.stringify(value)), text:async()=>JSON.stringify(value), headers:{get:key=>key==="ETag"?etag:null}});
  win.fetch = async (url, options = {}) => {
    const body = options.body && JSON.parse(options.body);
    calls.push([url, options.method || "GET", body]);
    const intercepted = await intercept?.(url, options, state, response);
    if (intercepted) return intercepted;
    if (url.endsWith("?station-mode=1")) return response(state.mode);
    if (url === "/api/microphones/settings" && body?.id === "station-mode") { state.mode = body.mode; return response(state.mode); }
    if (url === "/api/microphones/settings" && body) {
      if (state.inputs) {
        const input = state.inputs.find(input => input.id === body.id);
        Object.assign(input, {name:body.name, enabled:body.enabled, saved:{name:body.name, enabled:body.enabled}});
        return response({saved:true});
      }
      if (persistMic) state.mic = {name:body.name, enabled:body.enabled};
      return response({saved:true});
    }
    if (url === "/api/microphones/settings") return response(state.inputs || [{id:"primary", ...state.mic, saved:{...state.mic}, connected:true, detail:"Camera audio", restricted:false}]);
    if (url === "/api/microphones/stations" && state.inputs) return response(state.inputs.map(input => ({...input,running:input.enabled})));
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
  doc.getElementById("catalog").textContent = JSON.stringify(catalog || [["Cardinalis cardinalis","Northern Cardinal"]]);
  const evaluate = text => vm.runInContext(text, dom.getInternalVMContext());
  evaluate(read(activity + "/station-mode.js").replace("/*STATION_MODE_OPTIONS*/", '{"hub":true}'));
  evaluate([...doc.scripts].find(script => !script.type).textContent);
  evaluate(read(__dirname + "/settings.js"));
  evaluate(read(activity + "/station-mode-settings.js"));
  evaluate(read(__dirname + "/push.js").replaceAll("__PUBLIC_ORIGIN__", "https://station.example"));
  await flush();
  const set = (id, value) => { const el = doc.getElementById(id); if (el.type === "checkbox") el.checked = value; else el.value = value; el.dispatchEvent(new win.Event("change")); };
  const save = () => doc.getElementById("profile").onsubmit({preventDefault(){}});
  const clickSave = async () => { doc.getElementById("save").click(); await flush(); };
  return {win, doc, state, calls, set, save, clickSave, close:()=>win.close()};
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

test("a real Save click can configure the later of two identical unconfigured microphones", async () => {
  const ids = ["a123456789abcdef", "b123456789abcdef"];
  const inputs = [{id:"primary",name:"Garden",enabled:true,saved:{name:"Garden",enabled:true},connected:true},
    ...ids.map(id => ({id,name:"USB microphone",enabled:false,saved:null,connected:true}))];
  const page = await settings({inputs});
  try {
    const checkbox = page.doc.querySelector('[data-microphone="' + ids[1] + '"] input[type=checkbox]');
    checkbox.checked = true;
    await page.clickSave();
    assert.equal(page.state.inputs[1].saved, null, "An untouched discovered input must remain unconfigured");
    assert.deepEqual(page.state.inputs[2].saved, {name:"USB microphone",enabled:true});
    assert.equal(page.doc.getElementById("status").textContent, "Changes saved.");
  } finally { page.close(); }
});

test("Save still rejects names duplicated by two microphones being configured", async () => {
  const inputs = ["a123456789abcdef", "b123456789abcdef"].map(id =>
    ({id,name:"USB microphone",enabled:false,saved:null,connected:true}));
  const page = await settings({inputs});
  try {
    for (const checkbox of page.doc.querySelectorAll('.mic-row input[type=checkbox]')) checkbox.checked = true;
    await page.clickSave();
    assert.match(page.doc.getElementById("status").textContent, /distinct name/);
    assert.equal(page.calls.some(([,method])=>method==="POST"), false);
  } finally { page.close(); }
});

test("an existing bird confidence slider saves through a real submit with all other cutoffs preserved", async () => {
  const catalog = [["Bubo virginianus","Great Horned Owl"],["Columba livia","Rock Pigeon"]];
  const initialProfile = {window_s:3,overlap_s:1.5,threshold:.85,species_thresholds:{"Bubo virginianus":.5,"Columba livia":1}};
  const page = await settings({catalog,initialProfile});
  let saved;
  try {
    const input = page.doc.getElementById("cutoff-" + encodeURIComponent("Bubo virginianus"));
    input.value = ".62";
    input.dispatchEvent(new page.win.Event("input", {bubbles:true}));
    await page.clickSave();
    assert.equal(page.doc.getElementById("status").textContent, "Changes saved.");
    assert.deepEqual(page.state.profile, {...initialProfile,species_thresholds:{"Bubo virginianus":.62,"Columba livia":1}});
    saved = JSON.parse(JSON.stringify(page.state.profile));
    assert.equal(page.calls.filter(([url,method])=>url==="/api/detector" && method==="POST").length, 1);
  } finally { page.close(); }
  const reopened = await settings({catalog,initialProfile:saved});
  try {
    assert.equal(reopened.doc.getElementById("cutoff-" + encodeURIComponent("Bubo virginianus")).valueAsNumber,.62);
    assert.equal(reopened.doc.getElementById("cutoff-" + encodeURIComponent("Columba livia")).valueAsNumber,1);
  } finally { reopened.close(); }
});

test("an old valid profile response cannot falsely confirm a bird confidence save", async () => {
  const page = await settings({catalog:[["Bubo virginianus","Great Horned Owl"]],
    initialProfile:{window_s:3,overlap_s:1.5,threshold:.85,species_thresholds:{"Bubo virginianus":.5}},
    intercept:(url,options,state,response) => url==="/api/detector" && options.method==="POST" ? response(state.profile) : undefined});
  try {
    const input = page.doc.getElementById("cutoff-" + encodeURIComponent("Bubo virginianus"));
    input.value = ".62";
    await page.clickSave();
    assert.match(page.doc.getElementById("status").textContent, /did not confirm the requested bird confidence/);
    assert.doesNotMatch(page.doc.getElementById("status").textContent, /^Changes saved/);
    assert.equal(input.valueAsNumber,.62,"Keep the requested cutoff available for retry");
    assert.equal(page.state.profile.species_thresholds["Bubo virginianus"],.5);
  } finally { page.close(); }
});

test("bird confidence changes survive password retry and only persist after authentication", async () => {
  const password = "fixture station password", expected = Buffer.from(password).toString("base64");
  const page = await settings({intercept:(url,options,state,response) => {
    if (url==="/api/detector" && options.method==="POST" && options.headers.get("X-Bird-Atlas-Password")!==expected)
      return response({error:"The settings password is required."},false,401);
  }});
  try {
    const dialog = page.doc.getElementById("password-dialog");
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = value => { dialog.returnValue=value; dialog.open=false; dialog.dispatchEvent(new page.win.Event("close")); };
    page.set("global",".82");
    await page.clickSave();
    assert(dialog.open); assert.equal(page.state.profile.threshold,.6);
    page.doc.getElementById("settings-password").value="incorrect fixture password";
    dialog.close("save"); await flush();
    assert(dialog.open); assert.match(page.doc.getElementById("password-error").textContent,/Incorrect password/);
    assert.equal(page.doc.getElementById("global").valueAsNumber,.82);
    page.doc.getElementById("settings-password").value=password;
    dialog.close("save"); await flush();
    assert.equal(page.state.profile.threshold,.82);
    assert.equal(page.doc.getElementById("status").textContent,"Changes saved.");
    assert.equal(page.doc.getElementById("settings-password").value,"");
  } finally { page.close(); }
});

test("a failed profile load never saves server defaults when another section changes", async () => {
  const page = await settings({intercept:(url,options,state,response) => {
    if (url==="/api/detector" && !options.method) return response({error:"Unavailable"},false,503);
  }});
  try {
    assert.equal(page.doc.getElementById("global").disabled,true);
    page.set("settings-playback","original");
    await page.clickSave();
    assert.equal(page.win.localStorage.getItem("bird-atlas-playback"),"original");
    assert.equal(page.calls.filter(([url,method])=>url==="/api/detector" && method==="POST").length,0);
  } finally { page.close(); }
});

test("public compressed-profile revisions allow consecutive bird saves while stale hashes still conflict", async () => {
  const catalog = [["Bubo virginianus","Great Horned Owl"],["Columba livia","Rock Pigeon"]];
  const original = {window_s:3,overlap_s:1.5,threshold:.85,species_thresholds:{"Bubo virginianus":.5,"Columba livia":1}};
  const tagA = '"' + "a".repeat(64) + '"', tagB = '"' + "b".repeat(64) + '"', tagC = '"' + "c".repeat(64) + '"';
  let serverTag = tagA;
  const sent = [];
  const page = await settings({catalog,initialProfile:original,intercept:(url,options,state,response) => {
    if (url!=="/api/detector") return;
    if (!options.method) return response(state.profile,true,200,"W/" + serverTag);
    sent.push(options.headers.get("If-Match"));
    if (options.headers.get("If-Match")!==serverTag)
      return response({error:"The profile changed in another window. Reload before saving."},false,412);
    state.profile=JSON.parse(options.body);
    serverTag=tagB;
    return response(state.profile,true,200,"W/" + serverTag);
  }});
  try {
    const slider = () => page.doc.getElementById("cutoff-" + encodeURIComponent("Bubo virginianus"));
    slider().value=".62"; await page.clickSave();
    assert.equal(page.doc.getElementById("status").textContent,"Changes saved.");
    assert.equal(page.state.profile.species_thresholds["Bubo virginianus"],.62);
    slider().value=".73"; await page.clickSave();
    assert.equal(page.doc.getElementById("status").textContent,"Changes saved.");
    assert.deepEqual(sent,[tagA,tagB],"Both GET and POST weak validators retain their exact canonical hash");
    assert.equal(page.state.profile.species_thresholds["Columba livia"],1);
    assert.equal(page.state.profile.threshold,.85);
    serverTag=tagC; // A separate browser changed the profile after this page loaded.
    slider().value=".81"; await page.clickSave();
    assert.match(page.doc.getElementById("status").textContent,/profile changed in another window/);
    assert.equal(page.state.profile.species_thresholds["Bubo virginianus"],.73);
    assert.equal(slider().valueAsNumber,.81,"A conflict keeps the unsaved slider draft");
    assert.equal(sent.at(-1),tagB,"A real conflict must not strip or retry away the old revision");
  } finally { page.close(); }
});

test("an explicitly browsing-paused microphone confirms Save immediately and explains unavailable live audio", async () => {
  const page = await settings({initialMode:{embedded:true,microphone:"primary"},
    intercept:async (url, options, state, response) => url === "/api/microphones/stations" ?
      response([{id:"primary", ...state.mic, running:false, browsing_paused:true}]) : null});
  try {
    let button = page.doc.querySelector(".mic-row button");
    assert.equal(button.disabled, true);
    assert.match(page.doc.getElementById(button.getAttribute("aria-describedby")).textContent, /Live feed is unavailable while browsing in Embedded mode/);
    page.doc.querySelector(".mic-row input[type=text]").value = "Garden microphone";
    await page.save(); await flush();
    assert.equal(page.state.mic.name, "Garden microphone");
    assert.equal(page.calls.filter(([url])=>url==="/api/microphones/stations").length, 1);
    assert.equal(page.doc.getElementById("status").textContent, "Changes saved.");
    page.win.birdAtlasMode.read = () => ({embedded:false,microphone:"primary"});
    page.win.birdAtlasModeDraft = () => ({embedded:false,microphone:"primary"});
    page.win.dispatchEvent(new page.win.CustomEvent("bird-atlas-mode",{detail:{embedded:false,microphone:"primary"}}));
    button = page.doc.querySelector(".mic-row button");
    assert.equal(button.disabled, false);
  } finally { page.close(); }
});

test("a recorder failure without explicit browsing pause retains the monitoring warning", async () => {
  const page = await settings({intercept:async (url, options, state, response) =>
    url === "/api/microphones/stations" ? response([{id:"primary", ...state.mic,running:false,browsing_paused:false}]) : null});
  try {
    page.win.setTimeout = callback => { queueMicrotask(callback); return 0; };
    page.doc.querySelector(".mic-row input[type=text]").value = "Garden microphone";
    await page.save(); await flush();
    assert.equal(page.calls.filter(([url])=>url==="/api/microphones/stations").length, 12);
    assert.match(page.doc.getElementById("status").textContent, /Monitoring is still updating/);
  } finally { page.close(); }
});

test("an HTML 429 on microphone Save gives a retry message and preserves the saved configuration", async () => {
  let limited = true;
  const page = await settings({intercept:async (url, options) =>
    limited && url === "/api/microphones/settings" && options.method === "POST" ?
      new Response("<html><body>Too Many Requests</body></html>", {status:429, headers:{"Content-Type":"text/html"}}) : null});
  try {
    page.doc.querySelector(".mic-row input[type=text]").value = "Garden microphone";
    await page.save(); await flush();
    assert.match(page.doc.getElementById("status").textContent, /Too many station requests.*try again/);
    assert.doesNotMatch(page.doc.getElementById("status").textContent, /pattern|SyntaxError|JSON|Unexpected token/);
    assert.equal(page.state.mic.name, "Garden");
    assert.equal(page.state.profile.threshold, .6);
    limited = false;
    await page.save(); await flush();
    assert.equal(page.state.mic.name, "Garden microphone");
    assert.equal(page.doc.getElementById("status").textContent, "Changes saved.");
  } finally { page.close(); }
});

for (const [code, body, expected] of [
  [429,"<html>Too Many Requests</html>",/Too many station requests/],
  [503,"<html>Bad Gateway</html>",/temporarily unavailable/],
  [200,"<html>A proxy login page</html>",/unexpected response/],
  [200," ".repeat(65537),/unexpected response/]
]) test("microphone refresh handles a non-JSON HTTP " + code + " response without a Safari parser error (" + body.length + " bytes)", async () => {
  const page = await settings({intercept:async (url, options) => url === "/api/microphones/settings" && !options.body ?
    new Response(body,{status:code,headers:{"Content-Type":"text/html"}}) : null});
  try {
    assert.match(page.doc.getElementById("mic-status").textContent, expected);
    assert.doesNotMatch(page.doc.getElementById("mic-status").textContent, /pattern|SyntaxError|JSON|Unexpected token/);
    assert.equal(page.state.mic.name,"Garden");
    assert.equal(page.calls.some(([,method])=>method==="POST"),false);
  } finally { page.close(); }
});

for (const partial of [false,true]) test("canceling a bird confidence password prompt preserves the draft and describes " + (partial ? "a partial save" : "an unsaved change") + " once", async () => {
  const original = {window_s:3,overlap_s:1.5,threshold:.85,species_thresholds:{"Bubo virginianus":.8,"Columba livia":1}};
  const password = "fixture station password", expected = Buffer.from(password).toString("base64");
  const page = await settings({catalog:[["Bubo virginianus","Great Horned Owl"],["Columba livia","Rock Pigeon"]],initialProfile:original,
    intercept:(url,options,state,response) => url==="/api/detector" && options.method==="POST" && options.headers.get("X-Bird-Atlas-Password")!==expected
      ? response({error:"The settings password is required."},false,401) : null});
  try {
    const dialog = page.doc.getElementById("password-dialog");
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = value => { dialog.returnValue=value; dialog.open=false; dialog.dispatchEvent(new page.win.Event("close")); };
    const input = page.doc.getElementById("cutoff-" + encodeURIComponent("Bubo virginianus"));
    input.value = ".81";
    if (partial) page.set("embedded-mode",true);
    await page.clickSave();
    assert.equal(dialog.open,true);
    assert.deepEqual(page.state.profile,original);
    page.doc.getElementById("password-cancel").click(); await flush();
    assert.equal(page.doc.getElementById("status").textContent,
      (partial ? "Some changes were saved. " : "Changes were not saved. ") + "Settings password entry was canceled.");
    assert.equal(page.doc.getElementById("controls").disabled,false);
    assert.equal(input.valueAsNumber,.81);
    assert.deepEqual(page.state.profile,original);
    assert.equal(page.state.mode.embedded,partial);
    assert.equal(page.calls.filter(([url,method])=>url==="/api/detector" && method==="POST").length,1);
    await page.clickSave();
    assert.equal(dialog.open,true);
    page.doc.getElementById("settings-password").value=password;
    dialog.close("save"); await flush();
    assert.equal(page.doc.getElementById("status").textContent,"Changes saved.");
    assert.deepEqual(page.state.profile,{...original,species_thresholds:{"Bubo virginianus":.81,"Columba livia":1}});
    assert.equal(page.calls.filter(([url,method,body])=>url==="/api/microphones/settings" && method==="POST" && body.id==="station-mode").length,partial ? 1 : 0);
  } finally { page.close(); }
});

for (const [code,body,expected] of [
  [502,"<html>Bad Gateway</html>",/Could not save bird detection settings.*station connection/],
  [200,"<html>Bad Gateway</html>",/Some changes may have been saved.*did not confirm the requested bird confidence/],
  [200,"{\"window_s\":3,",/Some changes may have been saved.*did not confirm the requested bird confidence/]
]) test("bird confidence Save preserves the full draft after a non-JSON or malformed HTTP " + code + " response (" + body.length + " bytes)", async () => {
  const original = {window_s:3,overlap_s:1.5,threshold:.85,species_thresholds:{"Bubo virginianus":.8,"Columba livia":1}};
  let broken = true;
  const page = await settings({catalog:[["Bubo virginianus","Great Horned Owl"],["Columba livia","Rock Pigeon"]],initialProfile:original,
    intercept:(url,options) => broken && url==="/api/detector" && options.method==="POST"
      ? new Response(body,{status:code,headers:{"Content-Type":"text/html"}}) : null});
  try {
    const input = page.doc.getElementById("cutoff-" + encodeURIComponent("Bubo virginianus"));
    input.value=".81";
    await page.clickSave();
    assert.match(page.doc.getElementById("status").textContent,expected);
    assert.doesNotMatch(page.doc.getElementById("status").textContent,/SyntaxError|expected pattern|Unexpected token|JSON/);
    assert.equal(input.valueAsNumber,.81);
    assert.deepEqual(page.state.profile,original);
    const attempted = page.calls.find(([url,method])=>url==="/api/detector" && method==="POST")[2];
    assert.deepEqual(attempted,{...original,species_thresholds:{"Bubo virginianus":.81,"Columba livia":1}});
    broken=false;
    await page.clickSave();
    assert.equal(page.doc.getElementById("status").textContent,"Changes saved.");
    assert.deepEqual(page.state.profile,attempted);
  } finally { page.close(); }
});
