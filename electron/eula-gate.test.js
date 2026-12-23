'use strict';

/*
 * Tests for ./eula-gate.js — when the EULA / Privacy Policy window is shown.
 * Run: `node electron/eula-gate.test.js` (exits non-zero on failure).
 */

const assert = require('assert');
const { EventEmitter } = require('events');
const { createEulaGate, fetchLegalIndex, showEulaWindow, pickDocuments, BUNDLED } = require('./eula-gate');

let passed = 0;
function eq(actual, expected, msg) {
  assert.deepStrictEqual(actual, expected, msg);
  passed++;
}

const entry = (version, sha = 'sha-' + version, last_updated = 'Some day') => ({ version, sha256: sha, last_updated });
const index = (eula, privacy, terms = entry('2026-11-24.1')) => ({
  documents: [{ doc: 'terms', ...terms }, { doc: 'eula', ...eula }, { doc: 'privacy', ...privacy }],
});
const LIVE = index(entry('2026-10-05.1'), entry('2026-11-24.1'));
// A user who accepted on 2026-12-01 (after every document of LIVE).
const accepted = (eula, privacy, terms = '2026-11-24.1', acceptedAt = '2026-12-01T10:00:00.000Z') =>
  ({ terms: entry(terms), eula: entry(eula), privacy: entry(privacy), acceptedAt });

/** A gate over an in-memory userData; `fetchIndex` and the user's answer are set per test. */
function rig({ fetched = LIVE, state, known, answer = true } = {}) {
  const files = {};
  if (state !== undefined) files.state = JSON.stringify(state);
  if (known !== undefined) files.known = JSON.stringify(known);
  const shown = [];
  const gate = createEulaGate({
    fetchIndex: async () => { if (fetched instanceof Error) throw fetched; return fetched; },
    readFile: (f) => { if (!(f in files)) throw new Error('ENOENT'); return files[f]; },
    writeFile: (f, t) => { files[f] = t; },
    statePath: 'state',
    knownPath: 'known',
    showWindow: async (current) => { shown.push(current); return answer; },
    log: { info() {}, warn() {} },
    now: () => new Date('2026-12-19T00:00:00Z'),
  });
  return { gate, files, shown };
}

