'use strict';

/*
 * A hung or crashed window leaves a report for later analysis: one JSON file per event under
 * `<main_desktop logs>/renderer-failures/`, named by time and kind, plus a log line naming it. Everything
 * the main process can still see goes in — the renderer's JS call stack (taken from the live, busy
 * renderer before it is killed), every process's CPU / memory, the window's history, the backend's
 * answer, and the crash reason — so the next freeze is diagnosed from the file, not reproduced.
 *
 * Collection never throws and never waits long: each source is bounded and a failed source is recorded
 * as its error instead.
 */

const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');

const KEEP = 30; // newest reports kept; older ones are pruned on write

/** Run `fn`, bounded to `ms`; its result, `onTimeout` when it does not answer in time, or `{ error }`. */
async function bounded(fn, ms, onTimeout = { error: `no answer within ${ms} ms` }) {
  let timer;
  try {
    return await Promise.race([
      Promise.resolve().then(fn),
      new Promise((resolve) => { timer = setTimeout(() => resolve(onTimeout), ms); }),
    ]);
  } catch (err) {
    return { error: String((err && err.message) || err) };
  } finally {
    clearTimeout(timer);
  }
}

// Electron's call never answers when no JavaScript runs, and answers nothing when it could not read the stack.
const NO_JS_RAN = 'no JavaScript ran within 3000 ms: the page was inside the browser engine, or waiting';
const NO_STACK = 'JavaScript was running, but its stack could not be read';
const stackOrWhy = (stack) => (typeof stack === 'string' && stack.trim() ? stack : { error: NO_STACK });

/** What the page was doing, in one line for the log: the top of its stack or why there is none, and its CPU. */
function describeHang({ jsCallStack, processes, rendererPid }) {
  const stack = typeof jsCallStack === 'string'
    ? `top of stack: ${jsCallStack.trim().split('\n').slice(0, 3).map((l) => l.trim()).join(' | ')}`
    : `no stack: ${(jsCallStack && jsCallStack.error) || 'not collected'}`;
  const page = Array.isArray(processes) && processes.find((p) => p.pid === rendererPid);
  return page && typeof page.cpuPercent === 'number' ? `${stack}; page CPU ${Math.round(page.cpuPercent)}%` : stack;
}

/**
 * @param {object} o
 * @param {'hang'|'crash'} o.kind
 * @param {object} o.detail          what detected it (source, silentMs) or the crash details (reason, exitCode)
 * @param {Electron.WebContents} o.webContents
 * @param {Electron.App} o.app
 * @param {(url: string) => string} o.redactUrl
 * @param {() => Promise<object>} [o.backendHealth]
 * @param {object} [o.watch]   what main saw before the failure: { visibility, heartbeatGaps, unresponsiveAt }
 * @param {() => Promise<object>} [o.topProcesses]  the machine's biggest processes (see listTopProcesses)
 * @param {object} [o.lastProcesses]  an earlier listing with its `at`: kept beside the error when the fresh one fails
 * @param {Record<string, () => Promise<object>>} [o.more]  further sources, each stored under its own name
 *   (rendererMemory, swap, terminalOutput): asked together, each bounded like the rest
 * @param {object} [o.flowpad]  what the page last said about itself: { version, bundle, page: its last health sample }
 */
