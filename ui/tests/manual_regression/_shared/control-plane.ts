/**
 * Driving the app through the REAL control plane (`flow navigate`, `flow show`) —
 * shared by the dock sweep and the navigation specs.
 */
import { execFileSync } from 'child_process';
import { existsSync } from 'fs';
import path from 'path';
import { expect, type Page } from '@playwright/test';
import { REPO_ROOT } from './api';
import { adjusted } from '../../adjustableTimeout';

/** This checkout's own `flow`; `uv run` finds it when the checkout has no environment yet, at the cost of a slower start. */
function flowCommand(): [string, string[]] {
  const own = ['.venv/bin/flow', '.venv/Scripts/flow.exe'].map((file) => path.join(REPO_ROOT, file)).find((file) => existsSync(file));
  return own !== undefined ? [own, []] : ['uv', ['run', '--project', REPO_ROOT, 'flow']];
}

/** Run a flow CLI verb against `instance` (default: this run's FLOW_INSTANCE), from `cwd` and with `env` over this run's. */
export function flow(
  args: string[],
  instance = process.env.FLOW_INSTANCE ?? '',
  { cwd = REPO_ROOT, env = {} }: { cwd?: string; env?: Record<string, string> } = {},
): { code: number; out: string } {
  const [command, first] = flowCommand();
  try {
    const out = execFileSync(command, [...first, ...args], {
      cwd,
      env: { ...process.env, FLOW_INSTANCE: instance, ...env },
      encoding: 'utf8',
      timeout: adjusted(30_000),
    });
    return { code: 0, out };
  } catch (e: unknown) {
    const err = e as { status?: number | null; signal?: string | null; code?: string; stdout?: string; stderr?: string };
    // No exit code: it was killed (our timeout is ETIMEDOUT) or never started. Say so, or the failure reads as an empty answer.
    const ended = err.status == null ? `flow did not exit by itself: ${err.code ?? ''} ${err.signal ?? ''}` : '';
    return { code: err.status ?? 1, out: `${err.stdout ?? ''}${err.stderr ?? ''}${ended}` };
  }
}

/**
 * Wait until the backend can steer THIS page. A single 200 from
 * `/api/v1/agent/context` is not enough: right after a `goto`, the previous page's
 * dying socket still answers, then is reaped before the CLI runs (`No active tab`).
 * Settled means the SAME connection answered twice and the page did not navigate
 * between the answers — a dying registration cannot survive both reads.
 */
export async function awaitSteerable(page: Page, backend: string): Promise<void> {
  let lastCid: string | null = null;
  let lastUrl: string | null = null;
  await expect
    .poll(
      async () => {
        const urlBefore = page.url();
        const r = await fetch(`${backend}/api/v1/agent/context`);
        if (r.status !== 200) {
          lastCid = lastUrl = null;
          return false;
        }
        const cid = ((await r.json()) as { connection_id?: string }).connection_id ?? null;
        const settled = cid !== null && cid === lastCid && urlBefore === lastUrl && page.url() === urlBefore;
        lastCid = cid;
        lastUrl = urlBefore;
        return settled;
      },
      { timeout: adjusted(15_000) },
    )
    .toBe(true);
}
