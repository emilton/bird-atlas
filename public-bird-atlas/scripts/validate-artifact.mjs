import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const projectRoot = resolve(fileURLToPath(new URL("..", import.meta.url)));
const workerPath = resolve(projectRoot, "dist/server/index.js");
const manifestPath = resolve(projectRoot, "dist/.openai/hosting.json");

const [source, manifest] = await Promise.all([
  readFile(workerPath, "utf8"),
  readFile(manifestPath, "utf8"),
]);
JSON.parse(manifest);

// A data URL forces ESM parsing even though the generated output has no package.json.
const moduleUrl = `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`;
const workerModule = await import(moduleUrl);
assert.equal(
  typeof workerModule.default?.fetch,
  "function",
  `${pathToFileURL(workerPath)} must export default.fetch`,
);

const upstreamFetch = globalThis.fetch;
let forwarded;
globalThis.fetch = async (url, options) => {
  forwarded = { url, ...options };
  return new Response(null, { status: options.headers.has("Range") ? 206 : 200 });
};
const origin = "https://public.example";
const request = (path, options) => workerModule.default.fetch(new Request(origin + path, options));
try {
  for (const path of ["/", "/atlas/preview-portraits.js", "/assets/ios-alerts-example.jpg?v=0123456789abcdef", "/station-feed.js", "/clip.html?clip=primary%2F42", "/clip.js", "/clip.css", "/push.js", "/push-sw.js", "/manifest.json", "/api/push/config", "/atlas/guide-0123456789abcdef.css", "/atlas/species/norcar.html",
                      "/api/activity/day", "/api/activity/register?from=2026-12-01&to=2026-12-01",
                      "/api/activity/calls?species=Columba+livia", "/api/status", "/api/display/current.png",
                      "/atlas/settings.html", "/api/detector", "/api/detector/history", "/api/microphones/stations",
                      "/api/microphones/settings", "/api/microphones/all/day?date=2026-12-02",
                      "/api/microphones/all/register", "/api/microphones/94cdf093b4465649/recordings/42?playback=enhanced",
                      "/api/activity/clips/42", "/api/microphones/primary/clips/42", "/api/microphones/94cdf093b4465649/clips/42"]) {
    assert.equal((await request(path)).status, 200);
    assert.equal(new URL(forwarded.url).pathname + new URL(forwarded.url).search, "/live" + path);
  }
  if (process.argv[2]) {
    const dashboard = JSON.parse(await readFile(resolve(process.argv[2]), "utf8"));
    for (const name of Object.keys(dashboard.editions.private)) {
      assert.equal((await request("/" + name)).status, 200, "Full release asset is not public: " + name);
    }
    console.log("Verified every full release asset against the public forwarding allowlist.");
  }
  assert.equal((await request("/api/activity/recordings/42", {
    headers: { Range: "bytes=0-43", Cookie: "private=example", Authorization: "example" }
  })).status, 206);
  assert.equal(forwarded.headers.get("Range"), "bytes=0-43");
  assert.equal(forwarded.headers.has("Cookie") || forwarded.headers.has("Authorization"), false);
  assert.equal((await request("/api/microphones/primary/clips/42", {
    headers: {Cookie:"private=example", Authorization:"example", "X-Atlas-Owner":"1", "X-Bird-Atlas-Password":"private"}
  })).status, 200);
  for (const name of ["Cookie", "Authorization", "X-Atlas-Owner", "X-Bird-Atlas-Password"]) {
    assert.equal(forwarded.headers.has(name), false);
  }
  forwarded = null;
  for (const path of ["/assets/other-example.jpg", "/api/public/detector", "/settings-save", "/api/v2/settings", "/sample.js", "/live/api/status",
                      "/api/microphones/all/clips/42", "/api/activity/clips/-1", "/api/activity/clips/1234567890123456789",
                      "/api/microphones/primary/clips/42/extra", "/clip.json"]) {
    assert.equal((await request(path)).status, 404);
  }
  assert.equal((await request("/api/activity/day", { method: "POST" })).status, 405);
  assert.equal((await request("/api/activity/clips/42", {method:"POST"})).status, 405);
  assert.equal((await request("/api/microphones/primary/clips/42", {method:"POST"})).status, 405);
  assert.equal((await request("/birds/atlas")).headers.get("Location"), origin + "/atlas/index.html");
  assert.equal(forwarded, null);
  assert.equal((await request("/api/detector", {method:"POST",headers:{Origin:"https://elsewhere.example"}})).status, 403);
  assert.equal((await request("/api/detector", {method:"POST",headers:{Origin:origin,"Content-Type":"application/json","If-Match":"test","X-Bird-Atlas-Password":"test"},body:"{}"})).status, 200);
  assert.equal(new URL(forwarded.url).pathname, "/live/settings-save");
  assert.equal(forwarded.headers.get("If-Match"), "test");
  assert.equal(forwarded.headers.get("X-Bird-Atlas-Password"), "test");
  for (const action of ["settings", "listen", "stop", "presence"]) {
    const path = "/api/microphones/" + action;
    assert.equal((await request(path, {method:"POST", headers:{Origin: "https://elsewhere.example"},body:"{}"})).status, 403);
    assert.equal((await request(path, {method:"POST", headers:{Origin:origin,"Content-Type":"application/json","X-Bird-Atlas-Password":"test","X-Atlas-Owner":"1"},body:"{}"})).status, 200);
    assert.equal(new URL(forwarded.url).pathname, "/live" + path);
    assert.equal(forwarded.headers.get("X-Bird-Atlas-Password"), "test");
    assert.equal(forwarded.headers.has("X-Atlas-Owner"), false);
  }
  for (const action of ["subscribe", "unsubscribe", "stars", "test", "status"]) {
    const path = "/api/push/" + action;
    assert.equal((await request(path, {method:"POST", headers:{Origin:"https://elsewhere.example"}, body:"{}"})).status, 403);
    assert.equal((await request(path, {method:"POST", headers:{Origin:origin, "Content-Type":"application/json", "X-Bird-Atlas-Password":"test", "X-Atlas-Owner":"1"},body:"{}"})).status, 200);
    assert.equal(new URL(forwarded.url).pathname, "/live" + path);
    assert.equal(forwarded.headers.get("X-Bird-Atlas-Password"), "test");
    assert.equal(forwarded.headers.has("X-Atlas-Owner"), false);
  }
  assert.equal((await request("/api/push/config", {method:"POST",headers:{Origin:origin}})).status, 405);
  assert.equal((await request("/push.js?v=test")).headers.get("Cache-Control"), "no-store");
  assert.equal((await request("/push-sw.js")).headers.get("Cache-Control"), "no-store");
} finally {
  globalThis.fetch = upstreamFetch;
}
console.log("Verified worker routes, query strings, range requests and private endpoint exclusions.");
