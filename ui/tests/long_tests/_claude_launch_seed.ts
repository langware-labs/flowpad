/**
 * Answer Claude Code's launch prompts for the long tests as the person would on the launch card, then put the
 * developer's Claude config back. Flowpad leaves folder trust, first-run setup, the bypass warning and the auto-mode
 * suggestion to the person, so a fresh Claude home stops at the first one; and a long run may use the developer's
 * real `.claude.json`, so every seed is undone afterwards.
 *
 * One implementation for the Python and UI tests: `tests/utils/claude_launch_seed.py`. It writes through
 * Flowpad's own `write_claude_flags` (same file lock, atomic write) and restores only the keys a seed touched.
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// ui/ is ESM ("type": "module"), and Playwright gives such a module no `__dirname`.
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');

export interface ClaudeLaunchAnswers {
  /** Folders whose trust prompt to answer. A trusted folder covers its plain subfolders, not a git repo inside. */
  trustFolders?: string[];
  onboarding?: boolean;
  bypass?: boolean;
  dismissAutoModeSuggestions?: boolean;
}

function runSeedCommand(args: string[]): void {
  execFileSync('uv', ['run', '--project', REPO_ROOT, 'python', '-m', 'tests.utils.claude_launch_seed', ...args], {
    cwd: REPO_ROOT,
    env: process.env,
    stdio: 'pipe',
  });
}

/** Seed the answers now. The returned function restores exactly what this seed changed. */
export function seedClaudeLaunchAnswers(answers: ClaudeLaunchAnswers): () => void {
  const stateDir = fs.mkdtempSync(path.join(os.tmpdir(), 'claude-launch-seed-'));
  const state = path.join(stateDir, 'state.json');
  runSeedCommand([
    'seed',
    '--state',
    state,
    ...(answers.trustFolders ?? []).flatMap((folder) => ['--trust', folder]),
    ...(answers.onboarding ? ['--onboarding'] : []),
    ...(answers.bypass ? ['--bypass'] : []),
    ...(answers.dismissAutoModeSuggestions ? ['--dismiss-auto-mode-suggestions'] : []),
  ]);
  return () => {
    runSeedCommand(['restore', '--state', state]);
    fs.rmSync(stateDir, { recursive: true, force: true });
  };
}
