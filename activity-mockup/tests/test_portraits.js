const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const {createHash} = require("node:crypto");
const script = require("./portrait-script.cjs")("portrait_script");
const guide = path.join(__dirname, "../../field-guide");

function page() {
  const observers = [];
  const context = vm.createContext({window:{addEventListener() {}},
    ResizeObserver: class {
      constructor(callback) { this.callback = callback; observers.push(this); }
      observe(image) { this.image = image; }
    }});
  vm.runInContext(script, context);
  return {set:context.setBirdPortrait, observers,
    catalog:vm.runInContext("birdAtlasPortraits", context)};
}

test("all 421 previews use the exact wiki photo and keep their reviewed face visible at responsive sizes", () => {
  const {set, catalog} = page();
  const photos = JSON.parse(fs.readFileSync(path.join(guide, "data/article-photos.json")));
  assert.equal(Object.keys(catalog).length, 421);
  assert.deepEqual(Object.keys(catalog).sort(), Object.keys(photos).sort());
  for (const [code, [file, width, height, x, y]] of Object.entries(catalog)) {
    const bytes = fs.readFileSync(path.join(guide, "media/photos", code + ".jpg"));
    assert.equal(createHash("sha256").update(bytes).digest("hex"), photos[code].sha256, code);
    assert(file.endsWith(code + "-" + photos[code].sha256.slice(0,16) + ".jpg"), code);
    for (const [clientWidth, clientHeight] of [[640,237], [640,320], [360,270], [960,528]]) {
      const image = {clientWidth, clientHeight, style:{}, removeAttribute(name) { delete this[name]; }};
      assert.equal(set(image, code, "atlas/"), true);
      assert.equal(image.src, "atlas/" + file);
      const position = image.style.objectPosition.split(" ").map(parseFloat);
      const scale = Math.max(clientWidth / width, clientHeight / height);
      const faceX = x / 100 * width * scale - (width * scale - clientWidth) * position[0] / 100;
      const faceY = y / 100 * height * scale - (height * scale - clientHeight) * position[1] / 100;
      assert(faceX >= 0 && faceX <= clientWidth && faceY >= 0 && faceY <= clientHeight, code);
    }
  }
});

test("the owl face stays above the title, resize follows the current bird, and an unknown species clears the previous photo", () => {
  const {set, observers, catalog} = page();
  const image = {clientWidth:640, clientHeight:320, style:{}, removeAttribute(name) { delete this[name]; }};
  set(image, "grhowl", "atlas/");
  const initial = image.style.objectPosition;
  assert.equal(image.hidden, false);
  assert(image.src.includes("grhowl-b90585b5dee0753c.jpg"));
  const owl = catalog.grhowl;
  const top = (owl[2] - 320) * parseFloat(initial.split(" ")[1]) / 100;
  assert(owl[4] / 100 * owl[2] - top < 320 * .4);
  image.clientHeight = 480;
  observers[0].callback();
  assert.notEqual(image.style.objectPosition, initial);
  set(image, "norcar", "atlas/");
  assert.equal(observers.length, 1);
  observers[0].callback();
  assert(image.src.includes("norcar-"));
  assert.equal(set(image, "unknown", "atlas/"), false);
  assert.equal(image.hidden, true);
  assert.equal(image.src, undefined);
  observers[0].callback();
});
