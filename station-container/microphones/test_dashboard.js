const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {test} = require("node:test");

const script = fs.readFileSync(__dirname + "/dashboard.js", "utf8");
const camera = {id: "primary", name: "Camera", enabled: true, running: true};
const usb = {id: "usb", name: "USB", enabled: true, running: true};

async function selection(inputs, query = "") {
  const menu = {nextElementSibling: {}, replaceChildren() {}, add() {}, setAttribute() {}};
  const window = {};
  vm.runInNewContext(script, {
    window, URL, location: {href: "http://bird-atlas/birds/" + query},
    $: () => menu, Option: class {},
    fetch: async () => ({ok: true, json: async () => inputs})
  });
  await window.birdAtlasMicrophones.chooseMicrophone();
  return menu.value;
}

test("Activity defaults to the running microphones and honors explicit history links", async () => {
  assert.equal(await selection([camera, usb]), "all");
  assert.equal(await selection([camera, {...usb, running: false}]), "primary");
  assert.equal(await selection([{...camera, running: false}, usb]), "usb");
  assert.equal(await selection([camera], "?mic=all"), "primary");
  assert.equal(await selection([camera, usb], "?mic=usb"), "usb");
  assert.equal(await selection([camera, {...usb, running: false}], "?mic=all"), "all");
});

test("saved names and monitoring changes update an open dashboard", async () => {
  let inputs = [camera, usb];
  const names = [];
  const menu = {nextElementSibling: {}, replaceChildren(...items) { names.splice(0, names.length, ...items.map(item => item.text)); },
    add(item) { names.push(item.text); }, setAttribute() {}};
  const window = {};
  vm.runInNewContext(script, {
    window, URL, location: {href: "http://bird-atlas/birds/"}, $: () => menu,
    Option: class { constructor(text) { this.text = text; } },
    fetch: async () => ({ok: true, json: async () => inputs})
  });
  const dashboard = window.birdAtlasMicrophones;
  await dashboard.chooseMicrophone();
  assert.equal(dashboard.recordingSource(12), "Camera");
  inputs = [{...camera, name: "Garden camera"}, usb];
  assert.equal(await dashboard.refreshMicrophones(), true);
  assert.deepEqual(names, ["Garden camera", "USB", "All"]);
  assert.equal(dashboard.recordingSource(12), "Garden camera");
  assert.equal(await dashboard.refreshMicrophones(), false);
  inputs = [inputs[0], {...usb, enabled: false, running: false}];
  assert.equal(await dashboard.refreshMicrophones(), true);
  assert.equal(menu.value, "primary");
  assert.equal(dashboard.basePath(null), "/api/microphones/primary/");
});
