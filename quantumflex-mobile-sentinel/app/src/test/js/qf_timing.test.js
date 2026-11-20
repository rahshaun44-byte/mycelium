// node --test app/src/test/js/   (Node 22)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const COCKPIT = path.join(__dirname, '../../main/assets/cockpit');
const { qfNetworkTimeout, qfWithDeadline } = require(path.join(COCKPIT, 'qf_timing.js'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- pure helpers ----

test('slow signing does not consume the network budget', () => {
  // 1.9 s of a 20 s deadline spent signing: network still gets its full 2 s.
  assert.equal(qfNetworkTimeout(0, 1900, 2000, 20000), 2000);
});

test('network timeout is capped by what remains of the overall deadline', () => {
  assert.equal(qfNetworkTimeout(0, 19500, 2000, 20000), 500);
});

test('deadline spent before the network phase raises TimeoutError', () => {
  assert.throws(() => qfNetworkTimeout(0, 20000, 2000, 20000), (e) => e.name === 'TimeoutError');
});

test('no options means no timeout (other callers unchanged)', () => {
  assert.equal(qfNetworkTimeout(0, 99999, undefined, undefined), null);
});

test('qfWithDeadline passes a fast result through and rejects a slow one', async () => {
  assert.equal(await qfWithDeadline(sleep(10).then(() => 'ok'), 200), 'ok');
  await assert.rejects(qfWithDeadline(sleep(200), 20), (e) => e.name === 'TimeoutError');
  assert.equal(await qfWithDeadline(Promise.resolve(7), undefined), 7);
});

// ---- the shipped qfFetch, extracted from app.js ----

function loadQfFetch({ signMs, networkMs }) {
  const src = fs.readFileSync(path.join(COCKPIT, 'app.js'), 'utf8');
  const m = src.match(/async function qfFetch\(url, opts = \{\}\) \{[\s\S]*?\n\}/);
  assert.ok(m, 'qfFetch not found in app.js');
  const calls = [];
  const ctx = vm.createContext({
    qfNetworkTimeout, qfWithDeadline, AbortSignal, DOMException, Date, setTimeout, clearTimeout, Promise,
    qfSignedHeaders: async () => { await sleep(signMs); return { 'X-QF-Signature': 'sig' }; },
    fetch: (url, opts) => new Promise((resolve, reject) => {
      calls.push(opts);
      const t = setTimeout(() => resolve({ ok: true, headers: opts.headers }), networkMs);
      if (opts.signal) opts.signal.addEventListener('abort', () => { clearTimeout(t); reject(opts.signal.reason); });
    }),
  });
  vm.runInContext(m[0] + '; this.qfFetch = qfFetch;', ctx);
  return { qfFetch: ctx.qfFetch, calls };
}

test('qfFetch: slow signing no longer aborts a fast network round trip', async () => {
  // Old behaviour: 2 s timer created before signing -> aborted. Scaled down 10x here.
  const { qfFetch } = loadQfFetch({ signMs: 190, networkMs: 50 });
  const res = await qfFetch('https://h/api/device/role', { networkTimeoutMs: 200, deadlineMs: 2000 });
  assert.equal(res.ok, true);
  assert.equal(res.headers['X-QF-Signature'], 'sig');
});

test('qfFetch: a slow network still times out after its own budget', async () => {
  const { qfFetch } = loadQfFetch({ signMs: 5, networkMs: 500 });
  await assert.rejects(qfFetch('https://h/api/device/role', { networkTimeoutMs: 50, deadlineMs: 2000 }),
    (e) => e.name === 'TimeoutError');
});

test('qfFetch: signing slower than the overall deadline fails without any network call', async () => {
  const { qfFetch, calls } = loadQfFetch({ signMs: 300, networkMs: 5 });
  await assert.rejects(qfFetch('https://h/api/device/role', { networkTimeoutMs: 200, deadlineMs: 100 }),
    (e) => e.name === 'TimeoutError');
  assert.equal(calls.length, 0, 'no request sent once the deadline is gone');
});

test('qfFetch: callers without timing options keep their own signal', async () => {
  const { qfFetch, calls } = loadQfFetch({ signMs: 1, networkMs: 1 });
  const own = AbortSignal.timeout(1000);
  await qfFetch('https://h/api/status', { signal: own });
  assert.equal(calls[0].signal, own);
  assert.equal('networkTimeoutMs' in calls[0] || 'deadlineMs' in calls[0], false, 'options not leaked to fetch');
});
