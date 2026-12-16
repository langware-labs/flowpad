/**
 * A launch card's fix relaunches the CLI — the open terminal must be told to re-attach.
 *
 * The card's button on a blocking launch screen (here: real Claude's folder-trust prompt) calls
 * `AgenticProcess.resolveLaunchFailure(fix)` → POST `resolve_launch_failure`, which applies the fix, kills the
 * CLI and starts a new one in the same shell session. The terminal re-attaches to a relaunched PTY only on the
 * process's `restarted` event (InteractiveTerminal → `attachPty({ force: true })`); a server-side relaunch
 * raises it through the `worker.restarted` entity event, as `self-restart` does. Without it the open terminal
 * keeps the old screen until the page is reloaded.
 *
 * Real Claude, real backend, no fakes: a fresh temp folder Claude does not trust yet, so it stops on its trust
 * prompt (if a parent of the temp dir is already trusted, the wait for the card fails and says so). Claude asks for
 * first-run setup before trust, so a fresh Claude home (CI) has it answered first. The Trust fix writes the folder's
 * entry into the Claude config the worker reads; the teardown undoes both.
 * Run against a disposable instance: `FLOW_INSTANCE=<name> npx vitest run --project api <this file>`.
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { AgenticProcess, apiClient, dataContext, GRAPH_API_PREFIX, ProcessKind } from '@sdk';
import { afterAll, describe, expect, it, vi } from 'vitest';
import { adjusted } from '../adjustableTimeout';
import { seedClaudeLaunchAnswers } from '../long_tests/_claude_launch_seed';
import { apiTestSetup } from '../utils/test-utils';

const REPO_ROOT = path.resolve(__dirname, '../../..');

/** Drop the folder's `projects` entry from the `.claude.json` the worker reads — what the Trust fix and Claude wrote. */
const FORGET_CLAUDE_FOLDER = [
  'import sys',
  'from flow_sdk.fs_store.operations.claude_settings import claude_json_path, claude_project_key',
  'from tests.utils.claude_launch_seed import SeedSnapshot, restore_snapshot',
  'restore_snapshot(SeedSnapshot(claude_json=str(claude_json_path()), claude_json_existed=True, projects_existed=True,',
  '    project_entries={claude_project_key(sys.argv[1]): False}, project_trust={}, flags={},',
  "    settings_json='', settings_json_existed=True, settings_flags={}))",
].join('\n');

// The long path: Windows' temp dir can be an 8.3 short name, which is not the folder Claude asks about.
const folder = realpathSync.native(mkdtempSync(path.join(tmpdir(), 'launch-card-relaunch-')));
let proc: AgenticProcess | null = null;
let stopWatching: (() => Promise<void>) | null = null;
let restoreClaudeSetup: (() => void) | null = null;

afterAll(async () => {
  await stopWatching?.();
  if (proc) {
    await proc.exit();
    await apiClient.delete(`${GRAPH_API_PREFIX}/${AgenticProcess.type}/${proc.id}`);
  }
  execFileSync('uv', ['run', '--project', REPO_ROOT, 'python', '-c', FORGET_CLAUDE_FOLDER, folder], {
    cwd: REPO_ROOT,
    stdio: 'pipe',
  });
  restoreClaudeSetup?.();
  rmSync(folder, { recursive: true, force: true });
});

describe('launch card relaunch → terminal re-attach', () => {
  it(
    "a launch-card fix that relaunches the CLI emits 'restarted' so the open terminal re-attaches",
    async () => {
      await apiTestSetup();
      const computeNode = dataContext.computeNode;
      expect(computeNode, 'bootstrap set the compute node').toBeTruthy();

      restoreClaudeSetup = seedClaudeLaunchAnswers({ onboarding: true });

      // What the tab strip's "Start Claude" does (openNewChat): a visible PTY chat in the folder.
      proc = await computeNode!.createProcess(
        { workdir: folder, workerType: 'claude_code', processType: ProcessKind.Chat },
        { visible: true, pty_mode: true },
      );
      const process = proc;
      // The open terminal's watch: a view holds one for as long as it shows the process (the create's own
      // lease is given back when the launch fails, and the trust prompt is such a failure).
      stopWatching = await process.watch();

      // Claude stops on its trust prompt: the card the person sees.
      await vi.waitFor(
        () => {
          const failure = process.launch_failure;
          if (failure?.code !== 'folder_not_trusted' || failure.fix !== 'trust_folder') {
            throw new Error(`no trust-prompt card yet (launch_failure=${JSON.stringify(failure)})`);
          }
        },
        { timeout: adjusted(60_000), interval: 250 },
      );

      const restarted: unknown[] = [];
      process.on('restarted', (event: unknown) => restarted.push(event));

      // The card's Trust button.
      const result = await process.resolveLaunchFailure('trust_folder');
      expect(result?.relaunched, 'the backend relaunched the CLI').toBe(true);

      await vi.waitFor(
        () => {
          if (restarted.length === 0) {
            throw new Error(
              "the CLI was relaunched (relaunched: true) but the process emitted no 'restarted' event, " +
                'so the open terminal never re-attaches to the new CLI',
            );
          }
        },
        { timeout: adjusted(10_000), interval: 100 },
      );
    },
    adjusted(120_000),
  );
});
