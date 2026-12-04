const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {test} = require("node:test");
const testOrigin = "https://station.example";
const pushScript = () => fs.readFileSync(__dirname + "/push.js", "utf8").replaceAll("__PUBLIC_ORIGIN__", testOrigin);

test("push worker displays notifications and opens the exact recording on the same origin", async () => {
  const events = {}, shown = [], navigated = [];
  const self = {location: {origin: "https://bird-atlas.example"}, addEventListener: (name, fn) => events[name] = fn,
    registration: {showNotification: async (...args) => shown.push(args)},
    clients: {matchAll: async () => [{url: "https://bird-atlas.example/atlas/settings.html", navigate: async url => {
      navigated.push(url); return {focus: async () => {}};
    }}]}};
  vm.runInNewContext(fs.readFileSync(__dirname + "/push-sw.js", "utf8"), {self, URL});
  let done;
  const waitUntil = promise => done = promise;
  const url = "/?mic=primary&date=2026-12-03&clip=42#station/day";
  events.push({data: {json: () => ({title: "★ Cardinal", url})}, waitUntil}); await done;
  assert.equal(shown[0][0], "★ Cardinal");
  events.notificationclick({notification: {close() {}, data: shown[0][1].data}, waitUntil}); await done;
  assert.equal(navigated[0], self.location.origin + url);
  events.notificationclick({notification: {close() {}, data: {url: "https://elsewhere.example"}}, waitUntil}); await done;
  assert.equal(navigated[1], self.location.origin + "/");
  events.push({data: {json() { throw Error("malformed"); }}, waitUntil}); await done;
  assert.equal(shown[1][0], "Bird Atlas");
});

test("enabling invokes the browser prompt from the tap and saves its authorized subscription", async () => {
  const elements = Object.fromEntries(["push-settings", "push-status", "push-enable", "push-disable", "push-test", "push-star-count"].map(name => [name, {}]));
  const memory = new Map([["bird-atlas-starred", '["Cardinalis cardinalis"]']]);
  const calls = [];
  const subscription = {toJSON: () => ({endpoint: "https://web.push.apple.com/test"})};
  const registration = {pushManager: {getSubscription: async () => null, subscribe: async options => {
    calls.push(["prompt", options.userVisibleOnly]); return subscription;
  }}};
  const window = {isSecureContext: true, PushManager: {}, Notification: {}, setInterval() {}, dispatchEvent() {},
    matchMedia: () => ({matches: true})};
  const fetch = async (url, options) => {
    calls.push([url, options?.body]);
    if (url.endsWith("config")) return {ok:true,json:async()=>({publicKey:Buffer.alloc(65).toString("base64url"),stars:null})};
    return {ok:true,json:async()=>({token:"t".repeat(43),subscribed:true})};
  };
  vm.runInNewContext(pushScript(), {
    window, fetch, URL, Uint8Array, Headers, atob, btoa, TextEncoder, Event, setTimeout, clearTimeout,
    Notification:{permission:"default"}, location:{origin:testOrigin},
    navigator:{userAgent:"iPhone",serviceWorker:{register:async()=>{},ready:Promise.resolve(registration)}},
    document:{hidden:false,getElementById:name=>elements[name],addEventListener(){}},
    localStorage:{getItem:key=>memory.get(key)||null,setItem:(key,value)=>memory.set(key,value),removeItem:key=>memory.delete(key)}
  });
  await new Promise(resolve=>setImmediate(resolve));
  const promise = elements["push-enable"].onclick();
  assert.equal(calls.at(-1)[0], "prompt", "permission prompt must be invoked synchronously from the tap");
  await promise;
  const body = JSON.parse(calls.find(([url])=>url.endsWith("subscribe"))[1]);
  assert.deepEqual(body.stars, ["Cardinalis cardinalis"]);
  assert.equal(memory.get("bird-atlas-push-token"), "t".repeat(43));
  assert.equal(elements["push-disable"].hidden, false);
});

test("recording links select the exact saved clip without auto-playing", () => {
  const script = fs.readFileSync(__dirname + "/../../station-lab/pi-kit/atlas-site/station-feed.js", "utf8");
  const fn = script.slice(script.indexOf("function openLinkedRecording"), script.indexOf("function renderStationAlert"));
  const rows = [[100,"bird","2026-12-03",41,true,.9],[101,"bird","2026-12-03",42,true,.95]];
  const selected = [];
  vm.runInNewContext("let recordingLinkHandled=false,limit=8;" + fn + ";openLinkedRecording(result)", {
    URL, location:{href:"https://bird-atlas.example/?clip=42"}, result:{rows},
    setView(){},filterLog(){},logRows:()=>rows,drawLog(){},selectRecording:row=>selected.push(row),$:()=>({})
  });
  assert.equal(selected[0][3], 42);
});

