// node --test app/src/test/js/   (Node 22)
// Telemetry beacon client: the indicator follows server evidence; errors are never swallowed.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(path.join(__dirname, '../../main/assets/cockpit/qf_beacon.js'), 'utf8');

function makeEnv({ signer = true, postResp, statusResp, keyError = null }) {
  const el = () => ({ style: {}, textContent: '', title: '', attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } });
  const els = { beaconDot: el(), beaconStatusText: el(), beaconStatusBadge: el() };
  const calls = [];
  const ctx = {
    console: { warn() {} }, Date, JSON, Math,
    AbortSignal: { timeout: () => undefined },
    setTimeout() {}, setInterval() {},
    hostNode: 'https://yoga', OPERATOR_HEADERS: { 'X-Op': '1' },
    getNativeSigner: () => (signer ? { type: 'sentinel' } : null),
    qfFetch: async (url, opts) => { calls.push({ method: 'POST', url, opts }); return postResp(); },
    fetch: async (url) => { calls.push({ method: 'GET', url }); return statusResp(); },
    document: { getElementById: (id) => els[id] || null },
  };
  ctx.window = ctx;
  ctx.window.addEventListener = () => {};
  ctx.__qfLastKeyError = keyError;
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  return { ctx, els, calls };
}

const resp = (body, status = 200) => () => ({ ok: status < 300, status, json: async () => body });
const fail = (name, message) => () => { throw Object.assign(new Error(message), { name }); };

test('accepted beacon with healthy server status shows green with age', async () => {
  const e = makeEnv({ postResp: resp({ status: 'ACCEPTED' }, 202), statusResp: resp({ state: 'healthy', age_s: 4, last_seen_epoch: 1795213000 }) });
  await e.ctx.qfBeacon.emitBeacon();
  assert.equal(e.calls[0].method, 'POST');
  assert.equal(e.calls[0].url, 'https://yoga/api/v1/telemetry/beacon');
  assert.equal(e.calls[1].url, 'https://yoga/api/v1/telemetry/beacon/status?node_id=qfx-pixel');
  assert.equal(e.els.beaconStatusText.textContent, 'BEACON 4s');
  assert.equal(e.els.beaconDot.style.color, 'var(--status-green)');
  assert.equal(e.ctx.__qfBeaconLastError, null);
});

test('a dispatched 202 never overrides stale server evidence', async () => {
  const e = makeEnv({ postResp: resp({}, 202), statusResp: resp({ state: 'stale', age_s: 600 }) });
  await e.ctx.qfBeacon.emitBeacon();
  assert.equal(e.els.beaconStatusText.textContent, 'BEACON STALE 10m');
  assert.equal(e.els.beaconDot.style.color, 'var(--status-amber)');
});

test('server rejection is shown red with the reason, and kept as the device error', async () => {
  const reason = 'Access denied for telemetry:beacon';
  const e = makeEnv({ postResp: resp({ detail: reason }, 403),
                      statusResp: resp({ state: 'rejected', last_rejection: { status_code: 403, reason } }) });
  await e.ctx.qfBeacon.emitBeacon();
  assert.match(e.ctx.__qfBeaconLastError, /HTTP 403: Access denied/);
  assert.equal(e.els.beaconStatusText.textContent, 'BEACON REJECTED');
  assert.match(e.els.beaconStatusBadge.title, /Last rejection: HTTP 403/);
  assert.match(e.els.beaconStatusBadge.title, /This device: HTTP 403/);
});

test('signing failure behind a 401 is surfaced', async () => {
  const e = makeEnv({ keyError: 'key_channel_timeout',
                      postResp: resp({ detail: 'A valid signed device request is required.' }, 401),
                      statusResp: resp({ state: 'stale', age_s: 200 }) });
  await e.ctx.qfBeacon.emitBeacon();
  assert.match(e.ctx.__qfBeaconLastError, /HTTP 401.*signing: key_channel_timeout/);
});

test('network failure is kept, not swallowed', async () => {
  const e = makeEnv({ postResp: fail('TypeError', 'Failed to fetch'), statusResp: resp({ state: 'healthy', age_s: 20 }) });
  await e.ctx.qfBeacon.emitBeacon();
  assert.equal(e.ctx.__qfBeaconLastError, 'TypeError: Failed to fetch');
  assert.match(e.els.beaconStatusBadge.title, /This device: TypeError/);
});

test('a cockpit without the hardware signer never posts but still shows server status', async () => {
  const e = makeEnv({ signer: false, postResp: fail('Error', 'must not POST'), statusResp: resp({ state: 'missing' }) });
  await e.ctx.qfBeacon.emitBeacon();
  assert.equal(e.calls.filter((c) => c.method === 'POST').length, 0);
  assert.equal(e.els.beaconStatusText.textContent, 'NO BEACON');
  assert.match(e.ctx.__qfBeaconLastError, /no hardware signer/);
});

test('unreachable status endpoint shows unknown, never green', async () => {
  const e = makeEnv({ postResp: resp({}, 202), statusResp: fail('TimeoutError', 'x') });
  await e.ctx.qfBeacon.emitBeacon();
  assert.equal(e.els.beaconStatusText.textContent, 'BEACON ?');
  assert.equal(e.els.beaconDot.style.color, 'var(--text-dim)');
  assert.match(e.els.beaconStatusBadge.title, /status endpoint unreachable/);
});

test('on page load the cockpit only refreshes status; the native service is the sole sender', async () => {
  const e = makeEnv({ postResp: resp({}, 202), statusResp: resp({ state: 'healthy', age_s: 5 }) });
  const scheduled = [];
  let onLoad = null;
  e.ctx.setTimeout = (fn) => scheduled.push(fn);
  e.ctx.setInterval = (fn) => scheduled.push(fn);
  e.ctx.window.addEventListener = (ev, fn) => { if (ev === 'DOMContentLoaded') onLoad = fn; };
  vm.runInContext(SRC, e.ctx);
  assert.ok(onLoad, 'registers a DOMContentLoaded handler');
  onLoad();
  for (const fn of scheduled) await fn();
  assert.equal(e.calls.filter(c => c.method === 'POST').length, 0, 'no signed POST from the WebView');
  assert.ok(e.calls.some(c => c.method === 'GET'), 'status is still refreshed');
});
