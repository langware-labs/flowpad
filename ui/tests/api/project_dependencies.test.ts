/**
 * API-tier validation for project **dependencies** (`flow.json` → `include_dirs`).
 *
 * The scenario (matching the feature's acceptance check):
 *   1. Create a temp folder containing a dummy skill (`.claude/skills/<n>/SKILL.md`).
 *   2. Create a project and call `project.addDependency(<temp folder>)` — the real
 *      HTTP action, which declares it in `flow.json`, resolves it into
 *      `include_dirs` AND indexes the folder so its skill becomes a discoverable asset.
 *   3. Bind an AgenticProcess to the project and call `getAssets()` — assert the
 *      dummy skill shows up attributed to `context_dir` (i.e. the worker launched
 *      under this project would mount it via --add-dir).
 *
 * Runs against a fresh, isolated backend instance (own data dir + port, no hub,
 * no frontend) so it is CI-safe and never touches the dev backend.
 */
import { type ChildProcess, execFileSync, spawn } from 'node:child_process';
import { promises as fs } from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { createSdkRealm } from '../_sdk_realm';
import { adjusted } from '../adjustableTimeout';

const REPO_ROOT = path.resolve(__dirname, '../../..');
const INSTANCE = process.env.TEST_INSTANCE || 'ctxfast';
const PORT = Number(process.env.TEST_PORT || 6081);

let proc: ChildProcess | undefined;
let sdk: any;
let disposeSdkRealm: (() => void) | undefined;
let tmpRoot = '';
let contextDir = '';

async function waitHealthy(port: number, budgetMs: number): Promise<boolean> {
  const deadline = Date.now() + budgetMs;
  while (Date.now() < deadline) {
    try {
      const r = await fetch(`http://localhost:${port}/api/v1/health/status`, {
        signal: AbortSignal.timeout(2000),
      });
      if (r.ok) return true;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  return false;
}

beforeAll(async () => {
  tmpRoot = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'flowpad-ctx-')));
  const logPath = `/tmp/project_dependencies.${INSTANCE}.log`;
  const logHandle = await fs.open(logPath, 'w');
  try {
    proc = spawn('uv', ['run', '-m', 'flow_sdk.server.run'], {
      cwd: REPO_ROOT,
      env: {
        ...process.env,
        FLOW_INSTANCE: INSTANCE,
        HOME: tmpRoot,
        FLOW_HOME: path.join(tmpRoot, '.flow'),
        FLOWPAD_CLAUDE_HOME: path.join(tmpRoot, '.claude'),
        CLAUDE_CONFIG_DIR: path.join(tmpRoot, '.claude'),
        LOCAL_SERVER_PORT: String(PORT),
        MINIHUB_RELOAD: 'False',
        FLOWPAD_SKIP_DOTENV: 'true',
        FLOWPAD_SKIP_LOCK: 'true',
      },
      stdio: ['ignore', logHandle.fd, logHandle.fd],
    });
  } finally {
    await logHandle.close();
  }
  const up = await waitHealthy(PORT, adjusted(60_000));
  if (!up) throw new Error(`backend '${INSTANCE}' did not come up on :${PORT} — see ${logPath}`);

  // A dummy skill in a temp folder on the same machine the backend runs on.
  // realpath resolves symlinks (macOS /var → /private/var) so this matches the
  // backend's canonical_posix_path form exactly.
  contextDir = path.join(tmpRoot, 'ctx');
  const skillDir = path.join(contextDir, '.claude', 'skills', 'ctx_skill');
  await fs.mkdir(skillDir, { recursive: true });
  await fs.writeFile(
    path.join(skillDir, 'SKILL.md'),
    '---\nname: ctx_skill\ndescription: dummy dependency skill\n---\n\nHello from a dependency.\n',
  );

  const realm = await createSdkRealm(`http://localhost:${PORT}`);
  sdk = realm.sdk;
  disposeSdkRealm = realm.dispose;
  const info = await sdk.dataManager.bootstrap('localhost', true);
  await sdk.dataManager.loadTypes(info.types || []);
  // "Dependency loaded" is told over the live connection; the app opens it at start, a bare SDK realm does not.
  sdk.startTagBridge();
  await sdk.connectionManager.connect();
}, adjusted(90_000));

