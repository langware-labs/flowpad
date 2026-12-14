/**
 * A message body's links are a terminal's links: the same matches (`linkSegments`), the
 * same click (`useLinks` → `navigation.openLink(link, source)`) and the same right-click
 * menu, with the FlowMessage as the source the backend resolves against. The real
 * click → tab path is `tests/manual_regression/conversation/message_links.md.ts`.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ConversationMessage } from '@sdk/entities/conversation';

const mocks = vi.hoisted(() => ({ openLink: vi.fn(), enterVibe: vi.fn() }));

vi.mock('@src/navigation', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useDockNavigation: () => ({
    navigation: { openLink: mocks.openLink, openLinkInBrowser: vi.fn(), enterVibe: mocks.enterVibe, openLinkInBrowserProfile: vi.fn() },
  }),
}));
// The tag strip reads the tag definitions; this suite is about links.
vi.mock('@src/components/tags/MessageTags', () => ({ MessageTags: () => null }));
vi.mock('@src/lib/browser-profiles', () => ({
  fetchBrowserProfiles: () => Promise.resolve([]),
  useBrowserProfiles: () => [],
  browserProfileManager: { selected: null, select: () => {}, command: (c: string) => Promise.resolve(c) },
}));

const { MessageBubble } = await import('@src/components/conversation/MessageBubble');

const URL = 'https://github.com/langware-labs/flowpad/pull/544';
const BODY = `היי דנה, אין צורך לעשות כלום\nPR: ${URL}\nsee src/a.ts:3.`;

/** The FlowMessage links resolve against; without one the body stays plain text. */
const FM = { id: 'm1', resolveDisplayTarget: vi.fn() } as never;

function message(content: string): ConversationMessage {
  return { role: 'sender', content, sender_id: 'user-1', timestamp: '2026-10-04T10:00:00.000Z' };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('message links behave like terminal links', () => {
  it('renders the URL and the file reference as links, keeping the text and its newlines', () => {
    const { container } = render(<MemoryRouter><MessageBubble message={message(BODY)} flowMessage={FM} senderName="Bob" /></MemoryRouter>);
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual([URL, 'src/a.ts:3']);
    expect(links[0].getAttribute('dir')).toBe('ltr');
    // The body is markdown now: each authored newline is a hard <br>, the text otherwise intact.
    const para = container.querySelector('p');
    expect(para?.querySelectorAll('br')).toHaveLength(2);
    expect(para?.textContent?.replace(/\n/g, '')).toBe(BODY.replace(/\n/g, ''));
  });

  it('a click opens the link against the message, like a terminal against its shell', async () => {
    const fm = { id: 'm1', resolveDisplayTarget: vi.fn() };
    const onSelect = vi.fn();
    render(<MemoryRouter><MessageBubble message={message(BODY)} flowMessage={fm as never} senderName="Bob" onSelect={onSelect} /></MemoryRouter>);
    fireEvent.click(screen.getByText(URL));
    await waitFor(() => expect(mocks.openLink).toHaveBeenCalledWith(URL, fm));
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('a right-click opens the shared link menu, with Vibe only when the conversation has a process', async () => {
    const run = { project_id: 'p1' };
    render(<MemoryRouter><MessageBubble message={message(BODY)} flowMessage={FM} run={run as never} senderName="Bob" /></MemoryRouter>);
    fireEvent.contextMenu(screen.getByText(URL), { clientX: 5, clientY: 5 });
    const menu = await screen.findByTestId('link-menu');
    expect(menu.textContent).toContain('Open in Flowpad');
    expect(menu.textContent).toContain('Open in browser');
    fireEvent.click(screen.getByTestId('link-menu-vibe'));
    expect(mocks.enterVibe).toHaveBeenCalledWith({ link: URL, source: FM, host: run });
  });

  it('a non-primary click does not open the link', async () => {
    render(<MemoryRouter><MessageBubble message={message(BODY)} flowMessage={FM} senderName="Bob" /></MemoryRouter>);
    fireEvent.click(screen.getByText(URL), { button: 1 });
    fireEvent.click(screen.getByText('src/a.ts:3'));
    await waitFor(() => expect(mocks.openLink).toHaveBeenCalledTimes(1));
    expect(mocks.openLink).toHaveBeenCalledWith('src/a.ts:3', FM);
  });

  it('a long address never shows as text: a labelled line reads as its label, a bare one as its host', () => {
    const tracked = `https://u1.ct.sendgrid.net/ls/click?upn=${'a'.repeat(80)}`;
    const body = `The names should come through now.\nOpen: ${tracked}\n\nnotification.email.conversation.message\nsee ${tracked}`;
    render(<MemoryRouter><MessageBubble message={message(body)} flowMessage={FM} senderName="Bob" /></MemoryRouter>);
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(['Open', 'u1.ct.sendgrid.net/…']);
    expect(links.map((link) => link.getAttribute('href'))).toEqual([tracked, tracked]);
    expect(links[1].getAttribute('title')).toBe(tracked);
    expect(document.body.textContent).not.toContain('notification.email');
  });

  it('without a message to resolve against, the body stays plain text', () => {
    render(<MemoryRouter><MessageBubble message={message(BODY)} senderName="Bob" /></MemoryRouter>);
    expect(document.querySelectorAll('[data-link]')).toHaveLength(0);
    expect(screen.getByText(/PR: https/)).toBeTruthy();
  });
});
