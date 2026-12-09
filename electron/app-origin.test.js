'use strict';

/*
 * The window's "is this the app" rule: the default profile's backend, or an added profile's port.
 * Run: `node electron/app-origin.test.js` (exits non-zero on failure).
 */

const assert = require('assert');
const { isAppUrl, isProfileUrl, PROFILE_PORT_BASE, PROFILE_PORT_SPAN } = require('./app-origin');

const BACKEND = 'http://localhost:9007';
const first = PROFILE_PORT_BASE;
const last = PROFILE_PORT_BASE + PROFILE_PORT_SPAN - 1;

for (const url of [`${BACKEND}/dock/home`, `http://localhost:${first}/auth/gate?next=%2F`, `http://127.0.0.1:${last}/`]) {
  assert.strictEqual(isAppUrl(url, BACKEND), true, `the app: ${url}`);
}
for (const url of [
  'http://localhost:90070/', // a prefix of the backend's port
  `http://localhost:${first - 1}/`,
  `http://localhost:${last + 1}/`,
  `https://localhost:${first}/`, // a profile is plain http
  `http://example.com:${first}/`,
  `http://localhost.evil.test:${first}/`,
  'http://localhost:9008/', // another instance on this machine is not a profile
  'https://app.flowpad.ai/',
  'not a url',
  '',
]) {
  assert.strictEqual(isAppUrl(url, BACKEND), false, `not the app: ${url}`);
}
assert.strictEqual(isProfileUrl(`${BACKEND}/`), false, 'the default profile is not an added one');

// The band is the backend's (flow_sdk/profiles): a change there must be made here too.
{
  const python = require('fs').readFileSync(require('path').join(__dirname, '../flow_sdk/profiles/__init__.py'), 'utf8');
  const constant = (name) => Number(python.match(new RegExp(`^${name} = (\\d+)$`, 'm'))[1]);
  assert.strictEqual(PROFILE_PORT_BASE, constant('PORT_BASE'));
  assert.strictEqual(PROFILE_PORT_SPAN, constant('PORT_SPAN'));
}

// The REAL main.js answers `get-backend-url` with the asking page's own backend.
{
  const { loadMain } = require('./test-helpers/load-main');
  const { handlers, restore } = loadMain();
  const ask = handlers['get-backend-url'];
  assert.strictEqual(ask({ senderFrame: { url: `http://localhost:${first}/dock/home` } }), `http://localhost:${first}`);
  assert.strictEqual(ask({ senderFrame: { url: `${BACKEND}/dock/home` } }), BACKEND);
  assert.strictEqual(ask({ senderFrame: { url: 'https://example.com/' } }), BACKEND);
  assert.strictEqual(ask({}), BACKEND);
  restore();
}

console.log('app-origin.test.js OK');
