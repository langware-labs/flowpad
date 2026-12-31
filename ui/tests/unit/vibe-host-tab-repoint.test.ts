/** Visits preserve the session's stored layout, including stale history URLs. */
import { Tab, causeNow, tabManager } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { resetTabContentLifecycleForTests, setupTab } from '@src/tabs/tab-content-lifecycle';
import { afterEach, describe, expect, it, vi } from 'vitest';

const PROC = 'daa577df-eca5-4c2d-89c4-048e69ee742e';
const PTR = `agentic_process-${PROC}`;
const TAB_ID = '00000000-0000-4000-8000-00000000feed';
const vibe = DockPointer.fromUrl(`/dock/vibe/${PTR}`);
const shell = DockPointer.fromUrl(`/dock/shell/${PTR}`);

/** The row as the backend lists it — merged into the one cached row, as every answer is. */
function rowStoredAs(dock: DockPointer): Tab {
  return Tab.fromResponse([
    {
      id: TAB_ID,
      pointer: dock.toJSON() ?? '',
      target_type: 'agentic_process',
      target_id: PROC,
      project_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      visible: true,
    },
  ])[0];
}

afterEach(() => {
  vi.restoreAllMocks();
  resetTabContentLifecycleForTests();
  tabManager.resetForTests();
});

describe('Vibe host tab re-point', () => {
  it('the two presentations are one tab identity', () => {
    expect(vibe.tabHash).toBe(shell.tabHash);
    expect(vibe.toJSON()).not.toBe(shell.toJSON());
  });

  it.each([
    ['shell → Vibe', shell, vibe],
    ['Vibe → shell', vibe, shell],
  ])('%s is a visit and never re-points the stored tab', async (_what, stored, landed) => {
    tabManager.adoptGlobal([rowStoredAs(stored)]);
    vi.spyOn(Tab, 'activateById').mockResolvedValue(undefined);
    const ensure = vi.spyOn(Tab, 'getFromDockPointer');
    const result = await setupTab(landed);
    expect(result.tab?.dockPointer?.viewType).toBe(stored.viewType);
    expect(ensure).not.toHaveBeenCalled();
  });

  it('coalesces duplicate switches and reads back the workspace on a lost response without replaying', async () => {
    const tab = rowStoredAs(shell);
    const send = vi.spyOn(Tab, 'transition').mockRejectedValue(new Error('lost response'));
    const refresh = vi.spyOn(tabManager, 'refresh').mockResolvedValue([tab]);
    const cause = causeNow({ trigger: 'view_mode' });
    const result = tabManager.transition(tab, 'vibe', 'switch', cause);
    expect(tabManager.transition(tab, 'vibe', 'switch')).toBe(result);
    await expect(result).rejects.toThrow('lost response');
    expect(send).toHaveBeenCalledExactlyOnceWith(tab.id, 'vibe', 'switch', tab.workspace_revision, cause);
    expect(refresh).toHaveBeenCalledOnce();
    expect(tabManager.isTransitioning(tab.id)).toBe(false);
  });

  it('finishes the switch when the server committed it but the reply was lost', async () => {
    const tab = rowStoredAs(vibe);
    const revision = tab.workspace_revision;
    const send = vi.spyOn(Tab, 'transition').mockRejectedValue(new Error('lost response'));
    vi.spyOn(tabManager, 'refresh').mockImplementation(() => {
      // A refresh updates the existing cached object in place.
      Object.assign(tab, { session_mode: 'standard', workspace_revision: revision + 1 });
      return Promise.resolve([tab]);
    });
    await tabManager.transition(tab, 'standard', 'switch');
    expect(send).toHaveBeenCalledExactlyOnceWith(tab.id, 'standard', 'switch', revision, undefined);
  });

  it('a revisit in the same presentation asks the backend for nothing', async () => {
    tabManager.adoptGlobal([rowStoredAs(vibe)]);
    vi.spyOn(Tab, 'activateById').mockResolvedValue(undefined);
    const ensure = vi.spyOn(Tab, 'getFromDockPointer');
    const newTab = vi.spyOn(Tab, 'newTab');

    await setupTab(vibe);

    expect(ensure).not.toHaveBeenCalled();
    expect(newTab).not.toHaveBeenCalled();
  });
});
