/**
 * ReceivedNanoAppFrame — another person's nano-app is foreign HTML.
 *
 * It runs scripts-only (no same origin, so no API of this person's), and the one thing it may do —
 * propose a reply — sends nothing until the person presses the host's own Send.
 */
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

const sendReply = vi.fn((..._args: unknown[]) => Promise.resolve({ id: 'm2' }));
vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    sendReply: (...args: unknown[]) => sendReply(...args),
    fsManager: { getServeUrl: () => '/fs/serve/app.html' },
  };
});

import { ReceivedNanoAppFrame } from '@src/components/nano-app/ReceivedNanoAppFrame';

afterEach(() => {
  cleanup();
  sendReply.mockClear();
  vi.unstubAllGlobals();
});

async function mounted() {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(new Response('<button>Slack</button>'))),
  );
  render(<ReceivedNanoAppFrame path="/x/app.html" conversationId="c1" />);
  const frame = await screen.findByTestId<HTMLIFrameElement>('received-nano-app-frame');
  return frame;
}

describe('ReceivedNanoAppFrame', () => {
  it('runs the app scripts-only, from its bytes', async () => {
    const frame = await mounted();
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
    expect(frame.getAttribute('srcdoc')).toContain('Slack');
  });

  it('a proposed reply is sent only by the person', async () => {
    const frame = await mounted();
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'flowpad:nano-reply', text: 'Slack' },
          source: frame.contentWindow,
        }),
      );
    });
    expect((await screen.findByTestId('nano-reply-bar')).textContent).toContain('Slack');
    expect(sendReply).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(sendReply).toHaveBeenCalledWith({ conversationId: 'c1' }, 'Slack'));
  });

  it('shows the reply bar inside the full-size dialog, where it can be pressed', async () => {
    const frame = await mounted();
    await userEvent.click(screen.getByTestId('nano-app-open-full'));
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'flowpad:nano-reply', text: 'Slack' },
          source: frame.contentWindow,
        }),
      );
    });
    expect(screen.getByRole('dialog').contains(await screen.findByTestId('nano-reply-bar'))).toBe(true);
  });

  it('ignores messages from any other window', async () => {
    await mounted();
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', { data: { type: 'flowpad:nano-reply', text: 'Slack' }, source: window }),
      );
    });
    expect(screen.queryByTestId('nano-reply-bar')).toBeNull();
  });
});
