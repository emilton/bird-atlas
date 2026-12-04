const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const {JSDOM} = require("jsdom");
const source = fs.readFileSync(path.join(__dirname, "../portal-presence.js"), "utf8");
const flush = async () => { for (let i = 0; i < 3; i++) await new Promise(setImmediate); };

async function page({embedded=true, mode, known=true, beacon=true, fail=false, defer=false} = {}) {
  const dom = new JSDOM('<html><head><script data-portal-presence data-embedded="' + embedded + '"></script></head><body><main></main></body></html>',
    {url:"http://birdatlas.local/birds/atlas/species/norcar.html", runScripts:"outside-only", pretendToBeVisual:true});
  const win = dom.window, doc = win.document, calls = [], beacons = [], timers = new Map(), listeners = new Map();
  let now = 1000, sequence = 0, hidden = false;
  const resolves = [];
  Object.defineProperty(doc, "hidden", {get:() => hidden});
  win.Date.now = () => now;
  win.setTimeout = (callback, delay) => { const id = ++sequence; timers.set(id, {callback, due:now + delay}); return id; };
  win.clearTimeout = id => timers.delete(id);
  win.Blob = Blob;
  if (mode) win.birdAtlasMode = {read:() => mode, known:() => known};
  const add = win.addEventListener.bind(win), remove = win.removeEventListener.bind(win);
  win.addEventListener = (name, callback, options) => {
    if (!listeners.has(name)) listeners.set(name, new Set());
    listeners.get(name).add(callback); add(name, callback, options);
  };
  win.removeEventListener = (name, callback, options) => { listeners.get(name)?.delete(callback); remove(name, callback, options); };
  Object.defineProperty(win.navigator, "sendBeacon", {value:(url, body) => { beacons.push({url, body}); return beacon; }});
  win.fetch = async (url, options) => {
    calls.push({url, ...options, data:JSON.parse(options.body)});
    if (defer) await new Promise(done => { resolves.push(done); });
    if (fail) throw Error("offline");
    return {ok:true, json:async() => ({embedded:true, paused:true, remaining_s:60, lease_s:60, active_clients:1})};
  };
  const evaluate = () => vm.runInContext(source, dom.getInternalVMContext());
  evaluate(); await flush();
  return {win, doc, calls, beacons, timers, listeners, evaluate, resolve:() => resolves.splice(0).forEach(done => done()),
    interact:(name="pointerdown", trusted=true) => { for (const callback of listeners.get(name) || []) callback({isTrusted:trusted}); },
    visible:async value => { hidden = !value; doc.dispatchEvent(new win.Event("visibilitychange")); await flush(); },
    tick:async ms => {
      now += ms;
      while (true) {
        const ready = [...timers].filter(([, timer]) => timer.due <= now).sort((a,b) => a[1].due - b[1].due)[0];
        if (!ready) break;
        timers.delete(ready[0]); ready[1].callback();
      }
      await flush();
    }, close:() => win.close()};
}

test("an embedded page claims once and an idle visible page never renews its lease", async () => {
  const p = await page();
  try {
    assert.equal(p.calls.length, 1);
    assert.equal(p.calls[0].url, "/api/portal/presence");
    assert.match(p.calls[0].data.session, /^[a-f0-9]{32}$/);
    assert.equal(p.calls[0].data.active, true);
    assert(!p.calls[0].keepalive);
    assert.match(p.doc.querySelector("[data-portal-presence-status]").textContent, /Recording resumes after one minute/);
    await p.tick(3600000);
    assert.equal(p.calls.length, 1);
    assert.equal(p.doc.querySelector("[data-portal-presence-status]").hidden, true);
    assert.equal(p.timers.size, 0);
  } finally { p.close(); }
});

test("only trusted interactions renew, with a five-second leading throttle and no delayed renewal", async () => {
  const p = await page();
  try {
    await p.tick(5000);
    p.interact("scroll", false); await flush();
    assert.equal(p.calls.length, 1);
    p.interact("keydown"); await flush();
    assert.equal(p.calls.length, 2);
    for (let i = 0; i < 4; i++) { await p.tick(1000); p.interact("pointermove"); }
    await flush(); assert.equal(p.calls.length, 2);
    await p.tick(1000);
    p.interact("touchstart"); await flush();
    assert.equal(p.calls.length, 3);
    await p.tick(100000);
    assert.equal(p.calls.length, 3);
  } finally { p.close(); }
});

