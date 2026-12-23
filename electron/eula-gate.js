'use strict';

/*
 * The gate's decision logic: when must the user accept the Terms of Use, the EULA
 * and the Privacy Policy again?
 *
 * The live versions come from LEGAL_INDEX_URL, read once at launch. A user is
 * asked when there is no acceptance, or when a document's sha256 differs from the
 * accepted one AND its version is newer than the accepted version (an older one,
 * e.g. a rolled-back server, never asks; the date it was written is irrelevant).
 * An index with a document dated in the future is ignored. A network problem never blocks a user
 * who already accepted: the versions fall back to the last ones read, then to BUNDLED.
 *
 * Dependencies are injected so this is unit-testable (main.js is not).
 */

const LEGAL_INDEX_URL = 'https://langware.ai/legal/index.json';
const DOCS = ['terms', 'eula', 'privacy'];
const DAY_MS = 24 * 60 * 60 * 1000;

/** The versions this build shipped with: used only when nothing has ever been read. Refresh them from langware.ai/legal/index.json on every release. */
const BUNDLED = {
  terms: { version: '2026-11-24.1', sha256: '62ef39f5281b78fe628712f54d728d24b368fb1f676466f4ae3076f2aea49f23', last_updated: 'November 24, 2026' },
  eula: { version: '2026-10-05.1', sha256: '610e06e035fe55960916bf7616172a5d46ed0022d5372775ba90b542fcdb529c', last_updated: 'October 5, 2026' },
  privacy: { version: '2026-11-24.1', sha256: '5a42d63f8af3a2ee098d25df3a669f8fa689073aaeff7a92c3425d35c6d69369', last_updated: 'November 24, 2026' },
};

const VERSION_RE = /^(\d{4}-\d{2}-\d{2})\.(\d+)$/;

/** 'YYYY-MM-DD.N' → {date, n}, or null. */
function parseVersion(v) {
  const m = typeof v === 'string' ? VERSION_RE.exec(v) : null;
  return m ? { date: m[1], n: Number(m[2]) } : null;
}

/** True when version `a` is strictly newer than `b`: the date first, then N as a number. */
function isNewer(a, b) {
  const pa = parseVersion(a);
  const pb = parseVersion(b);
  if (!pa) return false;
  if (!pb) return true;
  return pa.date !== pb.date ? pa.date > pb.date : pa.n > pb.n;
}

/** The 'YYYY-MM-DD' a version carries. */
function versionDate(v) {
  const p = parseVersion(v);
  return p ? p.date : null;
}

function validEntry(e) {
  return !!e && !!parseVersion(e.version) && typeof e.sha256 === 'string' && e.sha256 !== ''
    && typeof e.last_updated === 'string' && e.last_updated !== '';
}

/** The terms + eula + privacy entries of a parsed index.json, or null when the response is not usable (a document dated after tomorrow counts as not usable). */
function pickDocuments(index, now = new Date()) {
  const latest = new Date(now.getTime() + DAY_MS).toISOString().slice(0, 10);
  const docs = index && Array.isArray(index.documents) ? index.documents : null;
  if (!docs) return null;
  const out = {};
  for (const name of DOCS) {
    const e = docs.find((d) => d && d.doc === name);
    if (!validEntry(e) || versionDate(e.version) > latest) return null;
    out[name] = { version: e.version, sha256: e.sha256, last_updated: e.last_updated };
  }
  return out;
}

/** Is `state` an acceptance record (every document accepted, with its version and sha256)? */
function acceptedVersions(state) {
  const ok = state && typeof state.acceptedAt === 'string'
    && DOCS.every((n) => state[n] && parseVersion(state[n].version) && typeof state[n].sha256 === 'string');
  return ok ? state : null;
}

