/**
 * A conversation app in the real conversation screen: the app draws its panel, Flowpad draws everything else.
 * The app is `tests/support/findings-app.html`, run as Flowpad runs it.
 */
import { act, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APP_OF_KIND, SHIPPED_APPS } from '@src/components/conversation-app/shipped';
import { conformsAsConversationApp } from '../support/conversation-app-kit';
import { isOffered, ME, message, offers, openConversation, press, shows, timesShown, uuid } from '../support/conversation-screen';
import { runAppIn } from '../support/locked-app';

const html = readFileSync(resolve(__dirname, '../support/findings-app.html'), 'utf8');
// A conversation of its own per opening: the SDK keeps what it read.
let ids = 0;
const conversation = () => ({ id: uuid(++ids), title: 'Findings talk', kind: 'findings' });
const talk = () => [
  message(uuid(++ids), 'Please look at it', { sender_id: ME }),
  message(uuid(++ids), 'finding: a leak'),
  message(uuid(++ids), 'finding: a race'),
  message(uuid(++ids), 'my own note', { sender_id: ME }),
];
const load = vi.fn(() => Promise.resolve(html));
const folded = () => document.querySelector<HTMLElement>('[data-testid="folded-messages"]');
const drawer = () => document.querySelector('[data-testid="conversation-side-drawer"]');

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal('CSS', { escape: (id: string) => id });
  Element.prototype.scrollIntoView = vi.fn();
  SHIPPED_APPS.findings = { name: 'findings', load };
  APP_OF_KIND.findings = 'findings';
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  delete SHIPPED_APPS.findings;
  delete APP_OF_KIND.findings;
});

async function opened(messages = talk()) {
  const screen = openConversation(conversation(), messages);
  await shows('Please look at it');
  const page = await runAppIn('conversation-app-panel');
  return { ...screen, page };
}

describe('a conversation with an app', () => {
  it('shows its panel, its buttons and its fold; what I wrote stays in place', async () => {
    const { page } = await opened();
    await waitFor(() => expect(folded()?.textContent).toContain('2 messages'));
    expect([...page.querySelectorAll('[data-slot-mounted] li')].map((li) => li.textContent)).toEqual(['finding: a leak', 'finding: a race']);
    expect(drawer()?.textContent, 'its tab opened by itself, with its count').toContain('Findings 2');
    expect([timesShown('finding: a leak'), timesShown('Please look at it'), timesShown('my own note')]).toEqual([0, 1, 1]);
    expect(isOffered('Answer them')).toBe(true);

    fireEvent.click(folded()!);
    await shows('finding: a leak', 'finding: a race');
    expect(isOffered('Check again'), 'the button under the message it folded').toBe(true);
    fireEvent.click(folded()!);
    await waitFor(() => expect(timesShown('finding: a leak')).toBe(0));
  });

  it('sends nothing until the person presses Send on what it proposed', async () => {
    const { asked, requests } = await opened();
    await press('Answer them');
    await shows('I read 2 findings');
    const writes = () => requests.filter((r) => r.method !== 'GET' && JSON.stringify(r.body ?? '').includes('I read 2 findings'));
    expect(writes()).toEqual([]);
    const bar = document.querySelector('[data-testid="nano-reply-bar"]')!;
    fireEvent.click([...bar.querySelectorAll('button')].find((b) => b.textContent === 'Send')!);
    await waitFor(() => expect(writes().length).toBe(1));
    expect(asked('add_message').length).toBe(1);
  });

  it("asks the app's question before a press reaches it, and says what the app failed at", async () => {
    await opened();
    await waitFor(() => expect(folded()).not.toBeNull());
    fireEvent.click(folded()!);
    await press('Check again');
    await shows('Check it again?');
    expect(timesShown('Nothing to check')).toBe(0);
    const dialog = document.querySelector('[role="alertdialog"], [role="dialog"]')!;
    fireEvent.click([...dialog.querySelectorAll('button')].find((b) => b.textContent === 'Check again')!);
    await shows('Nothing to check');
  });

  it('opens its full page by address, and goes back to the chat', async () => {
    await opened();
    await press('Open all');
    const page = await runAppIn('conversation-app-page');
    await waitFor(() => expect(page.querySelectorAll('main li').length).toBe(2));
    expect(page.querySelector<HTMLElement>('main')!.hidden).toBe(false);
    await press('← Back to the conversation');
    await waitFor(() => expect(document.querySelector('[data-testid="conversation-app-full"]')).toBeNull());
  });

  it('a message the address names is drawn, whatever the app folds', async () => {
    const rows = talk();
    openConversation(conversation(), rows, { selected: rows[1].id });
    await runAppIn('conversation-app-panel');
    await waitFor(() => expect(folded()?.textContent).toContain('1 message'));
    expect([timesShown('finding: a leak'), timesShown('finding: a race')]).toEqual([1, 0]);
  });

  it('a closed panel stays closed the next time, and keeps running', async () => {
    const { page } = await opened();
    await waitFor(() => expect(drawer()).not.toBeNull());
    fireEvent.click(document.querySelector('[aria-label="Fold drawer"]')!);
    await waitFor(() => expect(drawer()).toBeNull());
    expect(page.defaultView, 'its page did not go').not.toBeNull();
    expect(folded(), 'it still folds').not.toBeNull();
    cleanup();
    await opened();
    await waitFor(() => expect(folded()).not.toBeNull());
    expect(drawer()).toBeNull();
  });
});

describe('an app that does not do its part leaves the conversation whole', () => {
  const whole = async () => {
    await shows('finding: a leak', 'finding: a race', 'my own note');
    expect(folded()).toBeNull();
    expect(isOffered('Answer them')).toBe(false);
  };

  it('while it is loading, however long', async () => {
    load.mockReturnValueOnce(new Promise(() => {}));
    openConversation(conversation(), talk());
    await whole();
    expect(drawer()).toBeNull();
  });

  it('when it cannot be read', async () => {
    load.mockRejectedValueOnce(new Error('gone'));
    openConversation(conversation(), talk());
    await whole();
    await shows('This panel stopped working');
  });

  it('when its script fails, and it can be started again', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    await opened([...talk(), message(uuid(++ids), 'crash')]);
    await shows('This panel stopped working');
    await whole();
    await offers('Reload');
    const before = load.mock.calls.length;
    await act(() => press('Reload'));
    await waitFor(() => expect(load.mock.calls.length).toBe(before + 1));
  });

  it('when nothing comes with Flowpad for this conversation', async () => {
    delete APP_OF_KIND.findings;
    openConversation(conversation(), talk());
    await whole();
    expect(document.querySelector('[data-testid^="conversation-app-"]')).toBeNull();
    expect(document.querySelector('[data-testid^="conversation-ribbon"]'), 'no strip with nothing in it').toBeNull();
  });
});

conformsAsConversationApp('the test app', { html }, talk);
const guide = readFileSync(resolve(__dirname, '../../../docs/snippets/conversation-apps.md'), 'utf8');
conformsAsConversationApp("the guide's example", { html: /```html\n([\s\S]*?)```/.exec(guide)![1] }, () => [
  ...talk(),
  message(uuid(++ids), 'Is it done?'),
]);