(async () => {
  eq(pickDocuments({ documents: [] }), null, 'missing documents are invalid');

  // First run: no state → the window is shown and the acceptance is stored with versions + sha256.
  let r = rig();
  eq(await r.gate(), true, 'first run: accepted');
  eq(r.shown.length, 1, 'first run: window shown');
  const stored = JSON.parse(r.files.state);
  eq([stored.terms.sha256, stored.eula.version, stored.eula.sha256, stored.privacy.version, stored.privacy.sha256, stored.acceptedAt],
    ['sha-2026-11-24.1', '2026-10-05.1', 'sha-2026-10-05.1', '2026-11-24.1', 'sha-2026-11-24.1', '2026-12-19T00:00:00.000Z'], 'stored shape');

  // Same documents → no window.
  r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1') });
  eq([await r.gate(), r.shown.length], [true, 0], 'same documents: no window');

  // A changed document with a newer version → window (each of the three).
  const later = entry('2026-12-02.1');
  for (const [what, fetched] of [['eula', index(later, entry('2026-11-24.1'))], ['privacy', index(entry('2026-10-05.1'), later)],
    ['terms', index(entry('2026-10-05.1'), entry('2026-11-24.1'), later)], ['same day', index(entry('2026-12-01.2'), entry('2026-11-24.1'))]]) {
    r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1'), fetched });
    eq([await r.gate(), r.shown.length], [true, 1], `changed ${what}: window`);
  }
  eq(JSON.parse(r.files.state).eula.version, '2026-12-01.2', 'the new version is stored');

  // Same sha under a new version number → no window (nothing changed); an older document → no window (rolled-back server).
  r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1'), fetched: index({ ...entry('2026-12-05.1'), sha256: 'sha-2026-10-05.1' }, entry('2026-11-24.1')) });
  eq([await r.gate(), r.shown.length], [true, 0], 'same sha: no window');
  r = rig({ state: accepted('2026-10-05.2', '2026-11-24.1'), fetched: index(entry('2026-10-05.1'), entry('2026-11-24.1')) });
  eq([await r.gate(), r.shown.length], [true, 0], 'older document: no window');

  // A document dated in the future is ignored, so it is never accepted; a user who accepted one anyway is asked again once the date is fixed.
  r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1'), fetched: index(entry('2099-01-01.1'), entry('2026-11-24.1')) });
  eq([await r.gate(), r.shown.length], [true, 0], 'future document: ignored, no window');
  r = rig({ fetched: index(entry('2099-01-01.1'), entry('2026-11-24.1')) });
  await r.gate();
  eq(r.shown[0], BUNDLED, 'future document, first run: the bundled documents are shown');
  eq(pickDocuments(index(entry('2026-12-20.1'), entry('2026-11-24.1')), new Date('2026-12-19T00:00:00Z')) !== null, true, 'tomorrow is allowed');
  // A newer version dated BEFORE the day the user accepted is still asked (its date is the day it was written, not the day it went live).
  r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1', '2026-11-24.1', '2026-12-24T10:00:00.000Z'), fetched: index(entry('2026-12-15.1'), entry('2026-11-24.1')) });
  eq([await r.gate(), r.shown.length], [true, 1], 'newer version dated before the acceptance day: window');
  // The bundled (older) documents accepted offline on Jan 20; a newer EULA written earlier (Dec 10) goes live the next day.
  r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1', '2026-11-24.1', '2027-01-20T10:00:00.000Z'), fetched: index(entry('2026-12-10.1'), entry('2026-11-24.1')) });
  eq([await r.gate(), r.shown.length], [true, 1], 'accepted the bundled documents later than a newer one was written: window');
  // A clock that was ahead at acceptance (2030) does not hide a later real document.
  r = rig({ state: accepted('2026-10-05.1', '2026-11-24.1', '2026-11-24.1', '2030-01-01T00:00:00.000Z'), fetched: index(entry('2026-12-18.1'), entry('2026-11-24.1')) });
  eq([await r.gate(), r.shown.length], [true, 1], 'clock was ahead at acceptance: window');

  // An old-format record (no terms, or no acceptedAt) is not an acceptance.
  r = rig({ state: { eula: entry('2026-10-05.1'), privacy: entry('2026-11-24.1'), acceptedAt: '2026-12-01T10:00:00.000Z' } });
  eq([await r.gate(), r.shown.length], [true, 1], 'no terms accepted yet: window');

  // Offline: an accepted user is never blocked; a first-run user is asked with the last known, else bundled, versions.
  r = rig({ fetched: new Error('offline'), state: accepted('2026-10-05.1', '2026-11-24.1') });
  eq([await r.gate(), r.shown.length], [true, 0], 'offline, accepted: no window');
  r = rig({ fetched: new Error('offline'), state: accepted('2026-10-05.1', '2026-11-24.1'), known: { terms: entry('2026-11-24.1'), eula: entry('2026-10-05.1'), privacy: entry('2026-12-01.1') } });
  eq([await r.gate(), r.shown.length], [true, 1], 'offline: the last known versions are used');
  r = rig({ fetched: new Error('offline') });
  await r.gate();
  eq(r.shown[0], BUNDLED, 'offline, nothing known: bundled versions');
  r = rig();
  await r.gate();
  eq(JSON.parse(r.files.known).privacy.version, '2026-11-24.1', 'a good read is remembered');

  // Invalid response → same as offline, and never throws.
  for (const bad of [null, 'junk', {}, { documents: [{ doc: 'eula', ...entry('2026-10-05.1') }] }, index(entry('v2'), entry('2026-11-24.1'))]) {
    r = rig({ fetched: bad, state: accepted('2026-10-05.1', '2026-11-24.1') });
    eq([await r.gate(), r.shown.length], [true, 0], 'invalid response: no window for an accepted user');
  }

  // Decline: not accepted, nothing stored.
  r = rig({ answer: false });
  eq([await r.gate(), 'state' in r.files], [false, false], 'decline: false and nothing stored');

  // fetchLegalIndex: a good body, a non-2xx status and a body that is not JSON.
  const res = (ok, status, body) => async () => ({ ok, status, json: async () => { if (body === undefined) throw new Error('bad json'); return body; } });
  eq(await fetchLegalIndex(res(true, 200, LIVE)), LIVE, 'fetch: the parsed body');
  await assert.rejects(fetchLegalIndex(res(false, 503, {})), /503/); passed++;
  await assert.rejects(fetchLegalIndex(res(true, 200, undefined)), /bad json/); passed++;
  let seenSignal;
  await fetchLegalIndex(async (url, opts) => { seenSignal = opts.signal; return res(true, 200, LIVE)(); });
  eq(seenSignal instanceof AbortSignal, true, 'fetch: bounded by a timeout signal');

  // showEulaWindow: the window the main process drives.
  function winRig() {
    const ipcMain = new EventEmitter();
    const win = new EventEmitter();
    const calls = [];
    win.webContents = {};
    const deps = { ipcMain, win, loadEula: (q) => calls.push(['eula', q]), loadSplash: async () => calls.push(['splash']) };
    return { ipcMain, win, calls, run: () => showEulaWindow(deps, { terms: entry('c', 's', 'Sep 1, 2026'), eula: entry('a', 's', 'Oct 5, 2026'), privacy: entry('b', 's', 'Nov 24, 2026') }) };
  }
  let w = winRig();
  let p = w.run();
  eq(w.calls, [['eula', { terms: 'Sep 1, 2026', eula: 'Oct 5, 2026', privacy: 'Nov 24, 2026' }]], 'window: the page gets the dates');
  w.ipcMain.emit('eula-decision', { sender: w.win.webContents }, true);
  eq([await p, w.calls[1], w.win.listenerCount('closed')], [true, ['splash'], 0], 'window: agree returns to the splash');
  w = winRig(); p = w.run(); w.ipcMain.emit('eula-decision', { sender: w.win.webContents }, false);
  eq([await p, w.calls.length], [false, 1], 'window: decline, no splash');
  w = winRig(); p = w.run(); w.win.emit('closed');
  eq([await p, w.calls.length], [false, 1], 'window: closing it declines');
  w = winRig(); p = w.run(); w.ipcMain.emit('eula-decision', { sender: w.win.webContents }, 'yes');
  eq(await p, false, 'window: only a real true agrees');

  // Only the window's own page can answer; a failed page load declines; a failed splash does not undo the agreement.
  w = winRig(); p = w.run(); w.ipcMain.emit('eula-decision', { sender: {} }, true);
  w.win.emit('closed');
  eq([await p, w.calls.length], [false, 1], 'window: a message from another page is not an answer');
  eq(w.ipcMain.listenerCount('eula-decision'), 0, 'window: the listener is removed when it ends');
  w = winRig();
  p = showEulaWindow({ ipcMain: w.ipcMain, win: w.win, loadEula: async () => { throw new Error('ERR_FILE_NOT_FOUND'); }, loadSplash: async () => w.calls.push(['splash']) }, { terms: entry('c'), eula: entry('a'), privacy: entry('b') });
  eq([await p, w.calls.length], [false, 0], 'window: the EULA page did not load → declined, not a hang');
  w = winRig(); p = showEulaWindow({ ipcMain: w.ipcMain, win: w.win, loadEula: () => {}, loadSplash: async () => { throw new Error('boom'); } }, { terms: entry('c'), eula: entry('a'), privacy: entry('b') });
  w.ipcMain.emit('eula-decision', { sender: w.win.webContents }, true);
  eq(await p, true, 'window: a failed splash load after agreeing still agrees');

  console.log(`eula-gate.test.js: ${passed} assertions passed`);
})().catch((err) => { console.error(err); process.exit(1); });
