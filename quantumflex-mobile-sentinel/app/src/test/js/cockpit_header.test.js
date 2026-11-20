// node --test app/src/test/js/*.test.js   (Node 22)
// Header badges: each indicator is found by id, so setting the role badge can never overwrite
// the stream or beacon badge (querySelector('.operator-badge') used to return the stream badge).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const COCKPIT = path.join(__dirname, '../../main/assets/cockpit');
const html = fs.readFileSync(path.join(COCKPIT, 'index.html'), 'utf8');
const js = fs.readFileSync(path.join(COCKPIT, 'app.js'), 'utf8');
const css = fs.readFileSync(path.join(COCKPIT, 'style.css'), 'utf8');

const codeOnly = (src) => src.split('\n').filter((l) => !l.trim().startsWith('//')).join('\n');

test('every header badge has its own id', () => {
  for (const id of ['streamStatusBadge', 'beaconStatusBadge', 'operatorRoleBadge']) {
    assert.equal((html.match(new RegExp(`id="${id}"`, 'g')) || []).length, 1, id);
  }
});

test('role badge is looked up by id, never by the shared class', () => {
  assert.match(js, /getElementById\('operatorRoleBadge'\)/);
  assert.doesNotMatch(codeOnly(js), /querySelector(All)?\(['"]\.operator-badge/);
});

test('stream badge is labelled as the stream, not as telemetry', () => {
  assert.match(js, /'STREAM LIVE'/);
  assert.doesNotMatch(codeOnly(js), /textContent = 'LIVE'/);
});

test('header wraps instead of overflowing on a phone', () => {
  assert.match(css, /\.top-bar\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.match(css, /\.top-actions\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.match(css, /@media \(max-width: 520px\)\s*\{\s*\.top-actions\s*\{[^}]*flex-basis:\s*100%/);
});
