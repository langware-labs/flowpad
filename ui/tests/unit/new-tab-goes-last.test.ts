/**
 * The strip's "+" and quick-launch slot work as Chrome's "+": the new tab is the LAST one.
 * A fork goes right after the session it came from. Any other open leaves its place to the backend
 * (right after the tab last on screen, in any window).
 *
 * Enters where a click and the route loader do, and reads the `new_tab` request the backend receives.
 */
import { AgenticProcess, dataManager, Tab, tabManager } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { resetTabContentLifecycleForTests, setupTab } from '@src/tabs/tab-content-lifecycle';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const page = (n: number) => DockPointer.forWebUrl(`http://localhost:500${n}/`);
const row = (n: number) =>
  new Tab({ id: `dddddddd-dddd-4ddd-8ddd-00000000000${n}`, pointer: page(n).toJSON() ?? '', visible: true });
const OPEN = [row(1), row(2), row(3)];

let placedAfter: (string | null)[];

beforeEach(() => {
  placedAfter = [];
  window.history.pushState({}, '', '/');
  vi.spyOn(Tab, 'listAll').mockResolvedValue(OPEN);
  tabManager.adoptGlobal(OPEN);
  vi.spyOn(dataManager, 'callAction').mockImplementation((info: any) => {
    if (info?.name === 'new_tab') placedAfter.push(info.bodyParameters.after_tab_id);
    return Promise.resolve({ tabs: [] } as any);
  });
});

afterEach(() => {
  NavigationActions.resetPendingNavigationForTests();
  resetTabContentLifecycleForTests();
  tabManager.resetForTests();
  vi.restoreAllMocks();
});

describe('where a new tab lands', () => {
  it('last when the strip\'s "+" opened it, beside the tab on screen otherwise', async () => {
    const navigation = new NavigationActions(vi.fn());

    navigation.openDock(page(7), undefined, { topLevel: true, last: true });
    await setupTab(page(7));
    navigation.openDock(page(8), undefined, { topLevel: true });
    await setupTab(page(8));

    expect(placedAfter).toEqual([OPEN[2].id, null]);
  });

  it('a fork: right after the tab of the session it came from', async () => {
    const source = new AgenticProcess({ id: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000001' });
    const fork = new AgenticProcess({ id: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000002' });
    const sourceTab = new Tab({
      id: 'dddddddd-dddd-4ddd-8ddd-000000000009',
      pointer: DockPointer.forSession(source.id).toJSON() ?? '',
      target_type: AgenticProcess.type,
      target_id: source.id,
      visible: true,
    });
    tabManager.adoptGlobal([OPEN[0], sourceTab, OPEN[1], OPEN[2]]);
    vi.spyOn(source, 'fork').mockResolvedValue(fork);
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(fork);

    const navigate = vi.fn();
    await new NavigationActions(navigate).forkSession(source);
    await setupTab(DockPointer.fromUrl(navigate.mock.calls[0][0]));

    expect(placedAfter).toEqual([sourceTab.id]);
  });

  it('a tab already open leaves nothing behind for a later open of the same page', async () => {
    const navigation = new NavigationActions(vi.fn());
    navigation.openDock(page(1), undefined, { last: true });

    tabManager.adoptGlobal(OPEN.slice(1)); // closed before it was ever set up
    await setupTab(page(1));

    expect(placedAfter).toEqual([null]);
  });
});
