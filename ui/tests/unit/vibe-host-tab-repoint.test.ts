/**
 * A process is ONE tab whether it is shown as the Vibe host (`/dock/vibe/…`) or as
 * a shell (`/dock/shell/…`): the Vibe dock's tabHash folds onto the shell's. The
 * row's STORED pointer is what its chip reopens, so landing on the other
 * presentation re-points it — in the background (I4: nothing on screen waits), and
 * only when it actually changed (a warm revisit asks the backend for nothing).
 * The row reads the presentation shown LAST at once, whatever is still on its way.
 */
import { Tab, tabManager } from '@sdk';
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
  ])('%s re-points the stored pointer without blocking the open', async (_what, stored, landed) => {
    tabManager.adoptGlobal([rowStoredAs(stored)]);
    vi.spyOn(Tab, 'listAll').mockImplementation(() => Promise.resolve([rowStoredAs(landed)]));
    vi.spyOn(Tab, 'activateById').mockResolvedValue(undefined);
    let release: () => void = () => {};
    const ensure = vi.spyOn(Tab, 'getFromDockPointer').mockImplementation(
      () => new Promise((resolve) => (release = () => resolve({ tabs: [rowStoredAs(landed)], created: false }))),
    );

    const result = await setupTab(landed); // resolves while the re-point is still pending

    expect(result.tab?.id).toBe(TAB_ID);
    expect(ensure).toHaveBeenCalledTimes(1);
    expect((ensure.mock.calls[0][0] as DockPointer).toJSON()).toBe(landed.toJSON());
    expect(ensure.mock.calls[0][1]?.pingCaller).toBeUndefined(); // no re-read follows: it needs its ping
    release();
  });

  it('shown as Vibe and back as a shell before the first re-point landed: the row ends a shell', async () => {
    tabManager.adoptGlobal([rowStoredAs(shell)]);
    vi.spyOn(Tab, 'activateById').mockResolvedValue(undefined);
    const landing: Array<() => void> = [];
    // Each answer carries the row as that request stored it.
    const ensure = vi.spyOn(Tab, 'getFromDockPointer').mockImplementation(
      (dock) =>
        new Promise((resolve) =>
          landing.push(() => resolve({ tabs: [rowStoredAs(dock as DockPointer)], created: false })),
        ),
    );
    const sent = () => ensure.mock.calls.map(([dock]) => (dock as DockPointer).viewType);
    const stored = () => tabManager.findByDockKey(shell.tabHash)?.dockPointer?.viewType;

    await setupTab(vibe);
    expect(stored(), 'its chip reopens Vibe before the backend answered').toBe(vibe.viewType);
    await setupTab(shell);
    expect(sent(), 'one request at a time per row').toEqual([vibe.viewType]);
    expect(stored()).toBe(shell.viewType);

    // The first request lands saying Vibe, and so does the list it causes.
    landing[0]();
    await vi.waitFor(() => expect(sent()).toEqual([vibe.viewType, shell.viewType]));
    rowStoredAs(vibe);
    expect(stored(), 'an older answer does not put Vibe back').toBe(shell.viewType);

    // Stored: from here the list is the truth again (another window may re-point it).
    landing[1]();
    await vi.waitFor(() => {
      rowStoredAs(vibe);
      expect(stored()).toBe(vibe.viewType);
    });
    expect(sent()).toHaveLength(2);
  });

  it('a re-point the backend refused leaves the row as the backend has it', async () => {
    tabManager.adoptGlobal([rowStoredAs(shell)]);
    vi.spyOn(Tab, 'activateById').mockResolvedValue(undefined);
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(Tab, 'getFromDockPointer').mockRejectedValue(new Error('offline'));
    const list = vi.spyOn(Tab, 'listAll').mockImplementation(() => Promise.resolve([rowStoredAs(shell)]));

    await setupTab(vibe);

    await vi.waitFor(() => expect(list).toHaveBeenCalled());
    await vi.waitFor(() =>
      expect(tabManager.findByDockKey(shell.tabHash)?.dockPointer?.viewType).toBe(shell.viewType),
    );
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
