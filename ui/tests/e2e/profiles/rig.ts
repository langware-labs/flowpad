import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * A throwaway default profile: instance `prod` in a temp home, on its own port, signed in to the
 * local hub as user A. Profiles it adds sign in as the hub's local user (the hub's no-popup
 * sign-in), so "a different account" and "the same account again" both happen without a browser.
 */

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../..');
export const HUB = process.env.PROFILES_HUB_URL || 'http://localhost:8093';
export const PORT = Number(process.env.PROFILES_BE_PORT || 6450);
export const USER_A = process.env.PROFILES_USER_A || 'dev-5@local.test';
const PASSWORD_A = process.env.PROFILES_USER_A_PW || 'dev-5-pw-1234';
const PYTHON = process.env.PROFILES_PYTHON || path.join(REPO, '.venv', 'bin', 'python');

/** A Fernet key: 32 random bytes, url-safe base64. Handed by env so no test ever writes the OS keychain. */
const fernetKey = () => randomBytes(32).toString('base64').replace(/\+/g, '-').replace(/\//g, '_');

export interface Rig {
  root: string;
  home: string;
  instances: string;
  api: string;
  /** The default profile's gate token: the `x-cookie-gate` header, and the browser's way in. */
  token: string;
  enterUrl: string;
  flow: (...args: string[]) => string;
}

export async function hubUnavailable(): Promise<string | null> {
  try {
    const answer = await fetch(`${HUB}/api/v1/login`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ email: USER_A, password: PASSWORD_A }),
      signal: AbortSignal.timeout(10_000),
    });
    return answer.ok ? null : `the local hub at ${HUB} refused ${USER_A} (${answer.status})`;
  } catch (error) {
    return `the local hub at ${HUB} is not reachable: ${String(error)}`;
  }
}

export async function startRig(): Promise<Rig> {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'flowpad-profiles-'));
  const home = path.join(root, 'home');
  const flowHome = path.join(root, 'flow');
  fs.mkdirSync(home);
  const env: NodeJS.ProcessEnv = {
    PATH: process.env.PATH,
    HOME: home,
    FLOW_HOME: flowHome,
    FLOW_INSTANCE: 'prod',
    LOCAL_SERVER_PORT: String(PORT),
    MINIHUB_HOST: '127.0.0.1',
    MINIHUB_RELOAD: 'false',
    FLOWPAD_HUB_URL: HUB,
    FLOWPAD_NO_BROWSER: '1',
    FLOWPAD_SKIP_DOTENV: 'true',
    FLOWPAD_SKIP_FIRST_RUN_SETUP: 'true',
    FLOWPAD_CLOUD_USER_EMAIL: USER_A,
    FLOWPAD_CLOUD_USER_PASSWORD: PASSWORD_A,
    SOD_ENC_KEY: fernetKey(),
    FLOWPAD_TEST_PROFILE_SOD_ENC_KEY: fernetKey(),
  };
  const flow = (...args: string[]) =>
    execFileSync(PYTHON, ['-c', 'from flow_sdk.cli import cli_main; cli_main()', ...args], {
      env,
      cwd: REPO,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  flow('start', 'service');
  const instances = path.join(flowHome, 'instances');
  const token = fs.readFileSync(path.join(instances, 'prod', '.cookie_gate'), 'utf8').trim();
  const api = `http://localhost:${PORT}`;
  const rig: Rig = { root, home, instances, api, token, enterUrl: `${api}/auth/gate?cookie-gate=${token}&next=%2F`, flow };
  try {
    const login = await fetch(`${api}/api/v1/cloud/login`, { method: 'POST', headers: { 'x-cookie-gate': token } });
    if (!login.ok) throw new Error(`the default profile could not sign in: ${await login.text()}`);
  } catch (error) {
    stopRig(rig); // never leave the backend behind
    throw error;
  }
  return rig;
}

/** Stopping the default profile stops the ones it added; then the temp home goes. */
export function stopRig(rig: Rig): void {
  try {
    rig.flow('stop');
  } finally {
    fs.rmSync(rig.root, { recursive: true, force: true });
  }
}

export async function api<T>(rig: Rig, method: string, route: string, body?: unknown): Promise<T> {
  const answer = await fetch(`${rig.api}/api/v1/profiles${route}`, {
    method,
    headers: { 'x-cookie-gate': rig.token, 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await answer.json();
  if (!answer.ok) throw new Error(`${method} ${route}: ${JSON.stringify(payload)}`);
  return payload.data as T;
}
