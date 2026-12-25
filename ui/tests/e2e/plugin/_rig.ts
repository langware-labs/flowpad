/** The suite's own backend, its "GitHub" (bare repositories on this disk), and sample projects on it. */
import { type ChildProcess, execFileSync, spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';

export const FE_PORT = process.env.PLUG_FE_PORT || '5095';
export const BE_PORT = process.env.PLUG_BE_PORT || '6095';
/** The second person's app, for the journey that needs a hub between them. */
export const HUB = process.env.PLUG_HUB_URL || '';
export const DANA = { fe: String(Number(FE_PORT) + 1), be: String(Number(BE_PORT) + 1) };

const REPO = fileURLToPath(new URL('../../../..', import.meta.url));
const PYTHON = path.join(REPO, '.venv/bin/python');
const OWNER = 'northwind';
const PASSWORD = 'plugin-e2e-pw-1234';

async function post(url: string, body?: unknown): Promise<any> {
  const headers = body === undefined ? undefined : { 'Content-Type': 'application/json' };
  return (await fetch(url, { method: 'POST', headers, body: JSON.stringify(body) })).json();
}

/** Signed in on a local test hub as `email`, seeing the "GitHub" of somebody else's rig. */
interface Person {
  port: string;
  hub: string;
  email: string;
  github?: string;
}

export class Rig {
  readonly github: string;
  private readonly dir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'flowpad-plugin-e2e-')));
  private readonly api: string;
  private readonly env: NodeJS.ProcessEnv;
  private backend: ChildProcess | null = null;

  constructor(private readonly person?: Person) {
    const port = person?.port ?? BE_PORT;
    this.api = `http://localhost:${port}/api/v1`;
    this.github = person?.github ?? path.join(this.dir, 'github');
    const home = path.join(this.dir, 'home');
    fs.mkdirSync(home);
    fs.mkdirSync(this.github, { recursive: true });
    const git = {
      [`url.file://${this.github}/.insteadOf`]: `https://github.com/${OWNER}/`,
      'user.name': 'Alex Stone',
      'user.email': 'alex@northwind.example',
      'init.defaultBranch': 'main',
    };
    this.env = {
      ...process.env,
      HOME: home,
      FLOW_HOME: path.join(this.dir, 'flow'),
      FLOW_INSTANCE: `plugin-e2e-${port}`,
      LOCAL_SERVER_PORT: port,
      SQLITE_DATABASE_PATH: path.join(this.dir, 'flowpad.db'),
      FLOWPAD_CLAUDE_HOME: path.join(home, '.claude'),
      CLAUDE_CONFIG_DIR: path.join(home, '.claude'),
      // With no hub nobody is there, and this person never signs in.
      FLOWPAD_HUB_URL: person?.hub ?? 'http://localhost:9',
      ...(person && { FLOWPAD_CLOUD_USER_EMAIL: person.email, FLOWPAD_CLOUD_USER_PASSWORD: PASSWORD }),
      SOD_ENC_KEY: randomBytes(32).toString('base64').replace(/\+/g, '-').replace(/\//g, '_'),
      MINIHUB_RELOAD: 'False',
      FLOWPAD_SKIP_DOTENV: 'true',
      FLOWPAD_SKIP_LOCK: 'true',
      FLOWPAD_SKIP_FIRST_RUN_SETUP: 'true',
      FLOWPAD_COOKIE_GATE: 'off',
      GIT_CONFIG_COUNT: String(Object.keys(git).length),
      ...Object.fromEntries(
        Object.entries(git).flatMap(([key, value], i) => [
          [`GIT_CONFIG_KEY_${i}`, key],
          [`GIT_CONFIG_VALUE_${i}`, value],
        ]),
      ),
    };
  }

  /** Up, and done with Flowpad's own first index: a project opened while that runs is not indexed. */
  async start(): Promise<void> {
    const said = path.join(this.dir, 'backend.log');
    const log = fs.openSync(said, 'w');
    this.backend = spawn(PYTHON, ['tests/e2e/mock_worker_backend.py'], {
      cwd: REPO,
      env: this.env,
      stdio: ['ignore', log, log],
    });
    for (const until = Date.now() + 60_000; Date.now() < until; await new Promise((r) => setTimeout(r, 200))) {
      if (this.backend.exitCode !== null) break;
      if (!fs.readFileSync(said, 'utf8').includes('system-assets index complete')) continue;
      const up = await fetch(`${this.api}/graph/bootstrap`).catch(() => null);
      if (up?.ok) return this.signIn();
    }
    throw new Error(`the backend did not start:\n${fs.readFileSync(said, 'utf8').slice(-3000)}`);
  }

  private async signIn(): Promise<void> {
    if (!this.person) return;
    const { hub, email } = this.person;
    // An account an earlier run made answers "already exists".
    await post(`${hub}/api/v1/signup`, { email, password: PASSWORD, name: email.split('@')[0] });
    await post(`${this.api}/cloud/login`);
  }

  /** What a person does with a click that no journey here is about. */
  async call(route: string, body: unknown = {}): Promise<any> {
    const said = await post(`${this.api}/graph${route}`, body);
    if (said?.status !== 'SUCCESS') throw new Error(`${route}: ${JSON.stringify(said).slice(0, 300)}`);
    return said.data;
  }

  /** The plugins its sessions were started with: each session's own copy. */
  sessionPlugins(): string[] {
    const files = fs.readdirSync(path.join(this.dir, 'flow/instances'), { recursive: true, encoding: 'utf8' });
    return files.flatMap((file) => file.match(/records\/agentic_process\/.*\/plugins\/([^/]+)$/)?.[1] ?? []);
  }

  /** Gone at once, as when the computer loses power: whatever git it had running goes on alone. */
  async crash(): Promise<void> {
    const gone = new Promise((r) => this.backend?.once('exit', r));
    this.backend?.kill('SIGKILL');
    await gone;
  }

  async stop(): Promise<void> {
    if (this.backend?.exitCode === null && !this.backend.killed) await this.crash();
    fs.rmSync(this.dir, { recursive: true, force: true });
  }

  git(cwd: string, ...args: string[]): string {
    return execFileSync('git', args, { cwd, env: this.env, encoding: 'utf8' }).trim();
  }

  /** The sample project of `tests/utils/support_kit.py`, on "GitHub" and in Flowpad. `write` is Python that fills `root`. */
  async project(name: string, write: string): Promise<{ id: string; root: string; hub: string }> {
    const root = path.join(this.dir, name);
    const hub = path.join(this.github, `${name}.git`);
    fs.mkdirSync(root);
    const code = `import pathlib, sys; from tests.utils.support_kit import *; root = pathlib.Path(sys.argv[1]); ${write}`;
    execFileSync(PYTHON, ['-c', code, root], { cwd: REPO, env: { ...this.env, PYTHONPATH: REPO } });
    this.git(this.github, 'init', '-q', '--bare', hub);
    this.git(root, 'init', '-q');
    this.git(root, 'remote', 'add', 'origin', `https://github.com/${OWNER}/${name}.git`);
    this.git(root, 'add', '.');
    this.git(root, 'commit', '-qm', 'Start');
    this.git(root, 'push', '-qu', 'origin', 'main');
    return { id: await this.open(name, root), root, hub };
  }

  /** A folder as a project in Flowpad; a new one when there is no `root`. */
  async open(name: string, root = path.join(this.dir, name)): Promise<string> {
    fs.mkdirSync(root, { recursive: true });
    return (await this.call('/project', { type: 'project', name, fs_storage_mount_path: root })).id;
  }
}