async function collectFailureReport({ kind, detail, webContents: wc, app, redactUrl, backendHealth, watch, topProcesses, lastProcesses, more = {}, flowpad = null }) {
  // Metrics first: the CPU numbers belong to the moment of the failure, not to after the waits below. Each is the
  // share since the previous getAppMetrics() call -- the watchdog's last probe, so it covers the silence itself.
  const processes = safe(() => app.getAppMetrics().map((m) => ({
    pid: m.pid, type: m.type, name: m.name, cpuPercent: m.cpu && m.cpu.percentCPUUsage,
    workingSetKB: m.memory && m.memory.workingSetSize, peakWorkingSetKB: m.memory && m.memory.peakWorkingSetSize,
  })));
  const names = Object.keys(more);
  const [jsCallStack, backend, machineProcesses, ...extra] = await Promise.all([
    // Only a live renderer has a stack; a crashed one has none.
    kind === 'hang' ? bounded(() => wc.mainFrame.collectJavaScriptCallStack().then(stackOrWhy), 3000, { error: NO_JS_RAN }) : null,
    backendHealth ? bounded(backendHealth, 3000) : null,
    topProcesses ? bounded(topProcesses, 3000) : null,
    ...names.map((n) => bounded(more[n], 3000)),
  ]);
  return {
    ...Object.fromEntries(names.map((n, i) => [n, extra[i]])),
    flowpad,
    kind,
    at: new Date().toISOString(),
    detail,
    url: safe(() => redactUrl(wc.getURL())),
    title: safe(() => wc.getTitle()),
    rendererPid: safe(() => wc.getOSProcessId()),
    versions: { app: safe(() => app.getVersion()), electron: process.versions.electron, chrome: process.versions.chrome, node: process.versions.node },
    platform: `${process.platform} ${process.arch}`,
    uptimeSec: Math.round(process.uptime()),
    systemMemory: safe(() => process.getSystemMemoryInfo()),
    history: safe(() => {
      const h = wc.navigationHistory;
      return { active: h.getActiveIndex(), entries: h.getAllEntries().map((e) => redactUrl(e.url)) };
    }),
    jsCallStack,
    processes,
    backend,
    // Was the page really on screen, did it answer, and what was the machine doing — the questions the
    // 2026-12-01 reports could not answer (a covered window, a low-memory machine).
    visibility: watch ? watch.visibility : null,
    heartbeatGaps: watch ? watch.heartbeatGaps : null,
    unresponsiveAt: watch ? watch.unresponsiveAt : null,
    // A machine short of memory is the one that cannot list its processes in time: the last sample still names them.
    machineProcesses: machineProcesses && machineProcesses.error
      ? { ...machineProcesses, lastSample: lastProcesses || null } : machineProcesses,
  };
}

function safe(fn) {
  try { return fn(); } catch (err) { return { error: String((err && err.message) || err) }; }
}

/** Write `report` into `dir`, prune old ones; returns the file path (or null when the disk refused). */
function writeFailureReport(dir, report) {
  try {
    fs.mkdirSync(dir, { recursive: true });
    const file = path.join(dir, `${report.at.replace(/[:.]/g, '-')}_${report.kind}.json`);
    fs.writeFileSync(file, JSON.stringify(report, null, 2));
    const all = fs.readdirSync(dir).filter((f) => f.endsWith('.json')).sort();
    for (const old of all.slice(0, Math.max(0, all.length - KEEP))) fs.rmSync(path.join(dir, old), { force: true });
    return file;
  } catch {
    return null;
  }
}

const TOP_N = 10;
const COUNTED = ['claude', 'node', 'python', 'electron', 'flowpad', 'chrome'];

/** `tasklist /fo csv /nh` lines → [{ name, pid, memKB }]. Memory is "123,456 K" (locale separators vary). */
function parseTasklist(text) {
  const out = [];
  for (const line of String(text).split(/\r?\n/)) {
    const cols = line.match(/"([^"]*)"/g);
    if (!cols || cols.length < 5) continue;
    const v = cols.map((c) => c.slice(1, -1));
    const memKB = parseInt(v[4].replace(/[^0-9]/g, ''), 10);
    if (Number.isFinite(memKB)) out.push({ name: v[0], pid: parseInt(v[1], 10), memKB });
  }
  return out;
}

/** `ps -axo pid=,rss=,comm=` lines → [{ name, pid, memKB }]. */
function parsePs(text) {
  const out = [];
  for (const line of String(text).split('\n')) {
    const m = line.trim().match(/^(\d+)\s+(\d+)\s+(.+)$/);
    if (m) out.push({ name: path.basename(m[3]), pid: +m[1], memKB: +m[2] });
  }
  return out;
}

/** The biggest processes by memory, plus how many processes (and how much memory) each known family holds. */
function summarizeProcesses(list, n = TOP_N) {
  const top = list.slice().sort((a, b) => b.memKB - a.memKB).slice(0, n);
  const families = {};
  for (const p of list) {
    const fam = COUNTED.find((f) => p.name.toLowerCase().includes(f));
    if (!fam) continue;
    families[fam] = families[fam] || { count: 0, memKB: 0 };
    families[fam].count++; families[fam].memKB += p.memKB;
  }
  return { top, families, total: list.length };
}

