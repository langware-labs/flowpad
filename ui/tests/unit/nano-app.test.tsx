/**
 * A nano-app is one `.html` file with slots. Inside the file, `nano.start()` mounts the slot the host asked
 * for and tells the host how tall it is; around it, `NanoAppFrame` sizes the frame and opens the page in a tab —
 * for its own frame only.
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fsManager, WebApp } from '@sdk';
import { NANO_OPEN_MESSAGE, NANO_SIZE_MESSAGE, nano } from '@sdk/apps/nano';
import { NanoAppFrame } from '@src/components/nano-app/NanoAppFrame';
import { NANO_BLOCK_MAX_HEIGHT } from '@src/components/nano-app/NanoFrame';

const nav = { openDock: vi.fn() };
vi.mock('@sdk/main', () => ({ initSdk: vi.fn(() => Promise.resolve()) }));
vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'dark' }) }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: nav }) }));

const FILE = `<template data-slot="header">h</template><template data-slot="block"><p id="block">block</p></template>
<main data-slot="page"><p id="page">page</p></main>`;

describe('nano.start() inside the file', () => {
  const post = vi.fn();
  beforeEach(() => {
    document.body.innerHTML = FILE;
    vi.stubGlobal('ResizeObserver', class { observe() {} });
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window);
    vi.spyOn(WebApp, 'pageData').mockResolvedValue({ input: null, saved: null });
    window.history.replaceState(null, '', '/app.html?state=opened-with-a-key');
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    post.mockClear();
    window.history.replaceState(null, '', '/');
    // Every test file shares one document: the notice of an app with no key must not reach the next file.
    document.body.innerHTML = '';
  });

  it('mounts the block slot, hides the page, and tells the host its height', async () => {
    window.history.replaceState(null, '', '/app.html?slot=block&state=opened-with-a-key');
    const app = await nano.start();
    expect(app.slot).toBe('block');
    expect(document.querySelector('[data-slot-mounted="block"] #block')).not.toBeNull();
    expect(document.querySelector<HTMLElement>('[data-slot="page"]')!.hidden).toBe(true);
    expect(post).toHaveBeenCalledWith({ type: NANO_SIZE_MESSAGE, height: expect.any(Number) }, '*');
    app.open('page');
    expect(post).toHaveBeenCalledWith({ type: NANO_OPEN_MESSAGE, slot: 'page' }, '*');
  });

  it('shows the page when no slot is asked for, and reports no size', async () => {
    const app = await nano.start();
    expect(app.slot).toBe('page');
    expect(document.querySelector<HTMLElement>('[data-slot="page"]')!.hidden).toBe(false);
    expect(post.mock.calls.some(([message]) => message.type === NANO_SIZE_MESSAGE)).toBe(false);
    expect([app.input, app.saved], 'a key that names no message opens the app on nothing').toEqual([null, null]);
  });

  it('opens on what the message its key names carries, and keeps what it saves there', async () => {
    vi.spyOn(WebApp, 'pageData').mockResolvedValue({ input: { spec_kind: 'crm.lead', name: 'Ada' }, saved: { rejected: ['a'] } });
    const keep = vi.spyOn(WebApp, 'savePageData').mockResolvedValue();
        const app = await nano.start();
    expect(app.input).toEqual({ kind: 'crm.lead', value: { name: 'Ada' } });
    expect(app.saved).toEqual({ rejected: ['a'] });
    await app.save({ rejected: [] });
    expect(keep).toHaveBeenCalledWith({ rejected: [] });
  });

  it('says so in the page when a file its backend does not serve is opened with no key', async () => {
    window.history.replaceState(null, '', '/app.html');
    await expect(nano.start()).rejects.toThrow('state key');
    expect(document.querySelector('[data-testid="flowpad-page-error"]')).not.toBeNull();
    expect(WebApp.pageData).not.toHaveBeenCalled();
  });
});

const Queries = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
);

describe('NanoAppFrame around the file', () => {
  const KEY = 'k'.repeat(24);
  const say = (source: unknown, data: unknown) =>
    act(() => void window.dispatchEvent(new MessageEvent('message', { data, source: source as MessageEventSource })));
  beforeEach(() => {
    vi.spyOn(fsManager, 'getServeUrl').mockReturnValue('http://backend/fs/serve/app.html');
    vi.spyOn(WebApp, 'messageKey').mockResolvedValue(KEY);
    nav.openDock.mockClear();
  });
  afterEach(() => vi.restoreAllMocks());

  it('hands the app its message\'s key and nothing else, and is as tall as the app says, up to the cap', async () => {
    render(<NanoAppFrame path="/tmp/app.html" messageId="m1" />, { wrapper: Queries });
    const frame = screen.getByTestId<HTMLIFrameElement>('nano-app-frame');
    await waitFor(() => expect(frame.src).toContain(`state=${KEY}`));
    expect(WebApp.messageKey).toHaveBeenCalledWith('m1');
    expect(frame.src).toContain('slot=block');
    say(frame.contentWindow, { type: NANO_SIZE_MESSAGE, height: 120 });
    expect(frame.style.height).toBe('120px');
    say(frame.contentWindow, { type: NANO_SIZE_MESSAGE, height: 5000 });
    expect(frame.style.height).toBe(`${NANO_BLOCK_MAX_HEIGHT}px`);
  });

  it('opens the page in a tab with the same key for its own frame, and ignores every other window', async () => {
    render(<NanoAppFrame path="/tmp/app.html" messageId="m1" />, { wrapper: Queries });
    const frame = screen.getByTestId<HTMLIFrameElement>('nano-app-frame');
    await waitFor(() => expect(frame.src).toContain(`state=${KEY}`));
    say(window, { type: NANO_OPEN_MESSAGE, slot: 'page' });
    say(window, { type: NANO_SIZE_MESSAGE, height: 300 });
    expect(nav.openDock).not.toHaveBeenCalled();
    expect(frame.style.height).toBe('0px');
    say(frame.contentWindow, { type: NANO_OPEN_MESSAGE, slot: 'page' });
    expect(nav.openDock).toHaveBeenCalledTimes(1);
    expect(nav.openDock.mock.calls[0][0].options.stateKey).toBe(KEY);
  });
});
