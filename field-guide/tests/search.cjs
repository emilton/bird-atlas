// Reproduce pointer/touch blur ordering against the source; jsdom has no navigation.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {JSDOM} = require("jsdom");
const source = fs.readFileSync(path.join(__dirname, "../assets/atlas.js"), "utf8");
const birds = [
  {code:"redcro",name:"Red Crossbill",latin:"Loxia curvirostra",aliases:[],family:"Fringillidae"},
  {code:"whwcro",name:"White-winged Crossbill",latin:"Loxia leucoptera",aliases:[],family:"Fringillidae"}
];

function page() {
  const view = "chicago/register?period=day&day=2026-12-03&sort=last";
  const dom = new JSDOM('<html><body data-root="1"><header class="mast"><a class="brand" href="../index.html">Bird Atlas</a>' +
    '<a class="activity-link" href="../../index.html#chicago/day">Activity</a><a class="register-nav" href="../../index.html#chicago/register">Register</a>' +
    '<form class="search-box" action="../index.html" hidden><input type="search" name="q"><button type="submit">Search</button><div class="picklist" hidden></div></form>' +
    '</header><main><button id="outside">Outside</button><a id="ordinary" href="redcro.html">Red Crossbill</a></main>' +
    '<script id="catalog" type="application/json">' + JSON.stringify(birds) + '</script></body></html>',
    {url:"https://station.example/birds/atlas/species/amerob.html?activity=" + encodeURIComponent(view), runScripts:"outside-only"});
  const win = dom.window, doc = win.document;
  vm.runInContext(source, dom.getInternalVMContext());
  const field = doc.querySelector("input"), choices = doc.querySelector(".picklist"), activations = [];
  // Observe actual dispatched anchor activation after the app's handlers. Prevent
  // only jsdom's unsupported navigation, preserving native activation semantics.
  doc.addEventListener("click", event => {
    const link = event.target.closest("a");
    if (!link) return;
    assert.equal(event.defaultPrevented, false);
    activations.push({href:link.href, metaKey:event.metaKey, ctrlKey:event.ctrlKey});
    event.preventDefault();
  });
  function search() {
    field.focus(); field.value = "cross";
    field.dispatchEvent(new win.Event("input", {bubbles:true}));
    assert.equal(choices.hidden, false);
    assert.equal(choices.children.length, 2);
  }
  return {win, doc, field, choices, activations, view, search, close:() => win.close()};
}

module.exports = async function checkSearchActivation() {
  for (const press of ["mousedown", "pointerdown", "touchstart"]) {
    const p = page();
    try {
      p.search();
      const link = p.choices.children[press === "touchstart" ? 1 : 0];
      link.querySelector("img").dispatchEvent(new p.win.MouseEvent(press, {bubbles:true, cancelable:true, button:0}));
      let related;
      p.field.addEventListener("focusout", event => { related = event.relatedTarget; });
      p.field.blur();
      assert(related == null, "Exercise Safari's null relatedTarget blur ordering");
      assert.equal(p.choices.hidden, false, press + " must keep the target until click");
      link.dispatchEvent(new p.win.MouseEvent(press === "touchstart" ? "touchend" : "mouseup", {bubbles:true}));
      assert.equal(p.choices.hidden, false);
      link.dispatchEvent(new p.win.MouseEvent("click", {bubbles:true, cancelable:true, metaKey:press === "pointerdown"}));
      assert.equal(p.activations.length, 1, press + " activates a normal anchor");
      const target = new URL(p.activations[0].href);
      assert.equal(path.basename(target.pathname), press === "touchstart" ? "whwcro.html" : "redcro.html");
      assert.equal(target.searchParams.get("activity"), p.view);
      assert.equal(p.activations[0].metaKey, press === "pointerdown");
    } finally { p.close(); }
  }
  const p = page();
  try {
    p.search();
    const key = value => p.doc.activeElement.dispatchEvent(new p.win.KeyboardEvent("keydown", {key:value, bubbles:true, cancelable:true}));
    key("ArrowDown"); assert.equal(p.doc.activeElement, p.choices.children[0]);
    key("ArrowDown"); assert.equal(p.doc.activeElement, p.choices.children[1]);
    key("ArrowUp"); assert.equal(p.doc.activeElement, p.choices.children[0]);
    const selected = p.doc.activeElement;
    assert.equal(selected.dispatchEvent(new p.win.KeyboardEvent("keydown", {key:"Enter", bubbles:true, cancelable:true})), true);
    selected.click();
    assert.equal(p.activations.length, 1);
    key("Escape"); assert.equal(p.doc.activeElement, p.field); assert.equal(p.choices.hidden, true);
    p.search();
    p.doc.getElementById("outside").focus(); assert.equal(p.choices.hidden, true);
    p.search();
    p.doc.getElementById("outside").dispatchEvent(new p.win.MouseEvent("mousedown", {bubbles:true}));
    assert.equal(p.choices.hidden, true);
    p.search();
    p.choices.children[0].dispatchEvent(new p.win.MouseEvent("touchstart", {bubbles:true}));
    p.field.blur();
    p.doc.body.dispatchEvent(new p.win.Event("touchcancel", {bubbles:true}));
    assert.equal(p.choices.hidden, true);
    const ordinary = p.doc.getElementById("ordinary");
    ordinary.click();
    assert.equal(p.activations.length, 2);
    assert.equal(new URL(p.activations[1].href).searchParams.get("activity"), p.view);
  } finally { p.close(); }
};

if (require.main === module) module.exports().then(() => console.log("Passed search pointer, touch, keyboard, context and dismissal checks."))
  .catch(error => { console.error(error); process.exitCode = 1; });
