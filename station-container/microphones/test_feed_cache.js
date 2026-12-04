const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {test} = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../../station-lab/pi-kit/atlas-site/station-feed.js'), 'utf8');

function feed() {
  const calls = [], replies = [];
  const context = vm.createContext({URL, AbortSignal,
    document: {body: {hasAttribute: () => false}},
    window: {}, location: {origin: 'http://bird-atlas'},
    fetch: async (url, options) => {
      calls.push({url: url.href, options});
      const reply = replies.shift();
      if (!reply) throw Error('Unexpected request');
      return reply;
    }});
  vm.runInContext(source, context);
  return {calls, replies, context, query: context.stationQuery, reset: context.forgetStationResponses};
}
function response(value, tag = '"v1"', size = 100) {
  return {ok: true, status: 200, headers: {get: name => name === 'ETag' ? tag : String(size)},
    json: async () => value};
}

test('unchanged station responses reuse decoded data; changed data replaces the cached value', async () => {
  const f = feed(), first = {rows: [[1]]}, second = {rows: [[2]]};
  f.replies.push(response(first), {status: 304, json: () => {throw Error('304 must not be decoded');}}, response(second, '"v2"'));
  assert.equal(await f.query('day'), first);
  assert.equal(await f.query('day'), first);
  assert.equal(f.calls[1].options.headers['If-None-Match'], '"v1"');
  assert.equal(await f.query('day'), second);
  f.replies.push({status: 304});
  assert.equal(await f.query('day'), second);
  assert.equal(f.calls[3].options.headers['If-None-Match'], '"v2"');
});

test('query parameters keep caches separate and clearing a changed microphone drops validators', async () => {
  const f = feed();
  f.replies.push(response({rows: []}), response({rows: []}, '"history"'));
  await f.query('day');
  await f.query('day', {date: '2026-12-01'});
  assert.equal(f.calls[1].options.headers['If-None-Match'], undefined);
  f.reset();
  f.replies.push(response({rows: []}, '"after-reset"'));
  await f.query('day');
  assert.equal(f.calls[2].options.headers['If-None-Match'], undefined);
});

test('cache entry count and payload bytes are bounded; errors never replace working data', async () => {
  const f = feed();
  for (let i = 0; i < 13; i++) {f.replies.push(response({i})); await f.query('calls', {species: String(i)});}
  f.replies.push(response({i: 0})); await f.query('calls', {species: '0'});
  assert.equal(f.calls.at(-1).options.headers['If-None-Match'], undefined);
  f.replies.push(response({large: true}, '"large"', 3 * 1024 * 1024)); await f.query('day');
  f.replies.push(response({small: true})); await f.query('day');
  assert.equal(f.calls.at(-1).options.headers['If-None-Match'], undefined);
  f.replies.push({ok: false, status: 503});
  await assert.rejects(f.query('day'), /Station request failed/);
  f.replies.push({status: 304});
  assert.deepEqual(await f.query('day'), {small: true});
});

test('a response started before cache reset cannot restore the old validator', async () => {
  const f = feed();
  let finish;
  f.replies.push(new Promise(resolve => {finish = resolve;}));
  const pending = f.query('day');
  f.reset();
  finish(response({old: true}, '"before-reset"'));
  await pending;
  f.replies.push(response({current: true}, '"after-reset"'));
  await f.query('day');
  assert.equal(f.calls[1].options.headers['If-None-Match'], undefined);
});

test('mode invalidation discards an in-flight day and immediately refreshes after it settles', async () => {
  const f = feed(), nodes = new Map(), rendered = [];
  Object.assign(f.context, {registerOpen: false, hour: null,
    observations: {date: '', stations: {}}, stations: {station: {}},
    $: id => {if (!nodes.has(id)) nodes.set(id, {}); return nodes.get(id);},
    rememberSpecies: () => {}, render: () => rendered.push(f.context.observations.date),
    openLinkedRecording: () => {}, updateStationAlert: async () => {}});
  f.context.location.hash = '#station/day';
  const day = date => ({date, today: '2026-12-03', state: 'ready', rows: [], species: {}, zone: 'CST'});
  let finish;
  f.replies.push(new Promise(resolve => {finish = resolve;}), response(day('2026-12-03'), '"current-mode"'));
  const pending = f.context.refreshStation();
  f.context.invalidateMicrophoneView();
  await f.context.refreshStation();
  assert.equal(f.calls.length, 1);
  finish(response(day('2026-12-02'), '"old-mode"'));
  await pending;
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(f.calls.length, 2);
  assert.deepEqual(rendered, ['2026-12-03']);
  assert.equal(f.calls[1].options.headers['If-None-Match'], undefined);
});
