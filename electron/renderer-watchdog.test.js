'use strict';

/*
 * Tests for ./renderer-watchdog.js — silence while in use, confirmed by consecutive failed probes, is a hang.
 * Run: `node electron/renderer-watchdog.test.js` (exits non-zero on failure).
 */

const assert = require('assert');
const { createRendererWatchdog } = require('./renderer-watchdog');

let passed = 0;
const eq = (a, b, m) => { assert.deepStrictEqual(a, b, m); passed++; };

function make({ probeAnswers = false, inUse = () => true } = {}) {
  let clock = 0;
  const hangs = [];
  const recovered = [];
  const probes = [];
  const wd = createRendererWatchdog({
    inUse,
    probe: async (ms) => { probes.push(ms); return Array.isArray(probeAnswers) ? probeAnswers.shift() : probeAnswers; },
    onHang: (i) => hangs.push(i),
    onRecovered: (i) => recovered.push(i),
    silenceMs: 10, probeMs: 3, now: () => clock,
    timers: { setInterval: () => 1, clearInterval: () => {} },
  });
  // Time passes with the watchdog's timer running, as it does while the machine is awake; in `sleep` it does not run.
  const advance = async (ms) => {
    for (; ms > 9; ms -= 9) { clock += 9; await wd._tick(); }
    clock += ms;
  };
  return { wd, hangs, recovered, probes, advance, sleep: (ms) => { clock += ms; } };
}

(async () => {
  {
    const { wd, hangs, advance } = make();
    wd.arm();
    for (let i = 0; i < 5; i++) { await advance(4); wd.beat(); await wd._tick(); }
    eq(hangs.length, 0, 'beating renderer is never hung');
  }
  {
    const { wd, hangs, probes, advance } = make();
    wd.arm();
    await advance(11); await wd._tick();
    eq(probes, [3], 'silence past the threshold is probed');
    eq(hangs.length, 0, 'one failed probe is not yet a hang');
    await advance(2); await wd._tick();
    eq(hangs.map((h) => h.source), ['heartbeat'], 'a second failed probe confirms the hang');
    eq(hangs[0].probes.length, 2, 'the hang carries its failed probes');
    await advance(11); await wd._tick();
    eq(hangs.length, 1, 'fires once per arming');
    wd.arm(); await advance(11); await wd._tick(); await advance(2); await wd._tick();
    eq(hangs.length, 2, 're-armed after recovery, it watches again');
  }
  {
    const { wd, hangs, recovered, advance } = make({ probeAnswers: [false, true] });
    wd.arm(); await advance(11); await wd._tick(); await advance(2); await wd._tick();
    eq(hangs.length, 0, 'a slow moment (one failed probe, then an answer) is not a hang');
    eq(recovered, [{ afterMs: 2 }], 'and how long it took to answer again is reported, once');
    await advance(11); await wd._tick();
    eq(hangs.length, 0, 'an answer resets the failed-probe count');
  }
  {
    const { wd, hangs, advance } = make({ probeAnswers: true });
    wd.arm();
    await advance(11); await wd._tick();
    eq(hangs.length, 0, 'a probe that answers is throttling, not a hang');
  }
  {
    let inUse = false;
    const { wd, hangs, probes, advance } = make({ inUse: () => inUse });
    wd.arm();
    await advance(60); await wd._tick();
    eq([hangs.length, probes.length], [0, 0], 'out of use, silence is not counted');
    inUse = true; await advance(5); await wd._tick();
    eq(hangs.length, 0, 'the clock restarts when the person comes back');
    for (let i = 0; i < 4; i++) { await advance(2); await wd._tick(); }
    eq(hangs.length, 1, 'a page still stuck after that is a hang');
  }
  {
    const { wd, hangs, advance } = make();
    wd.suspect('unresponsive');
    await wd._tick();
    eq(hangs.length, 0, 'not armed: an outside signal is ignored');
    wd.arm(); wd.suspect('unresponsive'); await wd._tick(); await advance(2); await wd._tick();
    eq(hangs.map((h) => h.source), ['unresponsive'], 'Chromium unresponsive is probed at once, and confirmed by failed probes');
    wd.disarm(); wd.suspect('unresponsive'); await wd._tick();
    eq(hangs.length, 1, 'disarmed during recovery');
  }
  {
    const { wd, hangs, probes } = make({ probeAnswers: true });
    wd.arm(); wd.suspect('unresponsive'); await wd._tick();
    eq([probes.length, hangs.length], [1, 0], 'unresponsive with an answering page is not a hang');
  }
  {
    // The person leaves while the last probe waits.
    const answers = [true, true, true, false];
    const { wd, hangs, probes } = make({ inUse: () => answers.shift() });
    wd.arm(); wd.suspect('unresponsive'); await wd._tick(); await wd._tick();
    eq([hangs.length, probes.length], [0, 2], 'a window left during the last probe is not killed');
  }
  {
    // A slow but alive page: the probes time out, but heartbeats keep arriving while they wait.
    let clock = 0;
    const hangs = [];
    let wd;
    wd = createRendererWatchdog({
      inUse: () => true,
      probe: async () => { clock += 1; wd.beat(); return false; }, // a beat lands mid-probe
      onHang: (i) => hangs.push(i),
      silenceMs: 10, probeMs: 3, now: () => clock,
      timers: { setInterval: () => 1, clearInterval: () => {} },
    });
    wd.arm();
    for (let i = 0; i < 5; i++) { clock += 9; await wd._tick(); clock += 2; await wd._tick(); }
    eq(hangs.length, 0, 'a heartbeat during a failed probe cancels the kill');
  }
  {
    const { wd, hangs, probes, advance, sleep } = make();
    wd.arm();
    await advance(2); await wd._tick();
    sleep(600); await wd._tick(); await advance(2); await wd._tick();
    eq([hangs.length, probes.length], [0, 0], 'time asleep is not silence');
    for (let i = 0; i < 6; i++) { await advance(2); await wd._tick(); }
    eq(hangs.map((h) => h.silentMs), [12], 'a page frozen since the wake is a hang, counted from the wake');
  }
  {
    // The machine sleeps while a probe waits.
    let clock = 0;
    let sleep = 600;
    const hangs = [];
    const wd = createRendererWatchdog({
      inUse: () => true,
      probe: async () => { clock += sleep; sleep = 0; return false; },
      onHang: (i) => hangs.push(i),
      silenceMs: 10, probeMs: 3, now: () => clock,
      timers: { setInterval: () => 1, clearInterval: () => {} },
    });
    wd.arm(); wd.suspect('unresponsive'); await wd._tick(); clock += 2; await wd._tick();
    eq(hangs.length, 0, 'a probe that timed out across a sleep does not count');
  }
  console.log(`renderer-watchdog: ${passed} passed`);
})().catch((e) => { console.error(e); process.exit(1); });
