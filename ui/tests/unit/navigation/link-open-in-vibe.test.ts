/**
 * A link's "Open in Vibe" (a tab surface's menu: a chat, a terminal, the floating assistant)
 * turns the session's tab into its Vibe tab BEFORE it navigates. A hosted address beside a tab
 * still saved as a chat is stale to `SessionTransportSync`, which drops the page out of Vibe.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, ComputeNode, Project, tabManager, type Tab } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { ViewMode } from '@src/contexts/view-mode-context';
import { fakeTabStore, recordRequests, seedBootstrap } from '../../utils/dock-loader-harness';

const P = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const CN = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const PROC = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const PROJECT_ROW = { type: 'project', id: P, name: 'p', fs_storage_mount_path: '/w/p' };

let tabs: ReturnType<typeof fakeTabStore>;
let session: AgenticProcess;

/** Open the link in Vibe; the address, and the session's tab as it was when the page moved. */
async function openInVibe(): Promise<{ url: string; tab: Partial<Tab> | null }> {
  const seen: { url: string; tab: Partial<Tab> | null }[] = [];
  const navigation = new NavigationActions(((url: string) => {
    const tab = tabManager.sessionTab(PROC);
    seen.push({ url, tab: tab && { session_mode: tab.session_mode, vibe_mode: tab.vibe_mode } });
  }) as never);
  await navigation.enterVibe({ link: '/w/p/notes.txt', source: session, host: session });
  expect(seen).toHaveLength(1);
  return seen[0];
}

beforeEach(() => {
  seedBootstrap({ default_compute_node: { type: ComputeNode.type, id: CN } });
  new Project({ ...PROJECT_ROW } as never).markAsExpanded();
  new ComputeNode({ id: CN, name: 'local' } as never).markAsExpanded();
  NavigationActions.resetPendingNavigationForTests();
  window.history.pushState({}, '', '/');
  session = new AgenticProcess({ id: PROC, project_id: P, visible: true } as never);
  session.markAsExpanded();
  vi.spyOn(session, 'resolveDisplayTarget').mockResolvedValue({ kind: 'vfs', path: '/w/p/notes.txt' } as never);
  tabs = fakeTabStore();
  vi.spyOn(tabManager, 'transition').mockImplementation(async (tab, mode) => {
    Object.assign(tabs.rows.find((row) => row.id === tab.id)!, { session_mode: mode, vibe_mode: 'on' });
    await tabManager.refresh();
  });
  recordRequests([tabs, (req) => (req.method === 'GET' && req.path === '/graph/project' ? [PROJECT_ROW] : undefined)]);
});

afterEach(() => {
  vi.restoreAllMocks();
  tabManager.resetForTests();
});

describe('a link opened in Vibe', () => {
  it('opens the Vibe tab of a session that has no tab (the floating assistant)', async () => {
    const { url, tab } = await openInVibe();
    expect(url).toContain('notes.txt');
    expect(url).toContain(`agentic_process-${PROC}`);
    expect(tab).toEqual({ session_mode: 'vibe', vibe_mode: 'on' });
    expect(tabManager.transition).not.toHaveBeenCalled();
  });

  it('switches the tab of a session that is open as a chat', async () => {
    await tabManager.ensureDock(DockPointer.forSession(PROC), { viewMode: ViewMode.Standard });
    await tabManager.refresh();
    expect(tabManager.sessionTab(PROC)?.vibe_mode).toBe('auto');

    const { url, tab } = await openInVibe();
    expect(url).toContain(`agentic_process-${PROC}`);
    expect(tab).toEqual({ session_mode: 'vibe', vibe_mode: 'on' });
    expect(tabs.rows).toHaveLength(1);
  });
});
