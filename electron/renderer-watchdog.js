'use strict';

/*
 * A hung-renderer watchdog. The page beats once a second (preload.js, a timer on the renderer's main
 * thread); a render loop or any other busy main thread stops the beats — measured on the 2026-10-23
 * freeze, where the timers went silent within ~3 s of the loop starting while the backend stayed healthy.
 *
 * Silence alone is not a hang: a hidden, minimized or COVERED window, App Nap and system sleep throttle
 * timers (a covered window's page is `hidden` and its 1 s timer fires about once a minute — measured
 * 2026-12-02 on Electron 40, the cause of the 2026-12-01 restart loop). A page behind another window may
 * even get no time to run at all, so it cannot say it is hidden (2026-12-28: windows closed while the person
 * was elsewhere). So silence is counted only in the window the person is using (`inUse`), and is CONFIRMED by
 * `confirmProbes` consecutive failed probes (a script the renderer must run) before `onHang` fires; any probe
 * that answers, or any heartbeat that arrives while a probe waits, resets the clock.
 * Chromium's `unresponsive` signal goes through the same probes (`suspect`): a suspicion, not a verdict.
 *
 * A sleeping machine stops this watchdog too: when its own timer comes back more than `silenceMs` late, the
 * silence was the sleep's, and the count restarts from the wake. A page still frozen after it is caught as usual.
 *
 * `onHang` fires once per arming; the caller re-arms after the recovery load.
 */

const DEFAULT_SILENCE_MS = 10 * 1000;
const DEFAULT_PROBE_MS = 3 * 1000;
const DEFAULT_TICK_MS = 2 * 1000;
const DEFAULT_CONFIRM_PROBES = 2;

/**
 * @param {object} o
 * @param {() => boolean} o.inUse                  the person is using the window (focused, page not hidden)
 * @param {(timeoutMs: number) => Promise<boolean>} o.probe  true = the renderer answered in time
 * @param {(info: {silentMs: number, source: string, probes: Array<{ms: number|null}>}) => void} o.onHang
 * @param {(info: {afterMs: number}) => void} [o.onRecovered]  the page answered again after a failed probe: how long that took
 * @param {number} [o.silenceMs]
 * @param {number} [o.probeMs]
 * @param {number} [o.tickMs]
 * @param {number} [o.confirmProbes]  consecutive failed probes that confirm a hang
 * @param {() => number} [o.now]
 * @param {{setInterval: Function, clearInterval: Function}} [o.timers]
 */
function createRendererWatchdog({ inUse, probe, onHang, onRecovered, silenceMs = DEFAULT_SILENCE_MS, probeMs = DEFAULT_PROBE_MS, tickMs = DEFAULT_TICK_MS, confirmProbes = DEFAULT_CONFIRM_PROBES, now = Date.now, timers }) {
  const t = timers || { setInterval, clearInterval };
  let armed = false;
  let lastBeat = now();
  let probing = false;
  let suspected = null; // an outside signal ('unresponsive') asked for a probe now
  let failed = []; // this suspicion's probes, newest last: { ms } answered, { ms: null } no answer
  let handle = null;
  let lastRun = now(); // when this watchdog itself last ran

  function reset() { lastBeat = now(); failed = []; suspected = null; }
  /** The page is alive after all: a slow moment, whose length the log would otherwise never show. */
  function alive() {
    if (failed.length && onRecovered) onRecovered({ afterMs: now() - failed[0].at });
    reset();
  }

  function fire(source) {
    if (!armed) return;
    armed = false;
    onHang({ silentMs: now() - lastBeat, source, probes: failed.slice() });
  }

  /** True when this process did not run for longer than a hang takes to suspect: the machine slept. */
  function slept() {
    const gap = now() - lastRun;
    lastRun = now();
    return gap > silenceMs;
  }

  async function tick() {
    const woke = slept();
    if (woke) reset();
    if (!armed || probing || woke) return;
    // Out of use, the page may be throttled or not run: silence there proves nothing, and the clock restarts on return.
    if (!inUse()) { reset(); return; }
    if (!suspected && now() - lastBeat < silenceMs) return;
    probing = true;
    const t0 = now();
    let answered = false;
    try { answered = await probe(probeMs); } catch { answered = false; }
    probing = false;
    if (slept() || !inUse()) { reset(); return; } // the machine slept, or the person left, while the probe waited
    if (!armed) return;
    // A heartbeat that arrived while the probe waited proves the page alive, even when the probe itself
    // did not answer in time: a slow page is not a hung one, so the kill is cancelled.
    if (answered || lastBeat > t0) { alive(); return; }
    failed.push({ ms: null, at: t0 });
    if (failed.length >= confirmProbes) fire(suspected || 'heartbeat');
  }

  return {
    /** The page's heartbeat arrived. */
    beat() { if (!probing) alive(); else lastBeat = now(); },
    /** Start watching (after the app UI has loaded). */
    arm() {
      armed = true;
      reset();
      lastRun = now();
      if (handle === null) handle = t.setInterval(() => void tick(), tickMs);
    },
    /** Stop counting (recovery in progress, quitting). */
    disarm() { armed = false; },
    /** Another signal (Chromium's `unresponsive`) suspects a hang: probe it on the next ticks. */
    suspect(source) { if (armed) suspected = source; },
    stop() {
      armed = false;
      if (handle !== null) { t.clearInterval(handle); handle = null; }
    },
    /** For tests. */
    _tick: tick,
  };
}

module.exports = { createRendererWatchdog };
