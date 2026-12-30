/**
 * A conversation app in the real conversation screen: the app draws its panel, Flowpad draws everything else.
 * The app is `tests/support/findings-app.html`, run as Flowpad runs it.
 */
import { act, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FSRef } from '@sdk';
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
const diagnosisStands = () => document.querySelector('[data-testid="diagnosis-availability"]');
const drawer = () => document.querySelector('[data-testid="conversation-side-drawer"]');

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal('CSS', { escape: (id: string) => id });
  Element.prototype.scrollIntoView = vi.fn();
  SHIPPED_APPS.findings = load;
  APP_OF_KIND.findings = 'findings';
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  delete SHIPPED_APPS.findings;
  delete APP_OF_KIND.findings;
});

async function opened(messages = talk(), first = 'Please look at it') {
  const screen = openConversation(conversation(), messages);
  await shows(first);
  const page = await runAppIn('conversation-app-panel');
  return { ...screen, page };
}

describe('a conversation with an app', () => {
  it('shows its panel, its buttons and its fold; what I wrote stays in place', async () => {
    const { page } = await opened();
    await waitFor(() => expect(folded()?.textContent).toContain('2 messages'));
    expect([...page.querySelectorAll('[data-slot-mounted] li')].map((li) => li.textContent)).toEqual(['finding: a leak', 'finding: a race']);
    expect(drawer()?.textContent, 'its tab opened by itself, with its count').toContain('Findings 2');
    expect(page.querySelector('.on')?.textContent, 'nothing is clicked: the person is on the newest').toBe('my own note');
    expect([timesShown('finding: a leak'), timesShown('Please look at it'), timesShown('my own note')]).toEqual([0, 1, 1]);
    expect(isOffered('Answer them')).toBe(true);

    fireEvent.click(folded()!);
    await shows('finding: a leak', 'finding: a race');
    expect(isOffered('Check again'), 'the button under the message it folded').toBe(true);
    const under = await runAppIn('conversation-app-block');
    await waitFor(() => expect(under.querySelector('.on')?.textContent, 'and its view, on that message').toBe('finding: a race'));
    expect(document.querySelectorAll('[data-testid="conversation-app-block"]').length).toBe(1);
    fireEvent.click(folded()!);
    await waitFor(() => expect(timesShown('finding: a leak')).toBe(0));
  });

  it('says a folded diagnosis is automatic, shows it under its own name, and the request says what it found', async () => {
    await opened([
      message(uuid(++ids), 'It crashed\n\nDiagnosis: on its way', { kind: 'help_request' }),
      message(uuid(++ids), 'finding: low on memory', { kind: 'diagnosis' }),
    ], 'It crashed');
    await waitFor(() => expect(folded()?.textContent).toBe('Flowpad Diagnosis · automatic · in the panel'));
    await waitFor(() => expect(diagnosisStands()?.getAttribute('data-availability')).toBe('ready'));
    expect(diagnosisStands()!.parentElement!.textContent, 'the request says what it found').toContain('finding: low on memory');
    expect(timesShown('Diagnosis: on its way'), 'the diagnosis came: the request no longer says it is coming').toBe(0);

    fireEvent.click(folded()!);
    await waitFor(() => expect(document.querySelector('[data-testid="message-automatic"]')?.textContent).toBe('Automatic'));
    const bubble = document.querySelector('[data-testid="message-automatic"]')!.closest('[data-testid^="message-bubble-"]')!;
    expect(bubble.textContent, 'its own sender line, not a continuation of the person above').toContain('Flowpad Diagnosis');
  });

  it('keeps the count for a fold that is not only diagnoses, and a request with no diagnosis says it is on its way', async () => {
    await opened([
      message(uuid(++ids), 'It crashed\n\nDiagnosis: on its way', { kind: 'help_request' }),
      message(uuid(++ids), 'finding: a leak'),
    ], 'It crashed');
    await waitFor(() => expect(folded()?.textContent).toBe('1 message · in the panel'));
    expect(diagnosisStands()?.getAttribute('data-availability')).toBe('on_its_way');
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
    await waitFor(() => expect(drawer()).not.toBeNull());
    await press('Open all');
    const page = await runAppIn('conversation-app-page');
    expect(drawer(), 'its tab does not say the same beside it').toBeNull();
    await waitFor(() => expect(page.querySelectorAll('main li').length).toBe(2));
    expect(page.querySelector<HTMLElement>('main')!.hidden).toBe(false);
    await press('← Back to the conversation');
    await waitFor(() => expect(document.querySelector('[data-testid="conversation-app-full"]')).toBeNull());
    expect(drawer(), 'and is back with the chat').not.toBeNull();
    const panel = await runAppIn('conversation-app-panel');
    await waitFor(() => expect(panel.querySelector('.seen')?.textContent, 'with what the page kept').toBe('Seen 2'));
  });

  it('a message the address names is drawn, whatever the app folds, and is the current one', async () => {
    const rows = talk();
    openConversation(conversation(), rows, { selected: rows[1].id });
    const page = await runAppIn('conversation-app-panel');
    await waitFor(() => expect(folded()?.textContent).toContain('1 message'));
    expect([timesShown('finding: a leak'), timesShown('finding: a race')]).toEqual([1, 0]);
    expect(page.querySelector('.on')?.textContent, 'and the app knows the person is on it').toBe('finding: a leak');
  });

  it('says that a button is done, and takes no press on it', async () => {
    await opened([message(uuid(++ids), 'Please look at it'), message(uuid(++ids), 'finding: a typo (fixed)')]);
    await waitFor(() => expect(folded()).not.toBeNull());
    fireEvent.click(folded()!);
    await shows('Fixed ·');
    expect(isOffered('Check again')).toBe(false);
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

describe('a conversation that needs an app', () => {
  const theirs = `micro_app-${uuid(9001)}`;
  /** Dana says what the conversation needs; `local`: what it is on this computer, and `here` its row once installed. */
  function needs(local: string, here?: object) {
    const asset = { typeid: theirs, name: 'board', title: 'Board' };
    const talk = { id: uuid(++ids), title: 'Review', required_app: { typeid: theirs, name: 'Board', local } };
    const need = message(uuid(++ids), 'This conversation needs “Board”.', {
      attachment: [{ attachment_type: 'type_id', data: theirs.replace('micro_app', 'asset_need'), prompt_preview: JSON.stringify({ asset }) }],
    });
    const line = {
      asset, needed: true, message_id: need.id, state: here ? 'available' : 'not_found', local, source: '', source_name: '',
      removable: false, requesters: [], sent_to: [], shared_with: [], reason: '',
    };
    vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(html);
    return openConversation(talk, [message(uuid(++ids), 'finding: a leak'), need, message(uuid(++ids), 'finding: a race')], {
      respond: ({ path }) =>
        path.endsWith(`/conversation/${talk.id}/assets`)
          ? [line]
          : here && path.endsWith(`/${local.replace('-', '/')}`)
            ? { id: local.slice('micro_app-'.length), type: 'micro_app', name: 'board', title: 'Board', ...here }
            : undefined,
    });
  }

  it.each([['not installed', ''], ['removed since', `micro_app-${uuid(9003)}`]])('is a plain one while the app is %s: the line says so, and nothing is broken', async (_, local) => {
    needs(local);
    await shows('finding: a leak', 'Not found');
    await offers('Request');
    expect([drawer(), document.querySelector('iframe'), document.querySelector('[role="alert"]')]).toEqual([null, null, null]);
  });

  it.each([
    ['a folder', { asset_ref: '/apps/board', build: 'dist' }, '/apps/board/dist/index.html'],
    ['one file', { page: '/w/board.html' }, '/w/board.html'],
  ])('is shown through it once it is here, %s, and Open is the page it offers', async (_, here, file) => {
    needs(`micro_app-${uuid(++ids)}`, here);
    const page = await runAppIn('conversation-app-panel');
    await waitFor(() => expect(page.querySelectorAll('[data-slot-mounted] li').length, 'the need is no message of its').toBe(2));
    expect((vi.mocked(FSRef.prototype.read).mock.contexts.at(-1) as FSRef).path).toBe(file);
    await press('Open');
    await runAppIn('conversation-app-page');
    expect(document.querySelector('[data-testid="conversation-app-full"]')).not.toBeNull();
  });
});
