// Run against dist or pass the root directory from an extracted release.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { fileURLToPath, pathToFileURL } = require("node:url");
const { JSDOM, VirtualConsole, ResourceLoader } = require("jsdom");

const root = path.resolve(process.argv[2] || path.join(__dirname, "../dist"));
const records = JSON.parse(fs.readFileSync(path.join(root, "articles.json"), "utf8")).species;
const credits = JSON.parse(fs.readFileSync(path.join(root, "credits.json"), "utf8"));
const errors = [];
const consoleCapture = new VirtualConsole().on("jsdomError", error => errors.push(error.message));

class LocalFiles extends ResourceLoader {
  fetch(url, options) {
    assert.equal(new URL(url).protocol, "file:", "Remote dependency " + url);
    return super.fetch(url, options);
  }
}

async function open(file, suffix = "", scripts = true, random) {
  const filename = path.join(root, file);
  const dom = await JSDOM.fromFile(filename, {
    url: pathToFileURL(filename).href + suffix,
    runScripts: scripts ? "dangerously" : undefined,
    resources: new LocalFiles(),
    virtualConsole: consoleCapture,
    ...(random ? {beforeParse: win => { win.Math.random = random; }} : {})
  });
  if (dom.window.document.readyState !== "complete") {
    await new Promise(resolve => dom.window.addEventListener("load", resolve, { once: true }));
  }
  return dom.window;
}

async function checkFeatured() {
  const win = await open("index.html", "", true, () => .05);
  const featured = win.document.querySelector(".featured");
  const candidates = JSON.parse(featured.dataset.birds);
  assert.deepEqual(candidates.map(bird => bird.code), Object.keys(records));
  for (const candidate of candidates) {
    assert(fs.existsSync(fileURLToPath(new URL(candidate.photo, win.location.href))), candidate.code);
    assert(candidate.credit.includes(credits[candidate.code].photo.photographer), candidate.code);
    assert(candidate.credit.includes(credits[candidate.code].photo.licenseAsListed), candidate.code);
  }
  function selected(window) {
    const links = Array.from(window.document.querySelectorAll(".featured > a"));
    assert.equal(links.length, 3);
    const codes = links.map(link => path.basename(fileURLToPath(link.href), ".html"));
    assert.equal(new Set(codes).size, 3, "Each visit needs three distinct species");
    links.forEach((link, index) => {
      const bird = records[codes[index]], image = link.querySelector(":scope > img");
      assert(bird, codes[index]);
      assert(fs.existsSync(fileURLToPath(link.href)), link.href);
      assert.equal(image.alt, bird.commonName);
      assert.equal(path.basename(fileURLToPath(image.src)), path.basename(bird.photo));
      assert(image.title.includes(credits[codes[index]].photo.photographer));
      assert.equal(link.querySelector("i").textContent, bird.scientificName);
      assert(link.querySelector('.species-emoji').src.endsWith(codes[index] + "-32.png"));
    });
    return codes;
  }
  const first = selected(win);
  const fresh = await open("index.html", "", true, () => .85);
  assert.notDeepEqual(selected(fresh), first, "The same built page must sample in the browser on each load");
  fresh.close();
  type(win, "Cardinalis cardinalis");
  assert(featured.hidden);
  win.Math.random = () => .5;
  const restored = new win.Event("pageshow");
  Object.defineProperty(restored, "persisted", {value:true});
  win.dispatchEvent(restored);
  assert.notDeepEqual(selected(win), first, "A restored back/forward visit gets a fresh selection");
  assert(featured.hidden, "Restoring a visit keeps its search filter");
  assert.deepEqual(visible(win), ["norcar"]);
  type(win, "");
  assert.equal(featured.hidden, false);
  win.close();
}

function type(win, value) {
  const input = win.document.querySelector("input[type=search]");
  input.value = value;
  input.dispatchEvent(new win.Event("input", { bubbles: true }));
}

function visible(win) {
  return Array.from(win.document.querySelectorAll("li[data-code]:not([hidden])"), item => item.dataset.code);
}

async function checkRegion(region, file) {
  const expected = Object.keys(records).filter(code => region === "all" || records[code].regions.includes(region));
  const plain = await open(file, "", false);
  assert.deepEqual(visible(plain), expected);
  assert(plain.document.querySelector(".search-box").hidden);
  for (const link of plain.document.querySelectorAll(".regions a, li[data-code] a")) {
    assert(fs.existsSync(fileURLToPath(link.href)), link.href);
  }
  plain.close();

  const win = await open(file);
  const doc = win.document;
  assert.equal(doc.querySelectorAll("input[type=search]").length, 1);
  assert.equal(doc.querySelector(".search-box").hidden, false);
  for (const code of expected) {
    type(win, records[code].scientificName);
    const result = visible(win);
    assert(result.includes(code), region + " / " + code);
    assert.equal(doc.querySelector(".count").textContent, result.length + " species");
  }
  type(win, "Hoary Redpoll");
  assert.deepEqual(visible(win), ["redpol1"]);
  type(win, "Cardinalis cardinalis");
  assert.deepEqual(visible(win), ["norcar"]);
  assert.equal(win.location.hash, "#q=Cardinalis%20cardinalis");
  assert.equal(doc.querySelectorAll(".letters a:not([hidden])").length, 1);
  const nextURL = new URL(doc.querySelector('.regions a[data-region="boston"]').href);
  const next = await open(path.basename(fileURLToPath(nextURL)), nextURL.hash);
  assert.deepEqual(visible(next), ["norcar"]);
  next.close();
  type(win, "no such bird 3023");
  assert.equal(visible(win).length, 0);
  assert.match(doc.querySelector(".count").textContent, /No species match/);
  if (region === "all") assert(doc.querySelector(".featured").hidden);
  type(win, "");
  assert.deepEqual(visible(win), expected);
  win.close();
  return expected.length;
}

async function main() {
  await require("./search.cjs")();
  await checkFeatured();
  let searches = 0;
  for (const [key, file] of Object.entries({ all: "index.html", chicago: "index-chicago.html", boston: "index-boston.html" })) {
    searches += await checkRegion(key, file);
  }
  for (const suffix of ["?q=Hoary+Redpoll", "#q=Hoary%20Redpoll"]) {
    const win = await open("index.html", suffix);
    assert.deepEqual(visible(win), ["redpol1"]);
    type(win, "");
    const restored = await open("index.html", win.location.search + win.location.hash);
    assert.equal(visible(restored).length, Object.keys(records).length);
    restored.close();
    win.close();
  }
  const win = await open("species/sancra.html");
  for (const [code, bird] of Object.entries(records)) {
    type(win, bird.scientificName);
    const links = Array.from(win.document.querySelectorAll(".picklist a"));
    assert(links.some(a => path.basename(fileURLToPath(a.href)) === code + ".html"), code);
  }
  win.close();
  assert.deepEqual(errors, []);
  console.log("Passed " + searches + " file-URL index searches and " + Object.keys(records).length + " article suggestions.");
}

main().catch(error => { console.error(error); process.exitCode = 1; });
