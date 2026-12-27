/**
 * What entering a session's Vibe lands on, through the REAL dispatcher.
 *
 * The loader opens the session's tab before it decides whether to restore the display,
 * so the decision must know which tabs were open BEFORE this navigation. `flow show` on
 * a session nobody has open leaves a pin and no tab: the first landing must show it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@sdk', async (orig) => ({ ...(await orig<typeof import('@sdk')>()), initSdk: vi.fn(async () => {}) }));

import { AgenticProcess, ComputeNode, Project, tabManager } from '@sdk';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';
import { fakeTabStore, recordRequests, seedBootstrap, settleDockLoader } from '../../utils/dock-loader-harness';

const P = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const CN = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const PROC = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const HOST = `agentic_process-${PROC}`;
const PROJECT_ROW = { type: 'project', id: P, name: 'p', fs_storage_mount_path: '/w/p' };
const SESSION_URL = `/dock/vibe/${HOST}?scope-mode=project&scope-activeProjectId=${P}`;
const DISPLAY_PATH = `/dock/project/${P}/process/${HOST}/display/`;

let tabs: ReturnType<typeof fakeTabStore>;

/** Enter the session's Vibe; the address it lands on. */
async function enterVibe(): Promise<string> {
  const { url, outcome } = await settleDockLoader(SESSION_URL);
  expect(outcome).toEqual({ outcome: 'ok' });
  return url;
}

beforeEach(() => {
  seedBootstrap({ default_compute_node: { type: ComputeNode.type, id: CN } });
  new Project({ ...PROJECT_ROW } as never).markAsExpanded();
  new ComputeNode({ id: CN, name: 'local' } as never).markAsExpanded();
  new AgenticProcess({
    id: PROC,
    project_id: P,
    visible: true,
    context_data: { last_shown: { kind: 'vfs', path: '/w/p/report.md' } },
  } as never).markAsExpanded();
  tabs = fakeTabStore();
  recordRequests([tabs, (req) => (req.method === 'GET' && req.path === '/graph/project' ? [PROJECT_ROW] : undefined)]);
});

afterEach(() => {
  vi.restoreAllMocks();
  tabManager.resetForTests();
  resetTabContentLifecycleForTests();
});

describe('entering a session in Vibe', () => {
  it('lands on what was shown while no client had the session open', async () => {
    expect(await enterVibe()).toContain(DISPLAY_PATH);
  });

  it('lands on it again while its tab is open, and stays on the session once that tab is closed', async () => {
    const display = await enterVibe();
    expect(display).toContain(DISPLAY_PATH);
    expect(tabs.rows).toHaveLength(2);
    expect(await enterVibe()).toBe(display);

    tabs.rows.splice(1, 1);
    await tabManager.refresh();
    expect(await enterVibe()).toBe(SESSION_URL);
  });

  it('stays on the session when it is reopened after its display and then its tab were closed', async () => {
    await enterVibe();
    const [session, display] = tabs.rows;
    for (const closed of [display, session]) {
      closed.visible = false;
      await tabManager.refresh();
    }

    expect(await enterVibe()).toBe(SESSION_URL);
    expect(tabs.rows.map((row) => row.visible)).toEqual([true, false]);
  });
});
