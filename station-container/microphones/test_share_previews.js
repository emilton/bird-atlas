const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {test} = require("node:test");
const {JSDOM} = require("jsdom");
const script = fs.readFileSync(__dirname + "/share-preview.js", "utf8");
const clipScript = require("../../activity-mockup/tests/portrait-script.cjs")("clip_script");
const photos = JSON.parse(fs.readFileSync(__dirname + "/../../field-guide/data/article-photos.json"));
const owl = "grhowl-" + photos.grhowl.sha256.slice(0,16);
const cardinal = "norcar-" + photos.norcar.sha256.slice(0,16);
const defaultImage = "https://station.example/assets/norcar.png?v=0123456789abcdef";
const flush = async () => { for (let i=0; i<3; i++) await new Promise(setImmediate); };

async function activity() {
  const dom = new JSDOM('<title>Activity · Bird Atlas</title><meta property="og:title" content="Activity">' +
    '<meta property="og:image" content="' + defaultImage + '"><div id="detail"><img id="photo" src="atlas/species/images/' + owl + '.jpg"></div>' +
    '<a id="share-clip" href="https://station.example/clip.html?clip=primary%2F42">Share clip</a>', {
    url:"http://bird-atlas/birds/?date=2026-12-03&mic=primary#station/hour-05", runScripts:"outside-only"
  });
  vm.runInContext(script, dom.getInternalVMContext());
  await flush();
  return dom;
}

test("Safari's Activity URL and Share clip follow the displayed photograph without changing the hostname or view", async () => {
  const dom = await activity(), w = dom.window, d = w.document;
  try {
    assert.equal(w.location.hostname, "bird-atlas");
    assert.equal(new URL(w.location).searchParams.get("bird"), owl);
    assert.equal(new URL(w.location).searchParams.get("date"), "2026-12-03");
    assert.equal(w.location.hash, "#station/hour-05");
    assert.equal(d.querySelector('[property="og:image"]').content, "https://station.example/atlas/species/images/" + owl + ".jpg");
    assert.equal(new URL(d.getElementById("share-clip").href).searchParams.get("bird"), owl);
    d.getElementById("photo").src = "atlas/species/images/" + cardinal + ".jpg";
    d.getElementById("share-clip").href = "https://station.example/clip.html?clip=0123456789abcdef%2F8";
    await flush();
    const link = new URL(d.getElementById("share-clip").href);
    assert.equal(link.searchParams.get("bird"), cardinal);
    assert.equal(link.searchParams.get("clip"), "0123456789abcdef/8");
    assert.equal(new URL(w.location).searchParams.get("bird"), cardinal);
  } finally { w.close(); }
});

test("Register, the call game and an empty activity restore the cardinal default", async () => {
  for (const hash of ["#station/register", "#station/register?period=month", "#booper", "#station/day"]) {
    const dom = await activity(), w = dom.window, d = w.document;
    try {
      w.location.hash = hash;
      w.dispatchEvent(new w.HashChangeEvent("hashchange"));
      if (hash === "#station/day") d.getElementById("detail").hidden = true;
      await flush();
      assert.equal(new URL(w.location).searchParams.has("bird"), false, hash);
      assert.equal(d.querySelector('[property="og:image"]').content, defaultImage);
    } finally { w.close(); }
  }
});

test("foreign images cannot become share previews and unrelated parameters survive", async () => {
  const dom = await activity(), w = dom.window, d = w.document;
  try {
    d.getElementById("photo").src = "https://other.example/atlas/species/images/" + owl + ".jpg";
    await flush();
    assert.equal(new URL(w.location).searchParams.has("bird"), false);
    assert.equal(new URL(w.location).searchParams.get("mic"), "primary");
    assert.equal(d.querySelector('[property="og:image"]').content, defaultImage);
  } finally { w.close(); }
});

test("a server-rendered bird preview still restores the cardinal default when entering Register", async () => {
  const dom = await activity(), w = dom.window, d = w.document;
  try {
    d.querySelector('[property="og:image"]').dataset.birdAtlasDefaultImage = defaultImage;
    vm.runInContext(script, dom.getInternalVMContext());
    w.history.pushState(null, "", "#station/register");
    d.title = "Register · Bird Atlas";
    await flush();
    assert.equal(new URL(w.location).searchParams.has("bird"), false);
    assert.equal(d.querySelector('[property="og:image"]').content, defaultImage);
    assert.equal(d.querySelector('[property="og:title"]').content, "Register");
  } finally { w.close(); }
});

test("the standalone clip's address, Copy link and Safari preview use its exact microphone and bird", async () => {
  const html = fs.readFileSync(__dirname + "/../../activity-mockup/clip.html", "utf8")
    .replace("</head>", '<meta property="og:image" content="' + defaultImage + '"></head>');
  const dom = new JSDOM(html, {url:"http://bird-atlas/birds/clip.html?clip=0123456789abcdef%2F42&bird=" + owl, runScripts:"outside-only"});
  const w = dom.window, d = w.document;
  try {
    d.body.dataset.atlas = "atlas/";
    d.body.dataset.microphones = "";
    d.body.dataset.publicOrigin = "https://station.example";
    let finish;
    w.fetch = () => new Promise(resolve => { finish = resolve; });
    vm.runInContext(script, dom.getInternalVMContext());
    vm.runInContext(clipScript, dom.getInternalVMContext());
    await flush();
    assert.equal(new URL(w.location).searchParams.get("bird"), owl, "keep the incoming bird while loading");
    finish({ok:true, json:async() => ({common_name:"Great Horned Owl", scientific_name:"Bubo virginianus", guide_code:"grhowl", available:false})});
    await flush();
    let copied;
    Object.defineProperty(w.navigator, "clipboard", {value:{writeText:async text => { copied = text; }}});
    d.getElementById("clip-copy").click();
    await flush();
    const url = new URL(copied);
    assert.equal(url.origin, "https://station.example");
    assert.equal(url.searchParams.get("clip"), "0123456789abcdef/42");
    assert.equal(url.searchParams.get("bird"), owl);
    assert.equal(new URL(w.location).searchParams.get("bird"), owl);
    assert.equal(d.querySelector('[property="og:image"]').content, "https://station.example/atlas/species/images/" + owl + ".jpg");
  } finally { w.close(); }
});