test("malformed alert configuration leaves loading state and can be retried", async () => {
  const ids = ["push-settings","push-status","push-enable","push-disable","push-test","push-star-count","push-retry"];
  const elements = Object.fromEntries(ids.map(id => [id, {}]));
  let malformed = true;
  const registration = {pushManager:{getSubscription:async()=>null}};
  const window = {isSecureContext:true,PushManager:{},Notification:{},setInterval(){},dispatchEvent(){},matchMedia:()=>({matches:true})};
  vm.runInNewContext(pushScript(), {
    window,URL,Uint8Array,Headers,atob,btoa,TextEncoder,Event,setTimeout,clearTimeout,Notification:{permission:"default"},
    location:{origin:testOrigin},
    navigator:{userAgent:"iPhone",serviceWorker:{register:async()=>{},ready:Promise.resolve(registration)}},
    document:{hidden:false,getElementById:id=>elements[id],addEventListener(){}},
    localStorage:{getItem:key=>key==="bird-atlas-starred"?'["Cardinalis cardinalis"]':null,setItem(){}},
    fetch:async()=>({ok:true,json:async()=>{if(malformed)throw new SyntaxError("The string did not match the expected pattern.");return {stars:["Cardinalis cardinalis"],publicKey:"key"};}})
  });
  await new Promise(setImmediate);
  assert.equal(elements["push-star-count"].textContent, "1 starred bird");
  assert.match(elements["push-status"].textContent, /could not be read/);
  assert.equal(elements["push-enable"].hidden, true);
  assert.equal(elements["push-retry"].hidden, false);
  malformed = false;
  elements["push-retry"].onclick();
  await new Promise(setImmediate);
  assert.equal(elements["push-retry"].hidden, true);
  assert.equal(elements["push-enable"].hidden, false);
  assert.equal(elements["push-enable"].disabled, false);
});