/** The machine's processes (not only Electron's), summarized. Rejects on a failed command; callers bound it. */
function listTopProcesses({ platform = process.platform, run = execFile } = {}) {
  const [cmd, args, parse] = platform === 'win32'
    ? ['tasklist', ['/fo', 'csv', '/nh'], parseTasklist]
    : ['ps', ['-axo', 'pid=,rss=,comm='], parsePs];
  return new Promise((resolve, reject) => {
    run(cmd, args, { windowsHide: true, maxBuffer: 8 * 1024 * 1024, timeout: 3000 }, (err, stdout) => {
      if (err) return reject(err);
      resolve(summarizeProcesses(parse(stdout)));
    });
  });
}

/** "1741M", "677M+", "512K", "2G" (top's sizes) → KB; null when it is not a size. */
function sizeKB(text) {
  const m = String(text).match(/^(\d+(?:\.\d+)?)([BKMG])?[+-]?$/);
  return m ? Math.round(+m[1] * { B: 1 / 1024, K: 1, M: 1024, G: 1024 * 1024 }[m[2] || 'B']) : null;
}

function exec(run, cmd, args) {
  return new Promise((resolve, reject) => {
    run(cmd, args, { windowsHide: true, timeout: 3000 }, (err, stdout) => (err ? reject(err) : resolve(String(stdout))));
  });
}

/**
 * How much of one process is in RAM and how much the system moved out of it — a window that is mostly
 * out of RAM stalls when it runs again (2026-12-28). `inRamKB` and `outOfRamKB` mean the same on every
 * platform; what "out" is made of differs: compressed memory (macOS), private memory outside the
 * working set (Windows), swap (Linux).
 */
async function readProcessMemory(pid, { platform = process.platform, run = execFile, readFile = fs.readFileSync } = {}) {
  if (platform === 'darwin') {
    const out = await exec(run, 'top', ['-l', '1', '-pid', String(pid), '-stats', 'mem,cmprs,pageins,faults']);
    const [mem, cmprs, pageIns, pageFaults] = out.trim().split('\n').pop().trim().split(/\s+/);
    const total = sizeKB(mem); const out_ = sizeKB(cmprs);
    if (total === null || out_ === null) throw new Error(`unreadable top line: ${mem} ${cmprs}`);
    return { inRamKB: total - out_, outOfRamKB: out_, pageIns: +pageIns, pageFaults: +pageFaults };
  }
  if (platform === 'win32') {
    const ps = `Get-CimInstance Win32_Process -Filter "ProcessId=${+pid}" | Select-Object WorkingSetSize,PrivatePageCount,PageFaults | ConvertTo-Json -Compress`;
    const p = JSON.parse(await exec(run, 'powershell', ['-NoProfile', '-NonInteractive', '-Command', ps]));
    const kb = (bytes) => Math.round(Number(bytes) / 1024);
    return { inRamKB: kb(p.WorkingSetSize), outOfRamKB: Math.max(0, kb(p.PrivatePageCount) - kb(p.WorkingSetSize)), pageFaults: +p.PageFaults };
  }
  const status = String(readFile(`/proc/${+pid}/status`, 'utf8'));
  const field = (name) => { const m = status.match(new RegExp(`^${name}:\\s+(\\d+) kB`, 'm')); return m ? +m[1] : null; };
  return { inRamKB: field('VmRSS'), outOfRamKB: field('VmSwap') };
}

/** macOS swap, which Electron does not report there ("total = 36864.00M  used = 35612.94M  free = 1251.06M"). */
async function readMacSwap({ run = execFile } = {}) {
  const out = await exec(run, 'sysctl', ['-n', 'vm.swapusage']);
  const mb = (name) => { const m = out.match(new RegExp(`${name} = ([\\d.]+)M`)); return m ? Math.round(+m[1]) : null; };
  return { totalMB: mb('total'), usedMB: mb('used'), freeMB: mb('free') };
}

module.exports = {
  bounded, collectFailureReport, describeHang, writeFailureReport, listTopProcesses, parseTasklist, parsePs, summarizeProcesses,
  readProcessMemory, readMacSwap,
};
