// Replay watchdog decisions with synthetic HTTP results and a recording relay.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[2], 'utf8');

function scenario(errors) {
  let tick, current, requests = 0;
  const relay = [];
  const Timer = {
    set(_ms, repeats, fn) { assert.equal(repeats, true); tick = fn; return 1; },
    clear() { tick = undefined; }
  };
  const Shelly = {
    call(method, options, done) {
      if (method.toLowerCase() === 'http.get') {
        requests++;
        done(current === 0 ? {code: 200} : null, current, '');
      } else if (method.toLowerCase() === 'switch.set') {
        relay.push({after_probe: requests, on: options.on, toggle_after_s: options.toggle_after});
        done({}, 0, '');
      } else {
        throw new Error('Unexpected Shelly operation ' + method);
      }
    },
    addStatusHandler() {}
  };
  vm.runInNewContext(source, {Timer, Shelly, print() {}}, {timeout: 1000});
  for (const error of errors) {
    if (!tick) break;
    current = error;
    tick();
  }
  assert.ok(requests > 0, 'watchdog did not issue a mocked probe');
  return {probes: requests, relay};
}

const failures = Array(7).fill(-114);
const outcomes = {
  seven_timeouts: scenario(failures),
  eight_timeouts: scenario([...failures, -114]),
  intermittent_success: scenario([...failures, 0, ...failures])
};
// Record the eighth-probe behavior so candidates can safely change that policy.
assert.deepEqual(outcomes.seven_timeouts.relay, []);
assert.deepEqual(outcomes.intermittent_success.relay, []);
process.stdout.write(JSON.stringify(outcomes) + '\n');
