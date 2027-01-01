#!/usr/bin/env node
// One real browser per Flowpad instance, driven through the chrome-devtools CLI
// (the CLI face of Chrome DevTools MCP). Node only — the CLI needs Node anyway —
// so the same script runs from bash, Git Bash and PowerShell on macOS, Linux and
// Windows. Every command prints what it did.
//
// The agent profile's window is Flowpad's internal browser. Flowpad owns it: this
// script starts, finds, raises and closes it only through `flow browser window`,
// and keeps nothing about it. What it keeps is its own chrome-devtools session.
//
//   browser start          launch the user's installed Chrome (or Edge) on the agent profile
//   browser start --real   attach to the user's own running Chrome (consent flow)
//   browser run <tool> …   run one chrome-devtools tool in this instance's session
//   browser front          ask Flowpad to bring the agent's browser window forward
//   browser status         print mode, browser, pid, port, session
//   browser stop           end the session; closes the agent's browser window, never the user's own
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const WIN = process.platform === 'win32';
const MAC = process.platform === 'darwin';
const INSTANCE = process.env.FLOW_INSTANCE || 'prod';
const BASE = path.join(os.homedir(), '.flow', 'instances', INSTANCE, 'browser');
// This script's own: which browser it is attached to (`agent` | `real`) and its chrome-devtools session.
const STATE = path.join(BASE, 'skill.json');
fs.mkdirSync(BASE, { recursive: true });

const fail = (code, ...lines) => { for (const l of lines) console.error(l); process.exit(code); };
const readState = () => { try { return JSON.parse(fs.readFileSync(STATE, 'utf8')); } catch { return {}; } };
const saveState = s => fs.writeFileSync(STATE, JSON.stringify(s, null, 2));
let state = readState();

