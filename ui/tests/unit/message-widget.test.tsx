/**
 * The nano-app a message carries, in the message. One posted on this computer is handed its message's key and opens its
 * page in a tab. One somebody sent is foreign HTML: it runs locked, and its page is the full-size view here.
 * Either may propose a reply, and nothing is sent until the person presses Flowpad's own Send.
 */
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FSRef, fsManager, WebApp } from '@sdk';
import { APP_REPLY } from '@sdk/apps/conversation-app';
import { NANO_OPEN_MESSAGE, NANO_OUTPUT_MESSAGE, NANO_SIZE_MESSAGE } from '@sdk/apps/nano-protocol';
import { runAppIn } from '../support/locked-app';

const h = vi.hoisted(() => ({ openDock: vi.fn(), sendReply: vi.fn(() => Promise.resolve({ id: 'm2' })) }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { openDock: h.openDock } }) }));
vi.mock('@sdk', async (original) => ({ ...(await original<Record<string, unknown>>()), sendReply: h.sendReply }));
vi.mock('@src/components/value-viewer/value-file', () => ({
  valueAt: async (path: string) => ({ kind: 'crm.lead', value: { from: path } }),
}));

import { NANO_BLOCK_MAX_HEIGHT } from '@src/components/nano-app/NanoFrame';
import { MessageWidget } from '@src/components/conversation/MessageWidget';

const KEY = 'k'.repeat(24);
const say = (source: unknown, data: unknown) =>
  act(() => void window.dispatchEvent(new MessageEvent('message', { data, source: source as MessageEventSource })));
const reply = { type: NANO_OUTPUT_MESSAGE, name: APP_REPLY, data: { text: 'Slack' } };

let html: string;
beforeEach(() => {
  html = '<button>Slack</button>';
  vi.spyOn(fsManager, 'getServeUrl').mockReturnValue('http://backend/fs/serve/app.html');
  vi.spyOn(WebApp, 'messageKey').mockResolvedValue(KEY);
  vi.spyOn(FSRef.prototype, 'read').mockImplementation(() => Promise.resolve(html));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  h.openDock.mockClear();
  h.sendReply.mockClear();
});

async function shown(received: boolean): Promise<HTMLIFrameElement> {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MessageWidget path="/tmp/app.html" messageId="m1" conversationId="c1" received={received} valuePath="/x/lead.value.json" />
    </QueryClientProvider>,
  );
  return screen.findByTestId<HTMLIFrameElement>(received ? 'received-nano-app-frame' : 'nano-app-frame');
}

describe('an app posted on this computer', () => {
  it("is handed its message's key and nothing else, and is as tall as it says, up to the cap", async () => {
    const frame = await shown(false);
    await waitFor(() => expect(frame.src).toContain(`state=${KEY}`));
    expect(WebApp.messageKey).toHaveBeenCalledWith('m1');
    expect(frame.src).toContain('slot=block');
    expect(FSRef.prototype.read).not.toHaveBeenCalled();
    say(frame.contentWindow, { type: NANO_SIZE_MESSAGE, height: 120 });
    expect(frame.style.height).toBe('120px');
    say(frame.contentWindow, { type: NANO_SIZE_MESSAGE, height: 5000 });
    expect(frame.style.height).toBe(`${NANO_BLOCK_MAX_HEIGHT}px`);
  });

  it('opens its page in a tab with the same key', async () => {
    const frame = await shown(false);
    await waitFor(() => expect(frame.src).toContain(`state=${KEY}`));
    say(window, { type: NANO_OPEN_MESSAGE, slot: 'page' });
    expect(h.openDock, 'another window asked').not.toHaveBeenCalled();
    say(frame.contentWindow, { type: NANO_OPEN_MESSAGE, slot: 'page' });
    expect(h.openDock).toHaveBeenCalledTimes(1);
    expect(h.openDock.mock.calls[0][0].options.stateKey).toBe(KEY);
  });
});

describe('an app somebody sent', () => {
  it('runs locked, from its bytes, and is given no key', async () => {
    const frame = await shown(true);
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
    expect(frame.getAttribute('srcdoc')).toContain('Slack');
    expect(WebApp.messageKey).not.toHaveBeenCalled();
  });

  it('opens on the value it was sent with, and its own page is the full-size view', async () => {
    html = `<main data-slot="page"><script type="module">import { nano } from '/sdk/flowpad-sdk.js';
      const app = await nano.start(); document.body.dataset.input = JSON.stringify(app.input); app.open('page');</script></main>`;
    await shown(true);
    const page = await runAppIn('received-nano-app-frame');
    await screen.findByRole('dialog');
    expect(JSON.parse(page.body.dataset.input!)).toEqual({ kind: 'crm.lead', value: { from: '/x/lead.value.json' } });
    expect(h.openDock, 'never a tab with this person’s API').not.toHaveBeenCalled();
  });

  it('draws nothing when its file cannot be read', async () => {
    vi.mocked(FSRef.prototype.read).mockRejectedValue(new Error('gone'));
    await expect(shown(true)).rejects.toThrow();
  });

  it('proposes inside the full-size view while that is open', async () => {
    const frame = await shown(true);
    await userEvent.click(screen.getByTestId('nano-app-open-full'));
    say(frame.contentWindow, reply);
    expect(screen.getByRole('dialog').contains(await screen.findByTestId('nano-reply-bar'))).toBe(true);
  });
});

it.each([['posted here', false], ['received', true]])('a reply an app proposes is sent only by the person: %s', async (_, received) => {
  const frame = await shown(received);
  say(window, reply);
  say(frame.contentWindow, { ...reply, data: null });
  expect(screen.queryByTestId('nano-reply-bar')).toBeNull();
  say(frame.contentWindow, reply);
  expect((await screen.findByTestId('nano-reply-bar')).textContent).toContain('Slack');
  expect(h.sendReply).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: 'Send' }));
  await waitFor(() => expect(h.sendReply).toHaveBeenCalledWith({ conversationId: 'c1' }, 'Slack'));
});
