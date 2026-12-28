/**
 * Opening an HTML page whose key this window has not met yet shows the page, not a white pane.
 *
 * `PageAllowGate` checks a new key, and the check replaces the preview that had just started loading the
 * page. The frame outlives it (`PersistentIframe` keeps frames by `src`), so the next preview takes over a
 * frame that is still loading. It waited for a load only the first preview heard: the page stayed hidden.
 *
 * Everything here is the app's own code. The unit tier has no backend, so the key check ends in "no
 * server: run the page". jsdom loads no frames, so the browser's `load` is fired by hand.
 */
import '@testing-library/jest-dom/vitest';
import { ComputeNode } from '@sdk';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { createMemoryRouter, Outlet, RouterProvider } from 'react-router';
import { afterEach, expect, it } from 'vitest';
import { AssetEditorRouter } from '@src/components/assets/editor/AssetEditorRouter';
import '@src/components/html-preview/HtmlPreview'; // the router loads it on first use: here it is already open
import { probePageKey } from '@src/components/page-allow/probe-page-key';
import { releaseFrame } from '@src/components/persistent-iframe';
import { useCurrentDock } from '@src/navigation/useDockNavigation';

const address = (file: string, key: string) =>
  `/dock/assets/editor/html/vfs/compute_node-@local/Users/me/${file}?stateKey=${key.repeat(32)}`;
const frameOf = (file: string) => document.querySelector<HTMLIFrameElement>(`iframe[src*="${file}"]`)!;
/** The preview, once the key check has its answer: asked after the page's own check, so answered after it. */
async function slot() {
  await act(() => probePageKey(undefined).catch(() => undefined));
  return screen.findByTestId('html-preview-host');
}

function Page() {
  return <AssetEditorRouter pointer={useCurrentDock()!.pointer!} />;
}

afterEach(() => document.querySelectorAll('iframe').forEach((frame) => releaseFrame(frame.getAttribute('src')!)));

it('shows a page opened under a key the window has not met yet', async () => {
  const computeNode = new ComputeNode({ id: '@local' });
  const router = createMemoryRouter(
    [{ element: <Outlet context={{ computeNode }} />, children: [{ path: '/dock/:viewType/*', element: <Page /> }] }],
    { initialEntries: [address('one.html', 'a')] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  const first = await slot();
  fireEvent.load(frameOf('one.html'));
  expect(frameOf('one.html').parentElement).toHaveClass('visible');

  await act(() => router.navigate(address('two.html', 'b')));
  // The key check put another preview in place of the one that started loading the page.
  expect(await slot()).not.toBe(first);
  fireEvent.load(frameOf('two.html'));

  expect(frameOf('two.html').parentElement).toHaveClass('visible');
});