// The chrome-devtools CLI is installed by Flowpad's `browser-setup` wizard
// (`npm install -g chrome-devtools-mcp`). On Windows npm installs a .cmd shim,
// which only a shell can run, so there the call is ONE quoted command line
// (handing an args array to a shell is deprecated: Node does not escape it).
const SETUP = 'run `flow wizard run browser-setup` -- it asks the user before installing Node.js, the chrome-devtools CLI and a browser -- then start again';
const cliInstalled = () => spawnSync(WIN ? 'where.exe' : 'which', ['chrome-devtools'], { stdio: 'ignore' }).status === 0;
function cli(args, opts = {}) {
  if (!cliInstalled()) fail(8, 'NEEDS_SETUP: the chrome-devtools CLI is not installed.', `  ${SETUP}`);
  if (!WIN) return spawnSync('chrome-devtools', args, { encoding: 'utf8', ...opts });
  const line = ['chrome-devtools', ...args].map(a => (/[\s"&|<>^()]/.test(a) ? `"${a.replace(/"/g, '\\"')}"` : a)).join(' ');
  return spawnSync(line, { shell: true, encoding: 'utf8', ...opts });
}

// Flowpad's internal browser window, through its one entry point. Answers
// `{up, pid, port, browser, was_up}` (`was_up`: it ran before this change); a refusal exits with
// the code the caller acts on.
const WINDOW_EXIT = { NO_BROWSER: 2, BROWSER_DID_NOT_START: 3 };
function flowWindow(change) {
  const r = WIN
    ? spawnSync(`flow browser window ${change}`, { shell: true, encoding: 'utf8' })
    : spawnSync('flow', ['browser', 'window', change], { encoding: 'utf8' });
  const last = text => { try { return JSON.parse((text ?? '').trim().split('\n').pop()); } catch { return null; } };
  if (r.status === 0) return last(r.stdout) ?? {};
  const refused = last(r.stderr) ?? {};
  fail(WINDOW_EXIT[refused.error_code] ?? 3, `${refused.error_code ?? 'WINDOW_FAILED'}: ${refused.error ?? (r.stderr || 'the `flow` command did not answer')}`,
    ...(refused.error_code === 'NO_BROWSER' ? [`  ${SETUP}`] : []));
}

// Chrome's own data dir — where --autoConnect looks for DevToolsActivePort.
function userChromeDir() {
  if (MAC) return path.join(os.homedir(), 'Library/Application Support/Google/Chrome');
  if (WIN) return path.join(process.env.LOCALAPPDATA ?? '', 'Google', 'Chrome', 'User Data');
  return path.join(process.env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config'), 'google-chrome');
}

// `chrome-devtools start` RESTARTS a running daemon, which would cut off another
// agent mid-call on the same session — so start only when none is running.
function startDaemon(connectArgs) {
  if (/is running/.test(cli(['status', '--sessionId', state.session]).stdout ?? '')) return;
  const r = cli(['start', ...connectArgs, '--sessionId', state.session, '--no-usage-statistics', '--no-performance-crux']);
  if (r.status !== 0) fail(6, 'DAEMON_FAILED:', r.stdout ?? '', r.stderr ?? '');
}

function startAgent() {
  const now = flowWindow('start');
  console.log(`${now.was_up ? 'reusing' : 'launched'} agent browser ${now.browser} pid=${now.pid} port=${now.port}`);
  state = { mode: 'agent', session: state.mode === 'agent' && state.session ? state.session : randomUUID() };
  saveState(state);
  startDaemon(['--browserUrl', `http://127.0.0.1:${now.port}`]);
  console.log(`session=${state.session} ready`);
}

function copyToClipboard(text) {
  const tool = MAC ? ['pbcopy', []] : WIN ? ['clip', []] : ['xclip', ['-selection', 'clipboard']];
  return spawnSync(WIN ? 'clip.exe' : tool[0], tool[1], { input: text }).status === 0;
}

function startReal() {
  if (!fs.existsSync(userChromeDir())) fail(7,
    "NO_CHROME: Google Chrome is not installed for this user, and attaching works only with Chrome.",
    '  Tell the user, and offer the agent profile (browser start) instead.');
  if (!fs.existsSync(path.join(userChromeDir(), 'DevToolsActivePort'))) {
    const copied = copyToClipboard('chrome://inspect/#remote-debugging');
    fail(4, "NEEDS_USER: remote debugging is off in the user's Chrome (or Chrome is not running).",
      '  Ask the user to: open their Chrome, paste chrome://inspect/#remote-debugging',
      `  into the address bar${copied ? ' (it is on the clipboard)' : ''}, turn remote debugging on,`,
      '  then say so. Chrome will then show an Allow dialog for them to click.');
  }
  state = { mode: 'real', session: randomUUID() };
  saveState(state);
  startDaemon(['--autoConnect']);
  console.log(`session=${state.session} attached to the user's Chrome (they must click Allow in Chrome)`);
}

function front() {
  if (state.mode !== 'agent' || !flowWindow('status').up) fail(1, `nothing to bring forward (mode=${state.mode ?? 'none'}); ask the user to switch to the window`);
  const now = flowWindow('front');
  console.log(`focus requested for agent browser pid=${now.pid}; the OS may keep a full-screen app in front, so confirm with the user`);
}

const [cmd, ...rest] = process.argv.slice(2);
switch (cmd) {
  case 'start':
    if (rest[0] === '--real') startReal(); else startAgent();
    break;
  case 'run': {
    if (!state.session) fail(5, "NOT_STARTED: run 'browser start' first");
    const r = cli([...rest, '--sessionId', state.session], { stdio: 'inherit' });
    process.exit(r.status ?? 1);
  }
  case 'front': front(); break;
  case 'status': {
    const now = state.mode === 'agent' ? flowWindow('status') : {};
    console.log(`mode=${state.mode ?? 'none'} browser=${now.browser ?? ''} pid=${now.pid ?? ''} port=${now.port ?? ''} session=${state.session ?? ''}`);
    if (state.session) process.stdout.write(cli(['status', '--sessionId', state.session]).stdout ?? '');
    break;
  }
  case 'stop':
    if (state.session) cli(['stop', '--sessionId', state.session]);
    if (state.mode === 'agent' && flowWindow('stop').was_up) console.log('closed agent browser');
    fs.rmSync(STATE, { force: true });
    console.log('stopped');
    break;
  default:
    console.log(fs.readFileSync(new URL(import.meta.url), 'utf8').split('\n').slice(1, 13).map(l => l.replace(/^\/\/ ?/, '')).join('\n'));
    process.exit(1);
}