afterAll(async () => {
  disposeSdkRealm?.();
  proc?.kill('SIGTERM');
  if (tmpRoot) await fs.rm(tmpRoot, { recursive: true, force: true }).catch(() => {});
});

/** Add a dependency and wait until the SDK announces it loaded: the add answers at once and its
 *  fetch, index and Load run in the background; the announcement also refreshes include_dirs. */
async function addAndSettle(project: any, source: string): Promise<any> {
  const loaded = new Promise<any>((resolve) => {
    const stop = sdk.onDependencyLoaded((dependency: any, consumer: string) => {
      if (consumer !== project.id) return;
      stop();
      resolve(dependency);
    });
  });
  await project.addDependency(source);
  return loaded;
}

describe('project dependencies (include_dirs)', () => {
  it('addDependency persists include_dirs and surfaces the skill as context_dir', async () => {
    // 1. Create a project.
    const project = await new sdk.Project({ name: `ctxproj-${Date.now()}` }).save();
    const mount = (project).fs_storage_mount_path as string;
    expect(mount).toBeTruthy();

    // 2. Add the dependency via the real HTTP action. It answers at once; the fetch, index and
    //    Load run in the background, and the SDK announces the dependency when they land.
    const dep = await addAndSettle(project, contextDir);
    expect(dep.state).toBe('ready');
    // The announcement read the listing, which carries the resolved context.
    expect(project.include_dirs).toContain(contextDir);

    // It is listed among the declared dependencies, with nothing to warn about.
    const listed = await project.dependencies();
    expect(listed.dependencies.map((d: any) => d.name)).toContain(dep.name);
    expect(listed.warnings).toEqual([]);

    // Round-trip: a fresh fetch reflects the persisted field.
    const reloaded = await sdk.Project.getById(project.id);
    expect(reloaded?.include_dirs ?? []).toContain(contextDir);

    // 3. Bind an AgenticProcess to the project and read its assets. The dummy
    //    skill must appear attributed to `context_dir` (the injected --add-dir).
    const worker = await new sdk.AgenticProcess({
      project_id: project.id,
      workdir: mount,
      visible: false,
      pty_mode: false,
    }).save();

    await vi.waitFor(
      async () => {
        const assets = await worker.getAssets();
        const ctx = assets.filter((a: any) => a.source === 'context_dir');
        const hasSkill = ctx.some((a: any) => (a.typeid as string).startsWith('skill-'));
        if (!hasSkill) {
          throw new Error(
            `no context_dir skill yet (sources=${[...new Set(assets.map((a: any) => a.source))].join(',')})`,
          );
        }
      },
      { timeout: 30_000, interval: 1_000 },
    );

    const assets = await worker.getAssets();
    const ctx = assets.filter((a: any) => a.source === 'context_dir');
    expect(ctx.length).toBeGreaterThan(0);
    // Attribution carries the matched context dir.
    for (const a of ctx) expect(a.source_dir).toBe(contextDir);
  }, 60_000);

  it('git-backed folder + remove: dependency round-trips and removal survives reload', async () => {
    const project = await new sdk.Project({ name: `ctxproj2-${Date.now()}` }).save();
    const sharedDir = path.join(tmpRoot, 'shared-ctx');
    await fs.mkdir(sharedDir, { recursive: true });
    execFileSync('git', ['init', '--quiet'], { cwd: sharedDir });
    execFileSync(
      'git',
      ['remote', 'add', 'origin', 'https://github.com/flowpad-e2e/context-fixture.git'],
      { cwd: sharedDir },
    );

    // A folder inside git is declared as its repository. The local repository
    // and synthetic remote exercise real git-origin detection; this checkout is
    // the one the dependency resolves to, so no network I/O.
    const dep = await addAndSettle(project, sharedDir);
    expect(dep.source.startsWith('git+')).toBe(true);
    expect(project.include_dirs).toContain(sharedDir);
    const reloaded = await sdk.Project.getById(project.id);
    expect(reloaded?.include_dirs ?? []).toContain(sharedDir);

    // Remove drops it from flow.json — the SDK adopts the server response and a
    // fresh fetch agrees (the link is gone server-side, not just locally).
    await project.removeDependency(dep.name);
    expect(project.include_dirs).not.toContain(sharedDir);
    const reloaded2 = await sdk.Project.getById(project.id);
    expect(reloaded2?.include_dirs ?? []).not.toContain(sharedDir);
  }, 30_000);
});
