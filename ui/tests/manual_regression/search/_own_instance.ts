import { type ChildProcess, spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { closeSync, mkdtempSync, openSync, realpathSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { expect } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { REPO_ROOT } from '../_shared/api';

// A throwaway backend + Vite with an empty home: the only projects are Flowpad's own, whatever the machine holds.
// Same backend setup as `tests/api/progress_report_fast.test.ts` ("per-type index SLO").
export type OwnInstance = {
  apiUrl: string;
  appUrl: string;
  /** Resolves once the instance serves. */
  ready: () => Promise<void>;
  stop: () => Promise<void>;
};

// Under the fixture's own 60s, so a failed start throws and the fixture still stops what it started.
const STARTUP_MS = 45_000;

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer().on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address() as { port: number };
      server.close(() => resolve(port));
    });
  });
}

/** `uv` and Vite both start children of their own, so end the whole tree. Resolves once the child has exited. */
async function killTree(child: ChildProcess): Promise<void> {
  if (child.pid === undefined || child.exitCode !== null || child.signalCode !== null) return;
  const exited = once(child, 'exit');
  // taskkill also fails when part of the tree has already exited, so its status says nothing.
  if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F']);
  else process.kill(-child.pid, 'SIGTERM');
  await exited;
}

function isolatedEnv(name: string, root: string, backendPort: number): NodeJS.ProcessEnv {
  // Nothing of the caller's instance (FLOW_INSTANCE=prod, its ports, its Claude home) may leak in.
  const inherited = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => !/^(FLOW|CLAUDE|VITE_|LOCAL_SERVER_PORT$)/.test(key)),
  );
  return {
    ...inherited,
    FLOW_INSTANCE: name,
    // USERPROFILE is what HOME is on Windows.
    HOME: root,
    USERPROFILE: root,
    FLOW_HOME: path.join(root, '.flow'),
    // Every place projects are discovered from must be the empty home.
    FLOWPAD_CLAUDE_HOME: path.join(root, '.claude'),
    CLAUDE_CONFIG_DIR: path.join(root, '.claude'),
    CODEX_HOME: path.join(root, '.codex'),
    FLOWPAD_COPILOT_HOME: path.join(root, '.copilot'),
    LOCAL_SERVER_PORT: String(backendPort),
    VITE_API_URL: `http://localhost:${backendPort}`,
    MINIHUB_RELOAD: 'False',
    FLOWPAD_SKIP_DOTENV: 'true',
    FLOWPAD_SKIP_LOCK: 'true',
    // As `scripts/instance_ctl.sh` sets them: no first-run popup over the page, no cross-port cookie gate.
    FLOWPAD_SKIP_FIRST_RUN_SETUP: 'true',
    FLOWPAD_COOKIE_GATE: 'off',
  };
}

export async function startOwnInstance(name: string): Promise<OwnInstance> {
  const root = realpathSync(mkdtempSync(path.join(tmpdir(), `flowpad-${name}-`)));
  const [backendPort, frontendPort] = [await freePort(), await freePort()];
  const apiUrl = `http://localhost:${backendPort}`;
  const appUrl = `http://localhost:${frontendPort}`;

  const env = isolatedEnv(name, root, backendPort);

  const children: ChildProcess[] = [];
  const start = (command: string, args: string[], cwd: string, log: string) => {
    const fd = openSync(path.join(tmpdir(), log), 'w');
    children.push(
      spawn(command, args, { cwd, env, stdio: ['ignore', fd, fd], detached: process.platform !== 'win32' }),
    );
    closeSync(fd);
  };
  const stop = async () => {
    await Promise.all(children.map(killTree));
    rmSync(root, { recursive: true, force: true });
  };

  start('uv', ['run', '-m', 'flow_sdk.server.run'], REPO_ROOT, `${name}.backend.log`);
  const ui = path.join(REPO_ROOT, 'ui');
  const vite = path.join(ui, 'node_modules', 'vite', 'bin', 'vite.js');
  start(process.execPath, [vite, '--port', String(frontendPort)], ui, `${name}.frontend.log`);

  const get = async (url: string) => (await fetch(url).catch(() => null))?.ok ?? false;
  const ready = async () => {
    await expect
      .poll(async () => (await get(`${apiUrl}/api/v1/graph/bootstrap`)) && (await get(appUrl)), {
        timeout: adjusted(STARTUP_MS),
        message: `instance '${name}' did not come up, see ${tmpdir()}/${name}.*.log`,
      })
      .toBe(true);
  };
  return { apiUrl, appUrl, ready, stop };
}
