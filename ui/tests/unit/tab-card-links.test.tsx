/** What a tab's card links to: a child tab to its parent tab, a parent tab to the child tabs open in it. */
import { renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { Tab, tabKey, TabLifecycleState, tabManager } from '@sdk';

const openDock = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/useDockNavigation', async (orig) => ({
  ...(await orig<object>()),
  useDockNavigation: () => ({ currentDock: null, navigation: { openDock } }),
}));

import { useTabStripItems } from '@src/tabs/tab-row-item';

const SESSION = 'agentic_process-6f1c2b3a-1111-4111-8111-111111111111';
const HOST = '6f1c2b3a-0000-4000-8000-000000000001';
const tab = (id: string, name: string, viewType: string, pointer: string, parent_tab_id: string | null) =>
  new Tab({ id, name, pointer: JSON.stringify({ viewType, pointer }), parent_tab_id, visible: true } as never);
const child = (n: number, name: string) =>
  tab(
    `6f1c2b3a-0000-4000-8000-00000000001${n}`,
    name,
    'assets',
    `editor/markdown/typeid/markdown-6f1c2b3a-2222-4222-8222-22222222222${n}`,
    HOST,
  );

afterEach(() => {
  tabManager.adoptGlobal([]);
  tabManager.lifecycle.resetForTests();
  vi.restoreAllMocks();
});

it('links a parent tab and its child tabs both ways, without one that is closing', () => {
  const [host, pricing, closing] = [tab(HOST, 'Checkout', 'vibe', SESSION, null), child(1, 'pricing'), child(2, 'old')];
  vi.spyOn(Tab, 'listAll').mockImplementation(() => Promise.resolve([...tabManager.getSnapshot()]));
  tabManager.adoptGlobal([host, pricing, closing]);
  tabManager.lifecycle.set(tabKey(closing), TabLifecycleState.Closing, { tabId: closing.id });
  const [parentItem, childItem] = renderHook(() => useTabStripItems([host, pricing])).result.current;

  const links = parentItem.childTabs?.() ?? [];
  expect(links.map((l) => l.title)).toEqual(['pricing']);
  links[0].open();
  expect(openDock.mock.lastCall?.[0].hostProcessId).toBe(SESSION);

  const parent = childItem.parentTab?.();
  expect(parent?.title).toBe('Checkout');
  parent?.open();
  expect(openDock.mock.lastCall?.[0]).toMatchObject({ viewType: 'vibe', pointer: SESSION });
});