/** Must the window be shown? A document that changed (sha256) AND is newer than the accepted version asks. */
function needsAcceptance(state, current) {
  const accepted = acceptedVersions(state);
  if (!accepted) return true;
  return DOCS.some((n) => current[n].sha256 !== accepted[n].sha256 && isNewer(current[n].version, accepted[n].version));
}

function readJson(readFile, file) {
  try { return JSON.parse(readFile(file)); } catch { return null; }
}

/**
 * deps: {
 *   fetchIndex()           → parsed index.json (may reject or return junk)
 *   readFile(path), writeFile(path, text)
 *   statePath, knownPath   — userData/eula-accepted.json, userData/legal-versions.json
 *   showWindow(current)    → Promise<boolean> (true = "I Agree")
 *   log
 * }
 * Returns ensure(): Promise<boolean> — true when the app may start.
 */
function createEulaGate({ fetchIndex, readFile, writeFile, statePath, knownPath, showWindow, log, now = () => new Date() }) {
  async function currentVersions() {
    try {
      const fetched = pickDocuments(await fetchIndex(), now());
      if (fetched) {
        try { writeFile(knownPath, JSON.stringify(fetched)); } catch (err) { log.warn(`[eula] could not save the versions: ${err.message}`); }
        return fetched;
      }
      log.warn('[eula] the legal index is not usable — using the last known versions');
    } catch (err) {
      log.warn(`[eula] the legal index could not be read (${err.message}) — using the last known versions`);
    }
    const known = readJson(readFile, knownPath) || {};
    return pickDocuments({ documents: DOCS.map((n) => ({ doc: n, ...known[n] })) }, now()) || BUNDLED;
  }

  return async function ensure() {
    const current = await currentVersions();
    if (!needsAcceptance(readJson(readFile, statePath), current)) return true;
    if (!(await showWindow(current))) return false;
    const state = { terms: current.terms, eula: current.eula, privacy: current.privacy, acceptedAt: now().toISOString() };
    try { writeFile(statePath, JSON.stringify(state)); } catch (err) { log.warn(`[eula] could not save the acceptance: ${err.message}`); }
    log.info(`[eula] accepted terms ${current.terms.version}, eula ${current.eula.version}, privacy ${current.privacy.version}`);
    return true;
  };
}

/** Reads the live index.json; rejects on a network error, a timeout, a non-2xx status or a body that is not JSON. */
async function fetchLegalIndex(fetchFn, url = LEGAL_INDEX_URL, timeoutMs = 3000) {
  const res = await fetchFn(url, { signal: AbortSignal.timeout(timeoutMs) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/**
 * Shows the EULA page in `win` and resolves true on "I Agree" and false on "Decline", when the window is closed,
 * or when the page cannot be loaded (nobody could answer: the app quits instead of waiting forever). Only the
 * window's own page can answer. After an agreement the window goes back to the splash (a failure there does not
 * undo the agreement). `loadEula(query)` / `loadSplash()` load the pages.
 */
async function showEulaWindow({ ipcMain, win, loadEula, loadSplash }, current) {
  const agreed = await new Promise((resolve) => {
    const finish = (answer) => {
      ipcMain.removeListener('eula-decision', onDecision);
      win.removeListener('closed', onClosed);
      resolve(answer);
    };
    const onClosed = () => finish(false);
    const onDecision = (event, decision) => {
      if (event && event.sender !== win.webContents) return; // a message from any other page is not an answer
      finish(decision === true);
    };
    ipcMain.on('eula-decision', onDecision);
    win.once('closed', onClosed);
    Promise.resolve(loadEula({ terms: current.terms.last_updated, eula: current.eula.last_updated, privacy: current.privacy.last_updated }))
      .catch(() => finish(false));
  });
  if (agreed) await Promise.resolve(loadSplash()).catch(() => {});
  return agreed;
}

module.exports = { LEGAL_INDEX_URL, fetchLegalIndex, showEulaWindow, BUNDLED, parseVersion, isNewer, pickDocuments, needsAcceptance, createEulaGate };
