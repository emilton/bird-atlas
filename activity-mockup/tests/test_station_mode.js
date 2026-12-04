const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {test} = require("node:test");
const source = fs.readFileSync(__dirname + "/../station-mode.js", "utf8");

async function page(hub, failure = false) {
  let saved = {embedded:false, microphone:"primary"};
  const attributes = new Map(), optional = [{hidden:false}, {hidden:false}], requests = [];
  const document = Object.assign(new EventTarget(), {readyState:"complete", hidden:false,
    documentElement:{toggleAttribute:(name,value) => attributes.set(name,value)}, querySelectorAll:() => optional});
  const window = new EventTarget();
  window.birdAtlasSettingsRequest = async (url, options) => {
    requests.push({url, ...options});
    const body = JSON.parse(options.body);
    saved = body.mode || body.station_mode;
    return {ok:true, json:async()=>saved, headers:{get:()=>"revision-b"}};
  };
  vm.runInNewContext(source.replace("/*STATION_MODE_OPTIONS*/", JSON.stringify({hub})), {
    document, window, Event, CustomEvent, AbortSignal, setInterval:()=>{},
    localStorage:{setItem() {}},
    fetch:async url => {
      requests.push({url});
      if (failure) throw Error("offline");
      return {ok:true, json:async()=>saved, headers:{get:()=>"revision-a"}};
    }
  });
  await window.birdAtlasMode.ready;
  return {runtime:window.birdAtlasMode, attributes, optional, requests};
}

test("hub and Pi use authenticated mode saves without hiding the static game", async () => {
  for (const hub of [true,false]) {
    const {runtime, attributes, optional, requests} = await page(hub);
    assert.equal(runtime.known(), true);
    assert.equal(attributes.get("data-station-embedded"), false);
    const wanted = {embedded:true, microphone:"primary"};
    await runtime.save(wanted);
    assert.equal(attributes.get("data-station-embedded"), true);
    assert.ok(optional.every(element => !element.hidden));
    assert.equal(requests[1].headers["If-Match"], "revision-a");
    assert.deepEqual(JSON.parse(requests[1].body), hub ? {id:"station-mode", mode:wanted} : {station_mode:wanted});
    await runtime.save({embedded:false, microphone:"primary"});
    assert.ok(optional.every(element => !element.hidden));
  }
});

test("an unavailable mode API leaves expensive optional features disabled and cannot save", async () => {
  const {runtime, attributes, optional} = await page(true, true);
  assert.equal(runtime.known(), false);
  assert.equal(attributes.get("data-station-embedded"), true);
  assert.ok(optional.every(element => !element.hidden));
  await assert.rejects(runtime.save({embedded:false, microphone:"primary"}), /Reload/);
});
