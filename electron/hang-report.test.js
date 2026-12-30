'use strict';

/*
 * Tests for ./hang-report.js — the report carries visibility, heartbeat gaps and the machine's processes,
 * and a failing source is recorded as its error instead of breaking the report.
 * Run: `node electron/hang-report.test.js` (exits non-zero on failure).
 */

const assert = require('assert');
const { collectFailureReport, describeHang, listTopProcesses, parseTasklist, parsePs, summarizeProcesses, readProcessMemory, readMacSwap } = require('./hang-report');

let passed = 0;
const eq = (a, b, m) => { assert.deepStrictEqual(a, b, m); passed++; };
const ok = (v, m) => { assert.ok(v, m); passed++; };

const wc = {
  getURL: () => 'http://localhost:9007/', getTitle: () => 'Flowpad', getOSProcessId: () => 42,
  mainFrame: { collectJavaScriptCallStack: async () => 'at loop (app.js:1)' },
  navigationHistory: { getActiveIndex: () => 0, getAllEntries: () => [{ url: 'http://localhost:9007/' }] },
};
const app = { getAppMetrics: () => [], getVersion: () => '0.0.0' };

(async () => {
  eq(parseTasklist('"chrome.exe","1234","Console","1","1,234,567 K"\r\n"claude.exe","88","Console","1","400.000 K"\r\n'),
    [{ name: 'chrome.exe', pid: 1234, memKB: 1234567 }, { name: 'claude.exe', pid: 88, memKB: 400000 }],
    'tasklist CSV with either thousands separator');
  eq(parsePs('  101  2048 /usr/bin/node\n  7 10 claude\n'),
    [{ name: 'node', pid: 101, memKB: 2048 }, { name: 'claude', pid: 7, memKB: 10 }], 'ps lines');

  const s = summarizeProcesses([
    { name: 'claude', pid: 1, memKB: 500 }, { name: 'claude', pid: 2, memKB: 300 },
    { name: 'node.exe', pid: 3, memKB: 900 }, { name: 'other', pid: 4, memKB: 50 },
  ], 2);
  eq(s.top.map((p) => p.pid), [3, 1], 'top by memory');
  eq(s.families.claude, { count: 2, memKB: 800 }, 'claude family counted');
  eq(s.total, 4, 'total processes');

  const real = await listTopProcesses();
  ok(real.total > 0 && real.top.length > 0 && real.top[0].memKB >= real.top[real.top.length - 1].memKB,
    'this machine\'s real process list is read and sorted');

  const report = await collectFailureReport({
    kind: 'hang', detail: { source: 'heartbeat', silentMs: 14000, probes: [{ ms: null }, { ms: null }] },
    webContents: wc, app, redactUrl: (u) => u,
    watch: { visibility: { page: 'visible', since: 't0', windowVisible: true }, heartbeatGaps: [1000, 13000], unresponsiveAt: null },
    topProcesses: async () => ({ top: [], families: {}, total: 0 }),
  });
  eq(report.visibility.page, 'visible', 'visibility recorded');
  eq(report.heartbeatGaps, [1000, 13000], 'heartbeat gaps recorded');
  eq(report.detail.probes.length, 2, 'probes recorded');
  eq(report.machineProcesses.total, 0, 'machine processes recorded');

  const broken = await collectFailureReport({
    kind: 'hang', detail: {}, webContents: wc, app, redactUrl: (u) => u,
    topProcesses: async () => { throw new Error('tasklist missing'); },
  });
  eq(broken.machineProcesses, { error: 'tasklist missing', lastSample: null }, 'a failing source becomes its error');
  const lastProcesses = { at: 't0', top: [], families: {}, total: 7 };
  const sampled = await collectFailureReport({
    kind: 'hang', detail: {}, webContents: wc, app, redactUrl: (u) => u, lastProcesses,
    topProcesses: async () => { throw new Error('too slow'); },
  });
  eq(sampled.machineProcesses, { error: 'too slow', lastSample: lastProcesses }, 'the last sample stands in, beside the reason');
  eq([broken.visibility, broken.heartbeatGaps], [null, null], 'no watch data → null, not a throw');

  // The window's memory, in and out of RAM, read the way each system gives it.
  const says = (stdout) => (_cmd, _args, _opts, cb) => cb(null, stdout);
  eq(await readProcessMemory(7, { platform: 'darwin', run: says('Processes: 900 total\n\nMEM   CMPRS PAGEINS FAULTS\n1741M 677M+ 8172    8657724\n') }),
    { inRamKB: (1741 - 677) * 1024, outOfRamKB: 677 * 1024, pageIns: 8172, pageFaults: 8657724 }, 'macOS: compressed memory is out of RAM');
  eq(await readProcessMemory(7, { platform: 'win32', run: says('{"WorkingSetSize":104857600,"PrivatePageCount":1073741824,"PageFaults":4242}') }),
    { inRamKB: 102400, outOfRamKB: 1048576 - 102400, pageFaults: 4242 }, 'Windows: private memory outside the working set');
  eq(await readProcessMemory(7, { platform: 'linux', readFile: () => 'Name:\tx\nVmRSS:\t   2048 kB\nVmSwap:\t    512 kB\n' }),
    { inRamKB: 2048, outOfRamKB: 512 }, 'Linux: swap');
  eq(await readMacSwap({ run: says('total = 36864.00M  used = 35612.94M  free = 1251.06M  (encrypted)\n') }),
    { totalMB: 36864, usedMB: 35613, freeMB: 1251 }, 'macOS swap');

  const fuller = await collectFailureReport({
    kind: 'hang', detail: {}, webContents: wc, app, redactUrl: (u) => u, flowpad: { version: '1.2.3', bundle: 'index-abc.js' },
    more: { rendererMemory: async () => ({ inRamKB: 1, outOfRamKB: 2 }), terminalOutput: async () => { throw new Error('refused'); } },
  });
  eq([fuller.rendererMemory, fuller.terminalOutput, fuller.flowpad],
    [{ inRamKB: 1, outOfRamKB: 2 }, { error: 'refused' }, { version: '1.2.3', bundle: 'index-abc.js' }],
    'further sources are stored under their names, a failing one as its error');

  // Every hang says what the page was doing: its stack, or why there is none (two freezes of 2026-12-28 said neither).
  const hangWith = (collectJavaScriptCallStack) => collectFailureReport({
    kind: 'hang', detail: {}, webContents: { ...wc, mainFrame: { collectJavaScriptCallStack } }, redactUrl: (u) => u,
    app: { ...app, getAppMetrics: () => [{ pid: 42, type: 'Tab', cpu: { percentCPUUsage: 98.7 } }] },
  });
  const [ran, unread, silent] = await Promise.all([
    hangWith(async () => '\n    at loop (app.js:1)\n    at tick (app.js:2)'),
    hangWith(async () => undefined),
    hangWith(() => new Promise(() => {})),
  ]);
  eq(describeHang(ran), 'top of stack: at loop (app.js:1) | at tick (app.js:2); page CPU 99%', 'the stack and the CPU');
  ok(/could not be read/.test(JSON.parse(JSON.stringify(unread)).jsCallStack.error), 'an empty answer survives as its reason');
  ok(/^no stack: no JavaScript ran .*; page CPU 99%$/.test(describeHang(silent)), 'no answer = no JavaScript ran');

  console.log(`hang-report: ${passed} passed`);
})().catch((e) => { console.error(e); process.exit(1); });