async function installedPhone({savedToken = "t".repeat(43), enrolled = true, browserEnabled = true,
                               permission = "granted", workerPending = false, supported = true,
                               origin = testOrigin, standalone = true,
                               configStatus = 200, configMalformed = false,
                               subscriptionPending = false, statusPending = false,
                               optedOut = false, unsubscribeFails = false, unsubscribeReturnsFalse = false} = {}) {
  const elements = Object.fromEntries(["push-settings","push-status","push-enable","push-disable","push-test",
    "push-star-count","push-retry","push-enabled","push-toggle-row","push-online-row"].map(id => [id, {}]));
  const memory = new Map(savedToken ? [["bird-atlas-push-token", savedToken]] : []);
  if (optedOut) memory.set("bird-atlas-push-off", "1");
  const sections = new Map(), calls = [], intervals = [], events = {}, subscriptionReads = [];
  const state = {enrolled,browserEnabled,subscriptionPending,statusPending,unsubscribeFails,unsubscribeReturnsFalse,configStatus};
  const notification = {permission};
  const subscription = {toJSON:() => ({endpoint:"https://web.push.apple.com/installed-phone"}),
    unsubscribe:async()=>{if(state.unsubscribeFails)throw Error("browser cleanup failed");if(state.unsubscribeReturnsFalse)return false;state.browserEnabled=false;return true;}};
  let timeout;
  const registration = {pushManager:{getSubscription:async()=>{
    const current=state.browserEnabled ? subscription : null;
    if(state.deferSubscription)return new Promise(resolve=>subscriptionReads.push(()=>resolve(current)));
    return state.subscriptionPending ? new Promise(()=>{}) : current;
  },
    subscribe:async()=>{calls.push("browser subscribe");state.browserEnabled=true;return subscription;}}};
  const window = {isSecureContext:true, PushManager:{}, setInterval:callback=>intervals.push(callback), dispatchEvent(){},addEventListener:(name,callback)=>{events[name]=callback;},
    matchMedia:()=>({matches:standalone}), birdAtlasSettings:{register:(name,section)=>sections.set(name,section)}};
  if (supported) window.Notification = notification;
  const fetch = async (url, options) => {
    const action = url.split("/").at(-1); calls.push(action);
    if (action === "config" && state.configStatus !== 200) return {ok:false,status:state.configStatus};
    if (action === "unsubscribe" && state.unsubscribeStatus) return {ok:false,status:state.unsubscribeStatus,json:async()=>({error:"The station could not save the opt-out."})};
    if (action === "config" && configMalformed) return {ok:true,status:200,json:async()=>{throw new SyntaxError("HTML access check");}};
    const body = options?.body && JSON.parse(options.body);
    if (action === "status") assert.equal(body.subscription.endpoint, subscription.toJSON().endpoint);
    if (action === "status" && state.statusPending) return new Promise(()=>{});
    const result = action === "config" ? {stars:[],publicKey:Buffer.alloc(65).toString("base64url")} :
      action === "status" ? {subscribed:state.enrolled} : action === "unsubscribe" ? {subscribed:false} : {subscribed:true,token:"n".repeat(43)};
    if (action === "subscribe") state.enrolled = true;
    if (action === "unsubscribe") state.enrolled = false;
    return {ok:true,json:async()=>result};
  };
  window.birdAtlasSettingsRequest = (...args)=>{calls.push("interactive request");return fetch(...args);};
  const controlledClock = workerPending || subscriptionPending || statusPending;
  const context = {window,fetch,URL,Uint8Array,Headers,atob,btoa,TextEncoder,Event,
    setTimeout:controlledClock ? callback=>{timeout=callback;return 1;} : setTimeout,
    clearTimeout:controlledClock ? ()=>{} : clearTimeout,
    location:{origin},
    navigator:{userAgent:"iPhone",standalone,serviceWorker:{register:async()=>{},
      ready:workerPending ? new Promise(()=>{}) : Promise.resolve(registration)}},
    document:{hidden:false,getElementById:id=>elements[id],addEventListener(){}},
    localStorage:{getItem:key=>memory.get(key)||null,setItem:(key,value)=>memory.set(key,value),removeItem:key=>memory.delete(key)}};
  if (supported) context.Notification = notification;
  vm.runInNewContext(pushScript(), context);
  const flush = async()=>{for(let i=0;i<3;i++)await new Promise(setImmediate);};
  await flush();
  return {elements,memory,calls,state,notification,section:sections.get("Phone alerts"),flush,
    storage:async key=>{events.storage({key});await flush();},resolveSubscription:async()=>{subscriptionReads.splice(0).forEach(resolve=>resolve());await flush();},
    refresh:async()=>{intervals[0]();await flush();},timeout:async()=>{timeout();await flush();}};
}

test("installed phones recognize their enrollment without asking permission again", async () => {
  const page = await installedPhone();
  assert.equal(page.elements["push-enabled"].checked, true);
  assert.equal(page.section.changed(), false);
  assert.match(page.elements["push-status"].textContent, /Alerts are on/);
  assert.equal(page.calls.includes("browser subscribe"), false);
});

test("missing or stale phone tokens reconnect through Save using the existing subscription", async () => {
  for (const savedToken of [null, "t".repeat(43)]) {
    const page = await installedPhone({savedToken,enrolled:false});
    assert.equal(page.elements["push-enabled"].checked, true);
    assert.equal(page.section.changed(), true);
    assert.match(page.elements["push-status"].textContent, /Save changes.*to reconnect/);
    assert.equal(page.calls.includes("subscribe"), false, "loading must not enroll or prompt");
    page.section.validate();
    await page.section.save(await page.section.prepare());
    assert.equal(page.memory.get("bird-atlas-push-token"), "n".repeat(43));
    assert.equal(page.section.changed(), false);
    assert.equal(page.calls.includes("browser subscribe"), false);
  }
});

test("an opted-out phone stays off and refresh preserves an unsaved alert choice", async () => {
  const off = await installedPhone({savedToken:null,enrolled:false,browserEnabled:false});
  assert.equal(off.elements["push-enabled"].checked, false);
  assert.equal(off.section.changed(), false);
  const page = await installedPhone();
  page.elements["push-enabled"].checked = false;
  page.elements["push-enabled"].onchange();
  await page.refresh();
  assert.equal(page.elements["push-enabled"].checked, false);
  assert.equal(page.section.changed(), true);
  page.state.enrolled = false;
  await page.refresh();
  assert.equal(page.elements["push-enabled"].checked, false);
  assert.equal(page.section.changed(), true, "explicit opt-out survives an expired server enrollment");
  await page.section.save();
  assert.equal(page.state.browserEnabled, false);
  await page.refresh();
  assert.equal(page.elements["push-enabled"].checked, false);
  assert.equal(page.section.changed(), false);
});

