/**
 * A nano-app is one `.html` file with slots: inside the file, `nano.start()` mounts the slot the host asked for and
 * tells the host how tall it is. The frame a message shows it in: `message-widget.test.tsx`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { WebApp } from '@sdk';
import { NANO_OPEN_MESSAGE, NANO_SIZE_MESSAGE, nano } from '@sdk/apps/nano';

vi.mock('@sdk/main', () => ({ initSdk: vi.fn(() => Promise.resolve()) }));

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

  it('shows the page when no slot is asked for', async () => {
    const app = await nano.start();
    expect(app.slot).toBe('page');
    expect(document.querySelector<HTMLElement>('[data-slot="page"]')!.hidden).toBe(false);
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
