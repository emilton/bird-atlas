import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';

const source = await readFile(new URL('../dist/server/index.js', import.meta.url), 'utf8');
const {default: worker} = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
const bytes = Buffer.from('\x89PNG\r\n\x1a\npublic artwork');
const version = createHash('sha256').update(bytes).digest('hex').slice(0, 16);
const url = 'https://public.example/assets/booper-woodland.png?v=' + version;
const entries = new Map(), pending = [];
let fetched = 0, status = 200, cookie = false;
globalThis.caches = {default: {
  async match(key) { return entries.get(key.url)?.clone(); },
  async put(key, response) { entries.set(key.url, response.clone()); }
}};
globalThis.fetch = async () => {
  fetched++;
  const headers = {'Content-Type':'image/png', 'Content-Length':String(bytes.length), 'Cache-Control':'no-cache'};
  if (cookie) headers['Set-Cookie'] = 'private=example';
  return new Response(bytes, {status, headers});
};
const ctx = {waitUntil(promise) { pending.push(promise); }};
const get = (target = url, options) => worker.fetch(new Request(target, options), {}, ctx);
let response = await get();
assert.equal(response.headers.get('X-Bird-Atlas-Cache'), 'MISS');
assert.equal(response.headers.get('Cache-Control'), 'public, max-age=31536000, immutable');
assert.deepEqual(Buffer.from(await response.arrayBuffer()), bytes);
await Promise.all(pending);
response = await get();
assert.equal(response.headers.get('X-Bird-Atlas-Cache'), 'HIT');
assert.equal(fetched, 1, 'a cache hit must not contact the home server');
assert.deepEqual(Buffer.from(await response.arrayBuffer()), bytes);
response = await get(url, {method:'HEAD'});
assert.equal(response.headers.get('X-Bird-Atlas-Cache'), 'HIT');
assert.equal(await response.text(), '');
assert.equal(fetched, 1);
for (const target of [url.replace(version, '0'.repeat(16)), url + '&other=1', url.split('?')[0],
  'https://public.example/api/microphones/all/day?v=' + version,
  'https://public.example/atlas/settings.html?v=' + version,
  'https://public.example/atlas/species/audio/norcar.mp3?v=' + version]) {
  const before = entries.size;
  response = await get(target);
  await Promise.all(pending);
  assert.equal(entries.size, before, 'unversioned, mismatched and live responses must not enter the artwork cache');
  assert.notEqual(response.headers.get('Cache-Control'), 'public, max-age=31536000, immutable');
}
status = 206;
const beforeRange = fetched;
response = await get(url, {headers:{Range:'bytes=0-11'}});
assert.equal(response.status, 206);
assert.equal(fetched, beforeRange + 1);
assert.equal(response.headers.has('X-Bird-Atlas-Cache'), false);
entries.clear();
status = 404;
response = await get();
assert.equal(response.headers.get('Cache-Control'), 'no-store');
assert.equal(entries.size, 0);
status = 200;
cookie = true;
await get();
assert.equal(entries.size, 0, 'responses carrying cookies must never be cached');
console.log('Artwork cache verified: content hashes, hit without origin, HEAD, ranges, failures and live-data exclusions.');

const background = await readFile(new URL('../worker/artwork/booper-woodland.png', import.meta.url));
const backgroundHash = createHash('sha256').update(background).digest('hex');
const backgroundUrl = 'https://public.example/assets/booper-woodland.png?v=' + backgroundHash.slice(0,16);
globalThis.fetch = async () => { throw Error('Prewarmed artwork must not contact the home server'); };
response = await get(backgroundUrl);
assert.equal(response.headers.get('X-Bird-Atlas-Cache'), 'HIT');
assert.equal(response.headers.get('X-Bird-Atlas-Cache-Tier'), 'prewarmed');
assert.deepEqual(Buffer.from(await response.arrayBuffer()), background);
response = await get(backgroundUrl, {method:'HEAD'});
assert.equal(await response.text(), '');
assert.equal(Number(response.headers.get('Content-Length')), background.length);
response = await get(backgroundUrl, {headers:{'If-None-Match':'"' + backgroundHash + '"'}});
assert.equal(response.status, 304);
console.log('Prewarmed background verified against source bytes; first request, HEAD and conditional GET avoid origin.');