test("a saved opt-out stays off when browser subscription removal fails", async () => {
  const page=await installedPhone({unsubscribeFails:true});
  page.elements["push-enabled"].checked=false; page.elements["push-enabled"].onchange();
  await page.section.save();
  assert.equal(page.state.enrolled,false);
  assert.equal(page.state.browserEnabled,true);
  assert.equal(page.memory.get("bird-atlas-push-off"),"1");
  assert.match(page.elements["push-status"].textContent,/could not remove/);
  await page.refresh();
  assert.equal(page.elements["push-enabled"].checked,false);
  assert.equal(page.section.changed(),false);
  const reopened=await installedPhone({savedToken:null,enrolled:false,browserEnabled:true,optedOut:true});
  assert.equal(reopened.elements["push-enabled"].checked,false);
  assert.equal(reopened.section.changed(),false);
  assert.equal(reopened.calls.includes("subscribe"),false);
  reopened.elements["push-enabled"].checked=true; reopened.elements["push-enabled"].onchange();
  await reopened.section.save(await reopened.section.prepare());
  assert.equal(reopened.elements["push-enabled"].checked,true);
  assert.equal(reopened.memory.has("bird-atlas-push-off"),false);
});

test("periodic refresh preserves the pending on/off explanation and disables testing until saved", async () => {
  const page=await installedPhone();
  page.elements["push-enabled"].checked=false; page.elements["push-enabled"].onchange();
  assert.equal(page.elements["push-test"].disabled,true);
  await page.refresh();
  assert.match(page.elements["push-status"].textContent,/Unsaved.*Save changes/);
  assert.doesNotMatch(page.elements["push-status"].textContent,/Alerts are on/);
  assert.equal(page.elements["push-test"].disabled,true);
  await page.section.save();
  assert.equal(page.elements["push-test"].hidden,true);
});

test("a false browser unsubscribe result is visible while the saved server opt-out remains off", async () => {
  const page=await installedPhone({unsubscribeReturnsFalse:true});
  page.elements["push-enabled"].checked=false; page.elements["push-enabled"].onchange();
  await page.section.save();
  assert.match(page.elements["push-status"].textContent,/could not remove/);
  assert.equal(page.memory.get("bird-atlas-push-off"),"1");
  await page.refresh();
  assert.equal(page.elements["push-enabled"].checked,false);
  assert.equal(page.section.changed(),false);
});

test("an unsuccessful station unsubscribe never records a completed device opt-out", async () => {
  const page=await installedPhone(); page.state.unsubscribeStatus=503;
  page.elements["push-enabled"].checked=false; page.elements["push-enabled"].onchange();
  await assert.rejects(page.section.save(),/could not save the opt-out/);
  assert.equal(page.memory.has("bird-atlas-push-off"),false);
  assert.equal(page.memory.has("bird-atlas-push-token"),true);
  assert.equal(page.state.browserEnabled,true);
  assert.equal(page.section.changed(),true);
});

test("another tab's saved off state and later token replacement refresh the current device", async () => {
  const page=await installedPhone();
  page.state.enrolled=false;
  page.memory.set("bird-atlas-push-off","1"); page.memory.delete("bird-atlas-push-token");
  await page.storage("bird-atlas-push-off");
  assert.equal(page.elements["push-enabled"].checked,false);
  assert.equal(page.section.changed(),false);
  page.state.enrolled=true;
  page.memory.set("bird-atlas-push-token","n".repeat(43)); page.memory.delete("bird-atlas-push-off");
  await page.storage("bird-atlas-push-token");
  assert.equal(page.elements["push-enabled"].checked,true);
  assert.equal(page.section.changed(),false);
  assert.equal(page.calls.includes("subscribe"),false,"Storage synchronization must not change enrollment");
});

test("a subscription read started before Save cannot restore a browser subscription removed by Save", async () => {
  const page=await installedPhone();
  page.state.deferSubscription=true; await page.refresh();
  page.state.deferSubscription=false;
  page.elements["push-enabled"].checked=false; page.elements["push-enabled"].onchange();
  await page.section.save(); await page.resolveSubscription();
  page.elements["push-enabled"].checked=true; page.elements["push-enabled"].onchange();
  await page.section.save(await page.section.prepare());
  assert.equal(page.calls.filter(action=>action==="browser subscribe").length,1,"Use a fresh browser subscription after the prior one was removed");
});

