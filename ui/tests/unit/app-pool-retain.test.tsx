/**
 * A pooled app view lives as long as its tab (I6): closing the tab drops the view's key and frees
 * its frame in the iframe registry; a view whose tab stays open is kept even while not shown.
 * Its header carries the actions of the display showing it, though it renders outside that display.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { Tab } from '@sdk';
import type { AppDisplayViewerProps } from '@src/pages/flow-page/app-display-viewer';

const h = vi.hoisted(() => ({ open: new Set<string>() }));

vi.mock('@src/tabs/use-tab-manager', () => ({ useOpenTabHashes: () => h.open }));
vi.mock('@src/pages/flow-page/app-display-viewer', () => ({
  AppDisplayViewer: ({ endpointId, tabHash, actionsBarRef }: AppDisplayViewerProps) => (
    <div data-testid={`viewer-${endpointId}`} ref={actionsBarRef}>
      <PersistentIframe src={`about:blank#pooled-${endpointId}`} tabHash={tabHash} />
    </div>
  ),
}));

const { tabManager } = await import('@sdk');
const { default: PersistentIframe } = await import('@src/components/persistent-iframe');
const { AppPool } = await import('@src/components/app-pool/AppPool');
const { AppSlot } = await import('@src/components/app-pool/AppSlot');
const { DisplayToolbar } = await import('@src/components/display-toolbar');
const { appPool } = await import('@src/components/terminal/terminal-pool');

beforeEach(() => {
  h.open = new Set(['tab-a', 'tab-b']);
  vi.spyOn(tabManager, 'isHydrated').mockReturnValue(true);
  vi.spyOn(tabManager, 'start').mockReturnValue(undefined);
  vi.spyOn(tabManager, 'getSnapshot').mockImplementation(
    () => [...h.open].map((tabHash) => ({ dockPointer: { tabHash } })) as unknown as Tab[],
  );
});
afterEach(() => {
  cleanup();
  appPool.resetForTests();
  vi.restoreAllMocks();
});

const viewer = (id: string) => ({ viewer: { artifactId: null, endpointId: id }, tabHash: `tab-${id}` });

it('closing the tab drops its view and frees its frame; an open tab keeps its view', async () => {
  const view = render(<AppPool />);
  const host = document.createElement('div');
  document.body.appendChild(host);
  const slotA = Symbol('a');
  const slotB = Symbol('b');
  await act(async () => {
    appPool.show(slotA, 'key-a', host, viewer('a'));
    appPool.show(slotB, 'key-b', host, viewer('b'));
  });
  await act(async () => {
    appPool.hide(slotA);
    appPool.hide(slotB);
  });
  expect(appPool.getSnapshot().mounted).toEqual(new Set(['key-a', 'key-b']));

  h.open = new Set(['tab-b']);
  view.rerender(<AppPool />);
  await act(async () => {});

  expect(appPool.getSnapshot().mounted).toEqual(new Set(['key-b']));
  expect(
    [...document.querySelectorAll<HTMLIFrameElement>('iframe[src^="about:blank#pooled-"]')].map((frame) => frame.src),
  ).toEqual(['about:blank#pooled-b']);
  expect(document.querySelector('[data-testid="viewer-a"]')).toBeNull();
  expect(document.querySelector('[data-testid="viewer-b"]')).not.toBeNull();
  host.remove();
});

it("the app's header has the full screen of the display showing it", () => {
  act(() => {
    render(
      <>
        <AppPool />
        <DisplayToolbar viewerOwnsBar>
          <AppSlot viewKey="key-a" {...viewer('a')} />
        </DisplayToolbar>
      </>,
    );
  });
  expect(within(screen.getByTestId('viewer-a')).getByTestId('full-screen-toggle')).toBeInTheDocument();
});