test("hidden/pagehide releases only this tab; returning visible immediately reacquires", async () => {
  const first = await page(), second = await page();
  try {
    assert.notEqual(first.calls[0].data.session, second.calls[0].data.session);
    await first.visible(false);
    assert.equal(first.beacons.length, 1);
    assert.deepEqual(JSON.parse(await first.beacons[0].body.text()), {session:first.calls[0].data.session, active:false});
    assert.equal(second.beacons.length, 0);
    first.win.dispatchEvent(new first.win.Event("pagehide"));
    assert.equal(first.beacons.length, 1);
    await first.visible(true);
    assert.equal(first.calls.length, 2);
    assert.equal(first.calls[1].data.session, first.calls[0].data.session);
    assert.equal(first.calls[1].data.active, true);
  } finally { first.close(); second.close(); }
});

test("full mode has no input listeners, timers or requests; switching off releases and detaches", async () => {
  const p = await page({embedded:false});
  try {
    assert.equal(p.calls.length, 0);
    assert.equal(p.timers.size, 0);
    assert(!p.listeners.get("pointerdown")?.size);
    p.win.dispatchEvent(new p.win.CustomEvent("bird-atlas-mode", {detail:{embedded:true}}));
    await flush(); assert.equal(p.calls.length, 1);
    p.win.dispatchEvent(new p.win.CustomEvent("bird-atlas-mode", {detail:{embedded:false}}));
    assert.equal(p.beacons.length, 1);
    assert.equal(p.listeners.get("pointerdown").size, 0);
    await p.tick(60000); p.interact(); await flush();
    assert.equal(p.calls.length, 1);
    assert.equal(p.timers.size, 0);
  } finally { p.close(); }
  const known = await page({embedded:true, mode:{embedded:false}});
  try { assert.equal(known.calls.length, 0); } finally { known.close(); }
});

test("a provisional unknown embedded mode event cannot claim a full-build lease", async () => {
  const mode = {embedded:true};
  const p = await page({embedded:false, mode, known:false});
  try {
    p.win.dispatchEvent(new p.win.CustomEvent("bird-atlas-mode", {detail:{embedded:true}}));
    await flush();
    assert.equal(p.calls.length, 0);
    assert.equal(p.timers.size, 0);
    assert(!p.listeners.get("pointerdown")?.size);
    p.win.birdAtlasMode.known = () => true;
    mode.embedded = false;
    p.win.dispatchEvent(new p.win.CustomEvent("bird-atlas-mode", {detail:mode}));
    await flush(); assert.equal(p.calls.length, 0);
    mode.embedded = true;
    p.win.dispatchEvent(new p.win.CustomEvent("bird-atlas-mode", {detail:mode}));
    await flush(); assert.equal(p.calls.length, 1);
  } finally { p.close(); }
});

test("failed beacon falls back to keepalive release and late active response cannot restore the status", async () => {
  const p = await page({beacon:false, defer:true});
  try {
    assert.equal(p.calls.length, 1);
    await p.visible(false);
    assert.equal(p.calls.length, 2);
    assert.equal(p.calls[0].signal.aborted, true);
    assert.equal(p.calls[1].keepalive, true);
    assert.equal(p.calls[1].data.active, false);
    p.resolve(); await flush();
    assert(!p.doc.querySelector("[data-portal-presence-status]"));
  } finally { p.close(); }
});

test("script deduplicates and an unreachable station retries only on later real interaction", async () => {
  const p = await page({fail:true});
  try {
    p.evaluate(); await flush();
    assert.equal(p.calls.length, 1);
    assert(!p.doc.querySelector("[data-portal-presence-status]"));
    await p.tick(30000);
    assert.equal(p.calls.length, 1);
    p.interact(); await flush();
    assert.equal(p.calls.length, 2);
  } finally { p.close(); }
});