test("a refresh network failure remains visible while an alert draft is pending", async () => {
  const page=await installedPhone();
  page.elements["push-enabled"].checked=false; page.elements["push-enabled"].onchange();
  page.state.configStatus=503; await page.refresh();
  assert.match(page.elements["push-status"].textContent,/HTTP 503/);
  assert.equal(page.elements["push-enabled"].checked,false);
  assert.equal(page.section.changed(),true);
  assert.equal(page.elements["push-retry"].hidden,false);
});

test("worker startup timeout can be retried and unsupported browsers fail clearly", async () => {
  const stalled = await installedPhone({workerPending:true});
  await stalled.timeout();
  assert.equal(stalled.elements["push-retry"].hidden, false);
  assert.match(stalled.elements["push-status"].textContent, /taking too long/);
  const unsupported = await installedPhone({supported:false});
  assert.match(unsupported.elements["push-status"].textContent, /does not support/);
});

test("a hung saved-subscription lookup becomes a visible retry and recovers without reenrollment", async () => {
  const page = await installedPhone({subscriptionPending:true});
  assert.match(page.elements["push-status"].textContent, /Checking.*saved notification subscription/);
  await page.timeout();
  assert.equal(page.elements["push-retry"].hidden, false);
  assert.match(page.elements["push-status"].textContent, /saved notification subscription did not respond/);
  assert.equal(page.calls.includes("subscribe"), false);
  page.state.subscriptionPending = false;
  page.elements["push-retry"].onclick(); await page.flush();
  assert.match(page.elements["push-status"].textContent, /Alerts are on/);
  assert.equal(page.elements["push-enabled"].checked, true);
  assert.equal(page.section.changed(), false);
});

test("a hung enrollment status read cannot hold setup forever or ask a password on load", async () => {
  const page = await installedPhone({statusPending:true});
  assert.match(page.elements["push-status"].textContent, /Checking.*saved alert enrollment/);
  await page.timeout();
  assert.equal(page.elements["push-retry"].hidden, false);
  assert.match(page.elements["push-status"].textContent, /alert enrollment took too long/);
  assert.equal(page.calls.includes("interactive request"), false);
  page.state.statusPending = false;
  await page.refresh();
  assert.match(page.elements["push-status"].textContent, /Alerts are on/);
  assert.equal(page.calls.includes("subscribe"), false);
});

test("alert setup hides its HTTPS self-link and directs private links to the actual card", async () => {
  const online = await installedPhone({savedToken:null,enrolled:false,browserEnabled:false});
  assert.equal(online.elements["push-online-row"].hidden, true);
  assert.equal(online.elements["push-toggle-row"].hidden, false);
  assert.match(online.elements["push-status"].textContent, /Turn on Alerts on this device below.*Save changes/);
  const privateSite = await installedPhone({origin:"http://bird-atlas"});
  assert.equal(privateSite.elements["push-online-row"].hidden, false);
  assert.match(privateSite.elements["push-status"].textContent, /Open online alert setup on this phone/);
  const template = fs.readFileSync(__dirname + "/push-settings.html", "utf8");
  assert(template.includes('href="__PUBLIC_ORIGIN__/atlas/settings.html#push-settings"'));
  assert(template.indexOf('id="push-status"') < template.indexOf('id="push-toggle-row"'));
});

test("Safari directs an already-installed phone to its Home Screen icon instead of looping settings", async () => {
  const browser = await installedPhone({standalone:false});
  assert.equal(browser.elements["push-online-row"].hidden, true);
  assert.match(browser.elements["push-status"].textContent, /^Open Bird Atlas from its Home Screen icon/);
  assert.equal(browser.calls.includes("status"), false);
});

test("configuration failures keep their exact cause visible beside Reload alert settings", async () => {
  for (const code of [429,403,503]) {
    const page = await installedPhone({configStatus:code,standalone:false});
    assert.equal(page.elements["push-retry"].hidden, false);
    assert.match(page.elements["push-status"].textContent, new RegExp("HTTP " + code));
    assert.doesNotMatch(page.elements["push-status"].textContent, /Home Screen icon/);
    assert.equal(page.calls.includes("status"), false);
  }
  const html = await installedPhone({configMalformed:true});
  assert.equal(html.elements["push-retry"].hidden, false);
  assert.match(html.elements["push-status"].textContent, /could not be read.*Reload the online/);
});
